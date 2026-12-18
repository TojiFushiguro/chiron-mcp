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
answers with one JSON line. Nothing is written to disk here. Runs wait for a free slot (one
at a time by default), so a busy box never slows Chiron for everyone.

    python -m chiron_mcp.runner [--socket PATH]

Settings (environment), each with its default:
  CHIRON_RUNNER_SOCKET        ~/.chiron-mcp/runner/runner.sock (a short path: Unix sockets
                              allow about 100 characters)
  CHIRON_RUNNER_DOCKER        docker
  CHIRON_RUNNER_RUNTIME       (Docker's default; runsc for gVisor)
  CHIRON_RUNNER_IMAGE_PYTHON  ask-sandbox-python:1
  CHIRON_RUNNER_IMAGE_R       ask-sandbox-r:1
  CHIRON_RUNNER_SECONDS       60     the code's time limit
  CHIRON_RUNNER_MEMORY        768m   memory, scratch space included
  CHIRON_RUNNER_CPUS          1
  CHIRON_RUNNER_AT_ONCE       1      boxes running at the same time
  CHIRON_RUNNER_WAIT          90     seconds a run may wait for its turn
  CHIRON_RUNNER_SWEEP         1      remove boxes left by an earlier runner when starting
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import re
import secrets
import signal
import socketserver
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path

from chiron_mcp import faults

DOCKER = os.environ.get("CHIRON_RUNNER_DOCKER") or "docker"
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


SECONDS = _int_env("CHIRON_RUNNER_SECONDS", 60)
MEMORY = (os.environ.get("CHIRON_RUNNER_MEMORY") or "768m").strip()
CPUS = (os.environ.get("CHIRON_RUNNER_CPUS") or "1").strip()
AT_ONCE = _int_env("CHIRON_RUNNER_AT_ONCE", 1)
WAIT = _int_env("CHIRON_RUNNER_WAIT", 90)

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

# What a run may hand back, by kind. Anything else is refused, and says why.
KINDS = {
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image",
    ".csv": "table", ".tsv": "table",
    ".txt": "text", ".json": "text", ".md": "text",
    ".html": "page",
}
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
DATA_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}\.(csv|json|txt|md)$")
LABEL = re.compile(r"[^A-Za-z0-9@._:-]+")

_SLOTS = threading.BoundedSemaphore(AT_ONCE)


class Refused(Exception):
    """A request the runner will not run; the message says why."""


def default_socket() -> Path:
    return Path(os.environ.get("CHIRON_RUNNER_SOCKET") or Path.home() / ".chiron-mcp" / "runner" / "runner.sock")


def _label(v, n: int = 80) -> str:
    """A value for the log line: plain characters only, short."""
    return LABEL.sub("_", str(v or "-"))[:n] or "-"


def box_command(language: str, name: str) -> list[str]:
    """The one way a box is started. Nothing in a request changes it."""
    return [
        DOCKER, "run", "--rm", "-i", "--init",
        "--name", name, "--label", "chiron-ask-run=1",
        "--network", "none",
        "--read-only",
        "--tmpfs", f"/tmp:rw,nosuid,nodev,size={TMP_MB}m,mode=1777",
        "--tmpfs", f"/work:rw,nosuid,nodev,size={WORK_MB}m,mode=1777",
        "--user", "65534:65534",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--pids-limit", str(PIDS),
        "--memory", MEMORY, "--memory-swap", MEMORY,
        "--cpus", CPUS,
        "--ulimit", "nofile=256:256",
        "--ulimit", f"fsize={FILE_BYTES}:{FILE_BYTES}",
        "--ulimit", "core=0:0",
        "--log-driver", "none",
        *(["--runtime", RUNTIME] if RUNTIME else []),
        IMAGES[language], language, str(SECONDS),
    ]


