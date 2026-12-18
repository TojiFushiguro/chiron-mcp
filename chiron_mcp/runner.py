"""The code runner: the only part of Ask that starts code boxes.

Ask's code tool (chiron_mcp/coderun.py) sends one request per run over a private Unix
socket: one JSON line (the language, the code, who and where for the log, the size of the
inputs) followed by the inputs as a tar. The runner starts a brand-new box with settings it
fixes itself, never ones a request asks for:

  * no network at all, not even to this server (so no database, no Chiron, no cloud keys);
  * read-only system files, a small scratch space in memory, deleted with the box;
  * the user nobody, no Linux capabilities, no way to gain privileges;
  * memory, CPU, process, open-file, file-size and time limits;
  * no log of the box's output kept by Docker (the output can hold patient data);
  * gVisor around it where the server has it (CHIRON_RUNNER_RUNTIME=runsc).

It feeds the box the inputs on stdin, reads what the code made as a tar from stdout, checks
it as untrusted (plain files with plain names, allowed kinds, size caps), deletes the box and
answers with one JSON line. Nothing is written to disk here. The tar is read by a reader of
the runner's own that takes plain files and folders and nothing else, in one pass: nothing
a box writes can make it loop, grow or follow a link.

It talks to Docker over Docker's own socket, with the few requests a box needs (make, attach,
start, stop, remove, list its own): no docker program is run, so the runner needs none, and it
never asks Docker to fetch an image (a box's image is on the server or the run fails).

Runs wait for their turn (one box at a time by default), so a busy box never slows Chiron for
everyone. People take turns: of those waiting, whoever's last run started longest ago goes
first, and one person has at most a few runs waiting or going. A box is not started while the
server is short of memory: the run waits, and is refused when its wait runs out.

    python -m chiron_mcp.runner [--socket PATH]

Settings (environment), each with its default:
  CHIRON_RUNNER_SOCKET         ~/.chiron-mcp/runner/runner.sock (a short path: Unix sockets
                               allow about 100 characters)
  CHIRON_RUNNER_DOCKER_SOCKET  /var/run/docker.sock (or DOCKER_HOST, when it names a socket)
  CHIRON_RUNNER_RUNTIME        (Docker's default; runsc for gVisor)
  CHIRON_RUNNER_IMAGE_PYTHON   ask-sandbox-python:1
  CHIRON_RUNNER_IMAGE_R        ask-sandbox-r:1
  CHIRON_RUNNER_SECONDS        60     the code's time limit
  CHIRON_RUNNER_MEMORY         768m   memory, scratch space included
  CHIRON_RUNNER_CPUS           1
  CHIRON_RUNNER_AT_ONCE        1      boxes running at the same time
  CHIRON_RUNNER_PER_PERSON     4      runs one person may have waiting or going
  CHIRON_RUNNER_WAIT           90     seconds a run may wait for its turn
  CHIRON_RUNNER_FREE_MB        (the box's memory + 256) memory the server must have free
                               before a box starts; 0 never waits for memory
  CHIRON_RUNNER_HELD_MB        256    inputs held in memory for runs waiting or going; a run
                               that would take it past this is refused at once
  CHIRON_RUNNER_SWEEP          1      remove boxes left by an earlier runner when starting
"""

from __future__ import annotations

import argparse
import base64
import http.client
import json
import os
import re
import secrets
import select
import signal
import socket
import socketserver
import sys
import tarfile
import threading
import time
import urllib.parse
from pathlib import Path

from chiron_mcp import faults

def _docker_socket() -> str:
    """Docker's socket: the setting, or DOCKER_HOST when it names a socket, or Docker's usual one."""
    named = (os.environ.get("CHIRON_RUNNER_DOCKER_SOCKET") or "").strip()
    host = (os.environ.get("DOCKER_HOST") or "").strip()
    return named or (host[len("unix://"):] if host.startswith("unix://") else "") or "/var/run/docker.sock"


DOCKER_SOCKET = _docker_socket()
RUNTIME = (os.environ.get("CHIRON_RUNNER_RUNTIME") or "").strip()
IMAGES = {
    "python": os.environ.get("CHIRON_RUNNER_IMAGE_PYTHON") or "ask-sandbox-python:1",
    "r": os.environ.get("CHIRON_RUNNER_IMAGE_R") or "ask-sandbox-r:1",
}
SOURCE = {"python": "main.py", "r": "main.R"}


def _int_env(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name) or default))
    except ValueError:
        return default


def _bytes(size: str, default: int) -> int:
    """A size as Docker writes one (512k, 768m, 1g: powers of 1024), in bytes."""
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([kmg]?)b?", (size or "").strip().lower())
    return int(float(m.group(1)) * 1024 ** " kmg".index(m.group(2) or " ")) if m else default


def _cpus(text: str) -> float:
    try:
        return max(0.05, float(text))
    except ValueError:
        return 1.0


SECONDS = _int_env("CHIRON_RUNNER_SECONDS", 60)
MEMORY = (os.environ.get("CHIRON_RUNNER_MEMORY") or "768m").strip()
MEMORY_BYTES = max(_bytes(MEMORY, 768 * 1024 * 1024), 64 * 1024 * 1024)
CPUS = (os.environ.get("CHIRON_RUNNER_CPUS") or "1").strip()
NANO_CPUS = int(_cpus(CPUS) * 1_000_000_000)
AT_ONCE = _int_env("CHIRON_RUNNER_AT_ONCE", 1)
PER_PERSON = _int_env("CHIRON_RUNNER_PER_PERSON", 4)
WAIT = _int_env("CHIRON_RUNNER_WAIT", 90)
# memory the server must have free before a box starts (the box's own, and room for the rest)
try:
    FREE_MB = max(0, int(os.environ.get("CHIRON_RUNNER_FREE_MB") or MEMORY_BYTES // (1024 * 1024) + 256))
except ValueError:
    FREE_MB = MEMORY_BYTES // (1024 * 1024) + 256

PIDS = 128                      # processes and threads in a box
WORK_MB = 320                   # the box's /work (inputs and outputs), in memory
TMP_MB = 128                    # the box's /tmp, in memory
FILE_BYTES = 128 * 1024 * 1024  # largest single file the code may write
START_GRACE = 30                # seconds for Docker to start and stop a box, beyond the code's limit

CODE_MAX = 200_000              # characters of code
HEADER_MAX = 1_000_000          # bytes of the request's JSON line
INPUT_MAX = 100 * 1024 * 1024   # bytes of inputs
OUTPUT_MAX = 64 * 1024 * 1024   # bytes read back from a box
TEXT_MAX = 200_000              # characters of the code's own printed output kept
FILES_MAX = 12                  # files kept from one run
FILE_MAX = 12 * 1024 * 1024     # bytes of one file kept
FILES_TOTAL = 32 * 1024 * 1024  # bytes of all files kept
REASONS_MAX = 20                # reasons handed back for files not kept (the rest are counted)
HELD_BYTES = max(_int_env("CHIRON_RUNNER_HELD_MB", 256) * 1024 * 1024, INPUT_MAX)  # inputs in memory, all runs
CONNECTIONS = 64                # askers the runner hears at the same time

# What a run may hand back, by kind. Anything else is refused, and says why.
KINDS = {
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image",
    ".csv": "table", ".tsv": "table",
    ".txt": "text", ".json": "text", ".md": "text",
    ".html": "page",
}
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}\Z")
DATA_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}\.(csv|json|txt|md)\Z")
LABEL = re.compile(r"[^A-Za-z0-9@._:-]+")

class Refused(Exception):
    """A request the runner will not run; the message says why."""


class _Trouble(Exception):
    """Docker could not do what a box needs. Its own words (`said`) never leave the runner:
    only the kind of trouble does (docker_trouble)."""

    def __init__(self, said: str, maybe: bool = False):
        super().__init__("Docker could not do what a box needs")
        self.said = said
        self.maybe = maybe      # the request was sent and no answer came: it may have been done


class _Left(Exception):
    """The asker hung up before its run was done (its answer was stopped or ended)."""


class _Turns:
    """Whose run goes next. AT_ONCE boxes run at the same time (one, by default); the rest
    wait. People take turns: of those waiting, the one whose last run started longest ago
    goes first (someone who has not run yet goes before someone who just did), and in the
    order they came for one person. One person has at most PER_PERSON runs waiting or going."""

    def __init__(self, slots: int, per_person: int):
        self._cv = threading.Condition()
        self._free = slots
        self._per_person = per_person
        self._line: list[tuple[int, str, str]] = []      # (ticket, who, thread), as they came
        self._going: list[tuple[str, str]] = []          # (who, thread) of the runs in a box
        self._last: dict[str, float] = {}                # who -> when their last run started
        self._ticket = 0

    def _order(self) -> list[tuple[int, str, str]]:
        return sorted(self._line, key=lambda t: (self._last.get(t[1], 0.0), t[0]))

    def take(self, who: str, thread: str, wait: float, gone=None) -> float | None:
        """Wait for a turn. The seconds waited; None when the wait ran out. `gone` says
        whether the asker has hung up: a run nobody waits for leaves the line."""
        t0 = time.monotonic()
        with self._cv:
            mine = sum(1 for _t, w, _th in self._line if w == who) + sum(1 for w, _th in self._going if w == who)
            if mine >= self._per_person:
                raise Refused(f"this person already has {mine} code runs waiting or going; wait for one to end")
            self._ticket += 1
            me = (self._ticket, who, thread)
            self._line.append(me)
            try:
                while not (self._free > 0 and self._order()[0] is me):
                    left = wait - (time.monotonic() - t0)
                    if left <= 0:
                        return None
                    self._cv.wait(min(left, 1.0) if gone else left)
                    if gone and gone():
                        raise _Left()
                self._free -= 1
                self._going.append((who, thread))
                self._last[who] = time.monotonic()
                if len(self._last) > 2000:        # people who ran long ago are as good as new
                    for name in sorted(self._last, key=self._last.get)[:1000]:
                        del self._last[name]
                return time.monotonic() - t0
            finally:
                self._line.remove(me)
                self._cv.notify_all()

    def give(self, who: str, thread: str) -> None:
        with self._cv:
            self._going.remove((who, thread))
            self._free += 1
            self._cv.notify_all()

    def where(self, thread: str) -> dict:
        """Whether a conversation's run is going or waiting, and how many go before it."""
        with self._cv:
            if any(th == thread for _w, th in self._going):
                return {"running": True, "waiting": False, "ahead": 0}
            order = self._order()
            at = next((i for i, (_t, _w, th) in enumerate(order) if th == thread), None)
            if at is None:
                return {"running": False, "waiting": False, "ahead": 0}
            return {"running": False, "waiting": True, "ahead": at + len(self._going)}