def _inputs(language: str, code: str, blob: bytes) -> bytes:
    """The box's inputs: the code as main.py / main.R, and the data files Ask sent (plain
    names only; anything else in the tar is refused)."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as dst:
        def add(name: str, data: bytes) -> None:
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(data), 0o644, int(time.time())
            dst.addfile(info, io.BytesIO(data))

        add(SOURCE[language], code.encode("utf-8"))
        if blob:
            with tarfile.open(fileobj=io.BytesIO(blob), mode="r:") as src:
                for m in src:
                    if not m.isreg() or not DATA_NAME.match(m.name) or m.name in SOURCE.values():
                        raise Refused(f"input {m.name!r} is not a data file with a plain name")
                    f = src.extractfile(m)
                    add(m.name, f.read() if f else b"")
    return out.getvalue()


def _outputs(blob: bytes) -> tuple[dict, list[dict], list[str]]:
    """What the box handed back, read as untrusted: (its run facts, the files kept, why any
    others were not kept)."""
    facts: dict = {}
    files: list[dict] = []
    refused: list[str] = []
    total = 0
    try:
        tf = tarfile.open(fileobj=io.BytesIO(blob), mode="r:")
    except tarfile.TarError:
        return {"broken": True}, files, refused
    with tf:
        try:
            for m in tf:
                full = m.name[2:] if m.name.startswith("./") else m.name
                if full in ("", ".", "meta", "run") and m.isdir():
                    continue
                if full in ("meta/.stdout", "meta/.stderr", "meta/.exit", "meta/.seconds") and m.isreg():
                    key = full.split("/.", 1)[1]
                    f = tf.extractfile(m)
                    raw = f.read(TEXT_MAX * 4 + 1) if f else b""
                    facts[key] = raw.decode("utf-8", "replace")
                    if key in ("stdout", "stderr") and (len(raw) > TEXT_MAX * 4 or m.size > len(raw)):
                        facts[key + "_cut"] = True
                    continue
                if not full.startswith("run/"):
                    refused.append(f"{full}: outside the working folder")
                    continue
                name = full[len("run/"):]
                if m.isdir():
                    refused.append(f"{name}/: folders are not kept; save files directly in the working folder")
                    continue
                if not m.isreg():
                    refused.append(f"{name}: not a plain file")
                    continue
                if "/" in name:
                    refused.append(f"{name}: in a folder; save files directly in the working folder")
                    continue
                kind = KINDS.get(Path(name).suffix.lower())
                if not NAME.match(name) or kind is None:
                    refused.append(f"{name}: only " + ", ".join(sorted(KINDS)) + " files with plain names are kept")
                    continue
                if m.size > FILE_MAX:
                    refused.append(f"{name}: {m.size:,} bytes, more than {FILE_MAX:,}")
                    continue
                if len(files) >= FILES_MAX or total + m.size > FILES_TOTAL:
                    refused.append(f"{name}: no room (at most {FILES_MAX} files, {FILES_TOTAL:,} bytes in all)")
                    continue
                f = tf.extractfile(m)
                data = f.read(FILE_MAX + 1) if f else b""
                total += len(data)
                files.append({"name": name, "kind": kind, "bytes": len(data),
                              "data": base64.b64encode(data).decode("ascii")})
        except (tarfile.TarError, OSError, EOFError):
            facts["broken"] = True
    for key in ("stdout", "stderr"):
        if len(facts.get(key, "")) > TEXT_MAX:
            facts[key] = facts[key][:TEXT_MAX]
            facts[key + "_cut"] = True
    return facts, files, refused


def run_box(language: str, code: str, blob: bytes) -> dict:
    """Run one box to the end and say what happened."""
    name = "ask-run-" + secrets.token_hex(8)
    stdin = _inputs(language, code, blob)
    started = time.time()
    proc = subprocess.Popen(box_command(language, name), stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    got = {"out": bytearray(), "err": bytearray(), "overflow": False}

    def feed():
        try:
            proc.stdin.write(stdin)
        except (BrokenPipeError, OSError):
            pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

    def drain(stream, key, cap):
        while True:
            chunk = stream.read(65536)
            if not chunk:
                return
            if len(got[key]) + len(chunk) > cap:
                got[key].extend(chunk[: max(0, cap - len(got[key]))])
                if key == "out":
                    got["overflow"] = True
                    _kill(name)
                return
            got[key].extend(chunk)

    threads = [threading.Thread(target=feed, daemon=True),
               threading.Thread(target=drain, args=(proc.stdout, "out", OUTPUT_MAX), daemon=True),
               threading.Thread(target=drain, args=(proc.stderr, "err", 65536), daemon=True)]
    for t in threads:
        t.start()
    killed = False
    try:
        proc.wait(timeout=SECONDS + START_GRACE)
    except subprocess.TimeoutExpired:
        killed = True
        _kill(name)
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
    for t in threads:
        t.join(timeout=5)
    _remove(name)

    facts, files, refused = _outputs(bytes(got["out"]))
    seconds = round(time.time() - started, 2)
    try:
        exit_code = int((facts.get("exit") or "").strip())
    except ValueError:
        exit_code = None
    timed_out = killed or exit_code in (124, 137) and float((facts.get("seconds") or "0").strip() or 0) >= SECONDS
    result = {
        "ok": exit_code == 0 and not facts.get("broken") and not got["overflow"],
        "exit": exit_code, "seconds": seconds,
        "stdout": facts.get("stdout", ""), "stderr": facts.get("stderr", ""),
        "stdout_cut": bool(facts.get("stdout_cut")), "stderr_cut": bool(facts.get("stderr_cut")),
        "files": files, "not_kept": refused,
        "limits": {"seconds": SECONDS, "memory": MEMORY, "cpus": CPUS, "processes": PIDS},
    }
    if timed_out:
        result["problem"] = f"The code ran out of time ({SECONDS} seconds) and was stopped."
    elif got["overflow"]:
        result["problem"] = f"The code wrote more than {OUTPUT_MAX // (1024 * 1024)} MB of output; the box was stopped."
    elif exit_code == 137:
        result["problem"] = f"The code was stopped: it used more than its {MEMORY} of memory (or was killed)."
    elif facts.get("broken") or exit_code is None:
        kind = docker_trouble(bytes(got["err"]).decode("utf-8", "replace"))
        result["problem"] = "The box did not finish normally" + (f": {kind}." if kind else ".")
    return result


# What Docker says when a box cannot start, by kind. Its own words never leave the runner:
# they name folders, images and ids of this server, and can repeat a file name the code chose.
_TROUBLE = (
    (("no such image", "unable to find image", "pull access denied", "manifest unknown"), "the box's image is not on this server"),
    (("cannot connect to the docker daemon", "permission denied while trying to connect", "is the docker daemon running"),
     "Docker could not be reached"),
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
        subprocess.run([DOCKER, "kill", name], capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        pass


def _remove(name: str) -> None:
    """Make sure a finished box is gone (it removes itself, --rm; this is the second net). A slow
    Docker is not the run's failure: the next start of the runner sweeps up anything left."""
    try:
        subprocess.run([DOCKER, "rm", "-f", name], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        print(f"runner: box {name} not removed yet; Docker was slow", file=sys.stderr, flush=True)


def sweep() -> int:
    """Remove boxes left by a runner that stopped mid-run (a crash, a reboot)."""
    try:
        out = subprocess.run([DOCKER, "ps", "-aq", "--filter", "label=chiron-ask-run=1"],
                             capture_output=True, text=True, timeout=30).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return 0
    for cid in out:
        subprocess.run([DOCKER, "rm", "-f", cid], capture_output=True, timeout=20)
    return len(out)


def handle(header: dict, blob: bytes) -> dict:
    """One request, checked, run in its turn, logged."""
    if header.get("ping"):
        return {"ok": True, "languages": sorted(IMAGES), "seconds": SECONDS, "memory": MEMORY,
                "runtime": RUNTIME or "default", "at_once": AT_ONCE}
    language = str(header.get("language") or "").strip().lower()
    code = header.get("code")
    if language not in IMAGES:
        raise Refused("language is 'python' or 'r'")
    if not isinstance(code, str) or not code.strip():
        raise Refused("no code")
    if len(code) > CODE_MAX:
        raise Refused(f"the code is {len(code):,} characters; at most {CODE_MAX:,}")
    if not _SLOTS.acquire(timeout=WAIT):
        raise Refused(f"the code box is busy; tried for {WAIT} seconds. Try again in a minute.")
    try:
        result = run_box(language, code, blob)
    finally:
        _SLOTS.release()
    print(f"runner: {time.strftime('%Y-%m-%dT%H:%M:%S')} who={_label(header.get('who'))} "
          f"dataset={_label(header.get('dataset'))} thread={_label(header.get('thread'))} lang={language} "
          f"code={len(code)}ch in={len(blob)}B exit={result.get('exit')} seconds={result['seconds']} "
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
            blob = self.rfile.read(size) if size else b""
            if len(blob) != size:
                raise Refused("the inputs ended early")
            reply = handle(header, blob)
        except Refused as exc:
            reply = {"ok": False, "refused": str(exc)}
        except (ValueError, json.JSONDecodeError):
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
    daemon_threads = True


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
          f"{AT_ONCE} at a time; runtime {RUNTIME or 'default'}"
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