_TURNS = _Turns(AT_ONCE, PER_PERSON)


class _Held:
    """The bytes of inputs the runner holds for runs waiting or going. A run whose inputs
    would take the total past `most` is refused before they are read, unless nothing else
    is held (one run's inputs always fit)."""

    def __init__(self, most: int):
        self._lock = threading.Lock()
        self._most = most
        self._now = 0

    def take(self, n: int) -> bool:
        with self._lock:
            if n and self._now and self._now + n > self._most:
                return False
            self._now += n
            return True

    def give(self, n: int) -> None:
        with self._lock:
            self._now -= n


_HELD = _Held(HELD_BYTES)


def free_mb() -> int | None:
    """The memory this server has free, in MB (what Linux says could be used without
    swapping), or None where that cannot be read (a Mac)."""
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def container_left_mb(root: Path = Path("/sys/fs/cgroup")) -> int | None:
    """The memory left under this container's own limit, in MB; None when it has no limit, or
    this is not a container. Inside a container /proc/meminfo shows the machine's memory,
    so a limit set for the container itself (Docker's --memory) is read from its control
    group: the limit less what is in use, not counting the file cache the kernel gives back
    when asked (as `docker stats` counts it)."""
    def number(path: Path) -> int | None:
        try:
            text = path.read_text().strip()
        except OSError:
            return None
        return int(text) if text.isdigit() else None

    def stat(path: Path, key: str) -> int:
        try:
            for line in path.read_text().splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[0] == key and parts[1].isdigit():
                    return int(parts[1])
        except OSError:
            pass
        return 0

    old = root / "memory"
    for limit, used, stats, cache in ((root / "memory.max", root / "memory.current", root / "memory.stat", "inactive_file"),
                                      (old / "memory.limit_in_bytes", old / "memory.usage_in_bytes", old / "memory.stat",
                                       "total_inactive_file")):
        most, now = number(limit), number(used)
        if most is None or now is None or most >= 1 << 60:   # "max", or the number that stands for no limit
            continue
        return max(0, most - max(0, now - stat(stats, cache))) // (1024 * 1024)
    return None


def room_mb() -> int | None:
    """What a process here may still take, in MB: the machine's free memory, or what is left
    under this container's own limit when that is less. None where neither can be read."""
    free, left = free_mb(), container_left_mb()
    if left is None:
        return free
    return left if free is None else min(free, left)


def _room(wait: float, gone=None) -> bool:
    """Wait until the server has the memory a box needs; False when the wait ran out."""
    deadline = time.monotonic() + max(0.0, wait)
    while True:
        free = free_mb()
        if not FREE_MB or free is None or free >= FREE_MB:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(min(1.0, max(0.1, deadline - time.monotonic())))
        if gone and gone():
            raise _Left()


def default_socket() -> Path:
    return Path(os.environ.get("CHIRON_RUNNER_SOCKET") or Path.home() / ".chiron-mcp" / "runner" / "runner.sock")


def _label(v, n: int = 80) -> str:
    """A value for the log line: plain characters only, short."""
    return LABEL.sub("_", str(v or "-"))[:n] or "-"


def box_spec(language: str) -> dict:
    """The one way a box is made: what Docker is asked for. Nothing in a request changes it.
    (As a command: docker run --rm -i --init --network none --read-only --tmpfs /tmp --tmpfs
    /work --user 65534:65534 --cap-drop ALL --security-opt no-new-privileges --ipc private
    --cgroupns private --pids-limit --memory --memory-swap --cpus --ulimit nofile, fsize, core
    --log-driver none.)"""
    host = {
        "NetworkMode": "none",                       # no network at all
        "ReadonlyRootfs": True,                      # read-only system files
        "Tmpfs": {"/tmp": f"rw,nosuid,nodev,size={TMP_MB}m,mode=1777",
                  "/work": f"rw,nosuid,nodev,size={WORK_MB}m,mode=1777"},
        "CapDrop": ["ALL"],                          # no Linux capabilities
        "SecurityOpt": ["no-new-privileges"],        # and no way to gain any
        "Privileged": False,
        # Its own message and control-group spaces, asked for by name: left to Docker's
        # default, a box on a machine with the older control groups (cgroup v1) is given the
        # machine's own view of them, and reads its place in the machine there.
        "IpcMode": "private",
        "CgroupnsMode": "private",
        "PidsLimit": PIDS,
        "Memory": MEMORY_BYTES, "MemorySwap": MEMORY_BYTES,   # the same: no swap on top
        "NanoCpus": NANO_CPUS,
        "Ulimits": [{"Name": "nofile", "Soft": 256, "Hard": 256},
                    {"Name": "fsize", "Soft": FILE_BYTES, "Hard": FILE_BYTES},
                    {"Name": "core", "Soft": 0, "Hard": 0}],
        "LogConfig": {"Type": "none", "Config": {}},  # Docker keeps no log of the output
        "Init": True,
        "AutoRemove": True,                          # deleted when the run ends
    }
    if RUNTIME:
        host["Runtime"] = RUNTIME
    return {
        "Image": IMAGES[language], "Cmd": [language, str(SECONDS)],
        "User": "65534:65534",                       # nobody
        "Labels": {"chiron-ask-run": "1"},
        "NetworkDisabled": True,
        "AttachStdin": True, "AttachStdout": True, "AttachStderr": True,
        "OpenStdin": True, "StdinOnce": True, "Tty": False,
        "HostConfig": host,
    }


# ---- Docker, over its own socket -----------------------------------------------------------
_REPLY_MAX = 8 * 1024 * 1024    # bytes of one reply of Docker's that the runner reads


class _DockerConnection(http.client.HTTPConnection):
    """HTTP to Docker's Unix socket."""

    def __init__(self, timeout: float):
        super().__init__("docker", timeout=timeout)

    def connect(self) -> None:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        try:
            s.connect(DOCKER_SOCKET)
        except BaseException:
            s.close()
            raise
        self.sock = s


def _unreached(exc: BaseException) -> str:
    """A failure to reach Docker at all, as a kind docker_trouble knows."""
    return f"cannot connect to the docker daemon ({type(exc).__name__})"


def _docker(method: str, path: str, body: dict | None = None, timeout: float = 30) -> tuple[int, bytes]:
    """One request to Docker and its reply: (status, body). _Trouble when Docker cannot be
    reached or does not answer as Docker does."""
    conn = _DockerConnection(timeout)
    try:
        try:
            conn.connect()
        except OSError as exc:
            raise _Trouble(_unreached(exc)) from None
        try:
            data = json.dumps(body).encode("utf-8") if body is not None else None
            conn.request(method, path, body=data, headers={"Content-Type": "application/json"} if data is not None else {})
            reply = conn.getresponse()
            return reply.status, reply.read(_REPLY_MAX)
        except (OSError, http.client.HTTPException) as exc:
            raise _Trouble(f"docker did not answer ({type(exc).__name__})", maybe=True) from None
    finally:
        conn.close()


def _words(body: bytes) -> str:
    """What Docker said in an error reply (for the kind of trouble; never passed on)."""
    try:
        said = json.loads(body).get("message")
    except (ValueError, AttributeError):
        said = None
    return str(said or body[:2000].decode("utf-8", "replace") or "docker reported an error")


def _attach(name: str) -> tuple[socket.socket, bytes]:
    """The box's input and output as one connection (made before the box starts, so nothing
    it writes is missed), and any bytes of its output that came with Docker's reply."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(START_GRACE)
        s.connect(DOCKER_SOCKET)
        s.sendall((f"POST /containers/{name}/attach?stream=1&stdin=1&stdout=1&stderr=1 HTTP/1.1\r\n"
                   "Host: docker\r\nUpgrade: tcp\r\nConnection: Upgrade\r\n\r\n").encode("ascii"))
        buf = bytearray()
        while b"\r\n\r\n" not in buf:
            chunk = s.recv(4096) if len(buf) < 65536 else b""
            if not chunk:
                raise _Trouble("docker did not answer the attach request as expected")
            buf += chunk
        head, _, rest = bytes(buf).partition(b"\r\n\r\n")
        first = head.split(b"\r\n", 1)[0].split(b" ", 2)
        status = int(first[1]) if len(first) > 1 and first[1].isdigit() else 0
        if status not in (101, 200):
            raise _Trouble(_words(rest))
        s.settimeout(None)       # a box may write nothing until its end; run_box keeps the time
        return s, rest
    except OSError as exc:
        s.close()
        raise _Trouble(_unreached(exc)) from None
    except BaseException:
        s.close()
        raise


# ---- a tar, read the plain way -------------------------------------------------------------
class _NotPlain(Exception):
    """An archive this reader does not take: cut short, or a header that does not add up."""


_NO_BYTES = (b"1", b"2", b"3", b"4", b"5", b"6")    # links, devices, folders, pipes: no bytes follow
_NAMED_APART = (b"L", b"K", b"x", b"g")             # the next member's name or facts, written apart
_FILE = (b"0", b"\0")


def _octal(field: bytes) -> int | None:
    """A number as a tar header writes one (octal digits, ended by a NUL or a space); None
    for anything else, the binary form used from 8 GB up included."""
    text = field.split(b"\0", 1)[0].strip(b" ")
    if not text or text.strip(b"01234567"):
        return None
    return int(text, 8)


def _members(blob):
    """The members of a tar archive: (name, kind, where, size) for each, in order; `kind` is
    the header's one-letter type, and the member's bytes are blob[where:where + size].

    It reads what the box's own tar program and Ask write (files and folders, their names
    in the header) and nothing more. A member of another kind is passed over by its stated
    size and left to the caller to refuse. Anything that does not add up (a wrong checksum,
    a size past the end, no end mark) raises _NotPlain, after the members before it. One
    pass over the bytes, never back, nothing followed or unpacked: no archive can make this
    loop or grow."""
    view = memoryview(blob)
    at, end = 0, len(view)
    while at + 512 <= end:
        head = bytes(view[at:at + 512])
        at += 512
        if not any(head):
            return                                  # the archive's end mark
        stated = _octal(head[148:156])
        if stated is None or stated != sum(head[:148]) + 256 + sum(head[156:]):
            raise _NotPlain("a header that is not a tar header")
        kind = head[156:157]
        size = 0 if kind in _NO_BYTES else _octal(head[124:136])
        if size is None or at + size > end:
            raise _NotPlain("a member whose size does not fit")
        name = head[:100].split(b"\0", 1)[0]
        if head[257:263] == b"ustar\0":             # a long path, written in two parts
            first = head[345:500].split(b"\0", 1)[0]
            if first:
                name = first + b"/" + name
        yield name.decode("utf-8", "replace"), kind, at, size
        at += (size + 511) // 512 * 512
    raise _NotPlain("no end mark")


def _shown(name: str) -> str:
    """A name some code chose, for a reason handed back: plain characters, short."""
    return re.sub(r"[^\x20-\x7e]", "?", name)[:80]


def _inputs(language: str, code: str, blob: bytes) -> list:
    """The box's inputs, as the pieces of one tar in order: the code as main.py / main.R,
    then the data files Ask sent, passed on as they came (plain files with plain names
    only; anything else is refused, and nothing after the last of them is passed on)."""
    source = code.encode("utf-8")
    info = tarfile.TarInfo(SOURCE[language])
    info.size, info.mode, info.mtime = len(source), 0o644, int(time.time())
    pieces: list = [info.tobuf(format=tarfile.USTAR_FORMAT), source, b"\0" * (-len(source) % 512)]
    if blob:
        stop = 0
        try:
            for name, kind, at, size in _members(blob):
                if kind not in _FILE or not DATA_NAME.match(name) or name in SOURCE.values():
                    raise Refused(f"input {_shown(name)!r} is not a data file with a plain name")
                stop = at + (size + 511) // 512 * 512
        except _NotPlain:
            raise Refused("the inputs are not a plain tar of data files") from None
        if stop > len(blob):
            raise Refused("the inputs are not a plain tar of data files")
        pieces.append(memoryview(blob)[:stop])
    pieces.append(b"\0" * 1024)                     # the archive's end mark
    return pieces


def _digits(text, most: int) -> int | None:
    """A small whole number a box wrote about its run; None for anything else."""
    text = (text or "").strip()
    return int(text) if 1 <= len(text) <= most and not text.strip("0123456789") else None


def _outputs(blob) -> tuple[dict, list[dict], list[str]]:
    """What the box handed back, read as untrusted: (its run facts, the files kept, why any
    others were not kept)."""
    facts: dict = {}
    files: list[dict] = []
    refused: list[str] = []
    uncounted = total = 0
    view = memoryview(blob)

    def no(why: str) -> None:
        nonlocal uncounted
        if len(refused) < REASONS_MAX:
            refused.append(why)
        else:
            uncounted += 1

    apart = False                # the member before gave this one's name some other way
    try:
        for full, kind, at, size in _members(blob):
            if kind in _NAMED_APART:
                apart = True
                continue
            odd, apart = apart, False
            if full.startswith("./"):
                full = full[2:]
            is_dir = kind == b"5" or (kind in _FILE and full.endswith("/"))
            is_file = kind in _FILE and not is_dir
            if is_dir:
                full = full.rstrip("/")
            if is_dir and not odd and full in ("", ".", "meta", "run"):
                continue
            if is_file and not odd and full in ("meta/.stdout", "meta/.stderr", "meta/.exit", "meta/.seconds"):
                key = full.split("/.", 1)[1]
                facts[key] = bytes(view[at:at + min(size, TEXT_MAX * 4)]).decode("utf-8", "replace")
                if key in ("stdout", "stderr") and size > TEXT_MAX * 4:
                    facts[key + "_cut"] = True
                continue
            if not full.startswith("run/"):
                no(f"{_shown(full)}: outside the working folder")
                continue
            name = full[len("run/"):]
            if is_dir:
                no(f"{_shown(name)}/: folders are not kept; save files directly in the working folder")
                continue
            if odd:
                no(f"{_shown(name)}: its name is too long, or written in a way the code box does not read")
                continue
            if not is_file:
                no(f"{_shown(name)}: not a plain file")
                continue
            if "/" in name:
                no(f"{_shown(name)}: in a folder; save files directly in the working folder")
                continue
            kind_of = KINDS.get(Path(name).suffix.lower())
            if not NAME.match(name) or kind_of is None:
                no(f"{_shown(name)}: only " + ", ".join(sorted(KINDS)) + " files with plain names are kept")
                continue
            if any(f["name"].lower() == name.lower() for f in files):
                no(f"{name}: a second file of that name")
                continue
            if size > FILE_MAX:
                no(f"{name}: {size:,} bytes, more than {FILE_MAX:,}")
                continue
            if len(files) >= FILES_MAX or total + size > FILES_TOTAL:
                no(f"{name}: no room (at most {FILES_MAX} files, {FILES_TOTAL:,} bytes in all)")
                continue
            total += size
            files.append({"name": name, "kind": kind_of, "bytes": size,
                          "data": base64.b64encode(view[at:at + size]).decode("ascii")})
    except _NotPlain:
        facts["broken"] = True
    if uncounted:
        refused.append(f"and {uncounted:,} more that were not kept")
    for key in ("stdout", "stderr"):
        if len(facts.get(key, "")) > TEXT_MAX:
            facts[key] = facts[key][:TEXT_MAX]
            facts[key + "_cut"] = True
    return facts, files, refused


def run_box(language: str, code: str, blob: bytes, gone=None) -> dict:
    """Run one box to the end and say what happened. `gone` says whether the asker has
    hung up: its box is stopped then, so the next person's run does not wait for it."""
    name = "ask-run-" + secrets.token_hex(8)
    stdin = _inputs(language, code, blob)
    started = time.time()
    got = {"out": bytearray(), "err": bytearray(), "overflow": False}
    said: list[str] = []         # Docker's own words: only their kind is ever passed on
    killed = left = made = False
    stream = None

    def feed():
        try:
            for piece in stdin:
                stream.sendall(piece)
        except OSError:
            pass
        finally:
            try:
                stream.shutdown(socket.SHUT_WR)      # the end of the box's input
            except OSError:
                pass

    def keep(kind: int, piece: bytes) -> bool:
        """One piece of the box's output (1) or of its start's own complaints (2); False to stop."""
        key, cap = ("out", OUTPUT_MAX) if kind == 1 else ("err", 65536)
        room = cap - len(got[key])
        got[key].extend(piece[:max(0, room)])
        if len(piece) > room and key == "out":
            got["overflow"] = True
            _kill(name)
            return False
        return True

    def drain(early: bytes):
        # Docker sends the two streams as frames: 8 bytes (which stream, then the size), then
        # that many bytes. Read as they come; nothing is held beyond the caps.
        head, kind, need = bytearray(), 0, 0
        chunk = early
        try:
            while True:
                i = 0
                while i < len(chunk):
                    if need == 0:
                        take = min(8 - len(head), len(chunk) - i)
                        head += chunk[i:i + take]
                        i += take
                        if len(head) == 8:
                            kind, need = head[0], int.from_bytes(head[4:8], "big")
                            head.clear()
                        continue
                    take = min(need, len(chunk) - i)
                    if not keep(kind, chunk[i:i + take]):
                        return
                    i += take
                    need -= take
                chunk = stream.recv(65536)
                if not chunk:
                    return
        except OSError:
            return

    try:
        try:
            status, body = _docker("POST", f"/containers/create?name={name}", box_spec(language), timeout=START_GRACE)
        except _Trouble as exc:
            made = exc.maybe        # asked, and no answer came: the box may be there all the same
            raise
        if status != 201:
            raise _Trouble(_words(body))
        made = True
        stream, early = _attach(name)
        status, body = _docker("POST", f"/containers/{name}/start", timeout=START_GRACE)
        if status not in (204, 304):
            raise _Trouble(_words(body))
        threads = [threading.Thread(target=feed, daemon=True), threading.Thread(target=drain, args=(early,), daemon=True)]
        for t in threads:
            t.start()
        deadline = time.monotonic() + SECONDS + START_GRACE
        while threads[1].is_alive() and time.monotonic() < deadline and not left:
            threads[1].join(timeout=1.0 if gone else max(0.1, deadline - time.monotonic()))
            left = bool(gone and threads[1].is_alive() and gone())
        if threads[1].is_alive():
            killed = True
            _kill(name)
            threads[1].join(timeout=15)
        threads[0].join(timeout=5)
    except _Trouble as exc:
        said.append(exc.said)
    finally:
        if stream is not None:
            for end_it in (lambda: stream.shutdown(socket.SHUT_RDWR), stream.close):
                try:
                    end_it()
                except OSError:
                    pass
        if made:
            _remove(name)

    facts, files, refused = _outputs(got["out"])
    got["out"] = bytearray()     # read; not held while the reply is made
    seconds = round(time.time() - started, 2)
    exit_code = _digits(facts.get("exit"), 3)
    timed_out = killed or (exit_code in (124, 137) and (_digits(facts.get("seconds"), 6) or 0) >= SECONDS)
    result = {
        "ok": exit_code == 0 and not facts.get("broken") and not got["overflow"],
        "exit": exit_code, "seconds": seconds,
        "stdout": facts.get("stdout", ""), "stderr": facts.get("stderr", ""),
        "stdout_cut": bool(facts.get("stdout_cut")), "stderr_cut": bool(facts.get("stderr_cut")),
        "files": files, "not_kept": refused,
        "limits": {"seconds": SECONDS, "memory": MEMORY, "cpus": CPUS, "processes": PIDS},
    }
    if left:
        result["problem"] = "The run was stopped: the answer it was for had ended."
    elif timed_out:
        result["problem"] = f"The code ran out of time ({SECONDS} seconds) and was stopped."
    elif got["overflow"]:
        result["problem"] = f"The code wrote more than {OUTPUT_MAX // (1024 * 1024)} MB of output; the box was stopped."
    elif exit_code == 137:
        result["problem"] = f"The code was stopped: it used more than its {MEMORY} of memory (or was killed)."
    elif facts.get("broken") or exit_code is None:
        kind = docker_trouble(" ".join(said) + " " + bytes(got["err"]).decode("utf-8", "replace"))
        result["problem"] = "The box did not finish normally" + (f": {kind}." if kind else ".")
    return result


# What Docker says when a box cannot start, by kind. Its own words never leave the runner:
# they name folders, images and ids of this server, and can repeat a file name the code chose.
_TROUBLE = (
    (("no such image", "unable to find image", "pull access denied", "manifest unknown"), "the box's image is not on this server"),
    (("cannot connect to the docker daemon", "permission denied while trying to connect", "is the docker daemon running",
      "docker did not answer"), "Docker could not be reached"),
    (("unknown or invalid runtime", "runtime not found", "runsc"), "the box's runtime is not set up on this server"),
    (("no space left on device",), "the server's disk is full"),
    (("cannot allocate memory", "out of memory"), "the server is out of memory"),
    (("is already in use by container",), "a box of that name was still there"),
)


def docker_trouble(said: str) -> str:
    """The kind of trouble in what Docker printed, in the runner's own words ('' for nothing)."""
    low = (said or "").lower()
    if not low.strip():
        return ""
    return next((kind for words, kind in _TROUBLE if any(w in low for w in words)), "Docker reported a problem starting or reading it")


def _kill(name: str) -> None:
    try:
        _docker("POST", f"/containers/{name}/kill", timeout=20)
    except _Trouble:
        pass


def reached() -> str:
    """Whether Docker answers on its socket, in a few words for the runner's own log."""
    try:
        status, _body = _docker("GET", "/_ping", timeout=5)
    except _Trouble:
        return f"Docker NOT reached at {DOCKER_SOCKET} (is it running, and may this user use its socket?)"
    return "Docker answers" if status == 200 else f"Docker answered {status} at {DOCKER_SOCKET}"


def _remove(name: str) -> None:
    """Make sure a finished box is gone (it removes itself; this is the second net). A slow
    Docker is not the run's failure: the next start of the runner sweeps up anything left."""
    try:
        _docker("DELETE", f"/containers/{name}?force=1&v=1", timeout=30)
    except _Trouble:
        print(f"runner: box {name} not removed yet; Docker was slow or away", file=sys.stderr, flush=True)


def sweep() -> int:
    """Remove boxes left by a runner that stopped mid-run (a crash, a reboot)."""
    try:
        only = urllib.parse.quote(json.dumps({"label": ["chiron-ask-run=1"]}))
        status, body = _docker("GET", f"/containers/json?all=1&filters={only}", timeout=30)
        left = [str(c["Id"]) for c in json.loads(body)] if status == 200 else []
    except (_Trouble, ValueError, KeyError, TypeError):
        return 0
    for cid in left:
        if re.fullmatch(r"[0-9a-f]{12,64}", cid):
            _remove(cid)
    return len(left)


def handle(header: dict, blob: bytes, gone=None) -> dict:
    """One request, checked, run in its turn, logged. `gone` says whether the asker has hung up."""
    if header.get("ping"):
        return {"ok": True, "languages": sorted(IMAGES), "seconds": SECONDS, "memory": MEMORY,
                "runtime": RUNTIME or "default", "at_once": AT_ONCE}
    if header.get("where"):
        # whether one conversation's run is going or still waiting its turn (for the page's label)
        return dict(_TURNS.where(str(header.get("thread") or "")), ok=True)
    language = str(header.get("language") or "").strip().lower()
    code = header.get("code")
    if language not in IMAGES:
        raise Refused("language is 'python' or 'r'")
    if not isinstance(code, str) or not code.strip():
        raise Refused("no code")
    if len(code) > CODE_MAX:
        raise Refused(f"the code is {len(code):,} characters; at most {CODE_MAX:,}")
    who, thread = _label(header.get("who")), str(header.get("thread") or "")
    try:
        waited = _TURNS.take(who, thread, WAIT, gone)
    except _Left:
        print(f"runner: {time.strftime('%Y-%m-%dT%H:%M:%S')} who={who} thread={_label(thread)} left the line: its answer had ended",
              file=sys.stderr, flush=True)
        raise Refused("the answer this run was for had ended") from None
    if waited is None:
        raise Refused(f"the code box is busy; tried for {WAIT} seconds. Try again in a minute.")
    try:
        if not _room(WAIT - waited, gone):
            raise Refused(f"the server is short of memory for a code box right now; tried for {WAIT} seconds. "
                          "Try again in a minute.")
        result = run_box(language, code, blob, gone)
    except _Left:
        raise Refused("the answer this run was for had ended") from None
    finally:
        _TURNS.give(who, thread)
    result["waited"] = round(waited, 1)
    print(f"runner: {time.strftime('%Y-%m-%dT%H:%M:%S')} who={_label(header.get('who'))} "
          f"dataset={_label(header.get('dataset'))} thread={_label(header.get('thread'))} lang={language} "
          f"code={len(code)}ch in={len(blob)}B waited={result['waited']} exit={result.get('exit')} seconds={result['seconds']} "
          f"files={len(result['files'])} not_kept={len(result['not_kept'])}"
          + (f" problem={_label(result.get('problem'), 60)}" if result.get("problem") else ""),
          file=sys.stderr, flush=True)
    return result


class _Handler(socketserver.StreamRequestHandler):
    timeout = 60

    def handle(self):
        try:
            line = self.rfile.readline(HEADER_MAX + 1)
            if not line.endswith(b"\n"):
                raise Refused("the request's first line is missing or too long")
            header = json.loads(line)
            if not isinstance(header, dict):
                raise Refused("the request's first line is not a JSON object")
            size = int(header.get("input_bytes") or 0)
            if size < 0 or size > INPUT_MAX:
                raise Refused(f"inputs of {size:,} bytes; at most {INPUT_MAX:,}")
            if not _HELD.take(size):
                raise Refused("the code box is holding a lot of data for other runs right now. Try again in a minute.")
            try:
                blob = self.rfile.read(size) if size else b""
                if len(blob) != size:
                    raise Refused("the inputs ended early")

                def gone() -> bool:
                    # nothing more is sent after a request, so an asker's socket that reads as
                    # ended means it hung up (its answer was stopped, or its own wait ran out)
                    try:
                        ready, _, _ = select.select([self.connection], [], [], 0)
                        return bool(ready) and self.connection.recv(1, socket.MSG_PEEK) == b""
                    except (OSError, ValueError):
                        return True

                reply = handle(header, blob, gone)
            finally:
                blob = b""
                _HELD.give(size)
        except Refused as exc:
            reply = {"ok": False, "refused": str(exc)}
        except (ValueError, TypeError, json.JSONDecodeError):
            reply = {"ok": False, "refused": "a bad request: not the one JSON line, then the inputs, that the runner takes"}
        except Exception as exc:  # noqa: BLE001  never take the runner down with one request
            # the kind of error and where, in the runner's log; never the error's own words,
            # here or in the reply (they name this server's folders and programs)
            faults.fault("runner", exc)
            reply = {"ok": False, "error": f"the code box failed in a way it did not expect ({type(exc).__name__})"}
        try:
            self.wfile.write(json.dumps(reply).encode("utf-8") + b"\n")
        except OSError:
            pass


class _Server(socketserver.ThreadingUnixStreamServer):
    """One thread for each asker, and no more than CONNECTIONS of them: one past that is
    told the box is busy, at once."""

    daemon_threads = True
    request_queue_size = 128     # askers that came in the same moment wait to be heard, not refused
    _places = threading.BoundedSemaphore(CONNECTIONS)

    def _busy(self, request) -> None:
        try:
            request.sendall(b'{"ok": false, "refused": "the code box is busy. Try again in a minute."}\n')
        except OSError:
            pass
        self.shutdown_request(request)

    def process_request(self, request, client_address):
        """A thread for this asker, if a place is free. The place is the thread's from the
        moment the thread exists: it gives it back when it ends, whatever stops this call
        meanwhile. (The signal that stops the runner lands here, in the main thread: giving
        the place back here as well gave it back twice, and closed a request its thread
        still had.)"""
        if not self._places.acquire(blocking=False):
            self._busy(request)
            return
        t = threading.Thread(target=self.process_request_thread, args=(request, client_address), daemon=True)
        try:
            t.start()
        except RuntimeError:
            # no thread to be had (the container's ceiling on processes): there is no thread
            # to give the place back, and the asker hears what one more than CONNECTIONS hears
            self._places.release()
            self._busy(request)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._places.release()


def serve(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    if path.exists() or path.is_symlink():
        path.unlink()
    old = os.umask(0o177)
    try:
        server = _Server(str(path), _Handler)
    finally:
        os.umask(old)
    os.chmod(path, 0o600)
    # a test runner beside the real one leaves the real one's boxes alone
    gone = sweep() if os.environ.get("CHIRON_RUNNER_SWEEP", "1") != "0" else 0
    print(f"runner: listening on {path}; boxes {IMAGES}; {SECONDS} s, {MEMORY}, {CPUS} CPU, "
          f"{AT_ONCE} at a time, {PER_PERSON} for one person; runtime {RUNTIME or 'default'}; "
          + (f"waits for {FREE_MB} MB free" if FREE_MB and free_mb() is not None else "does not wait for memory")
          + f"; {reached()}"
          + (f"; removed {gone} left-over boxes" if gone else ""), file=sys.stderr, flush=True)
    def stop(*_):
        raise SystemExit(0)

    # asked to stop (docker stop, a test ending): leave by the door, so the socket goes with it
    signal.signal(signal.SIGTERM, stop)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        try:
            path.unlink()
        except OSError:
            pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run Ask's code boxes (see the module's notes).")
    ap.add_argument("--socket", type=Path, default=None)
    args = ap.parse_args(argv)
    serve(args.socket or default_socket())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
