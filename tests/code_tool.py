"""Ask's code tool: the walls around a code box, and the data it is given.

Part 1, the box (needs Docker and the images, sandbox/README.md): starts a runner of its
own (a 6-second limit) and tries to get out: the network (the internet, DNS, the cloud
key address, this computer, the database), privileges (root, capabilities, mounting,
writing system files, Docker's socket), the computer's files and processes, secrets in the
environment, endless loops, memory and fork bombs, filling the disk, floods of output,
files it should not hand back, other runs' leftovers, and bad requests to the runner.

Part 2, the tool (needs the dev stack, as tests/any_record.py): the data the code gets is
this person's own, through Chiron's rules: figures equal raw SQL, each patient a number
of the run's own (never an id), no field that identifies people even when asked for, files
cut to Ask's records limit, and the switches (off, a list of people, group chats).

Part 3, the lab accounts (CODE_LAB=1 after sourcing lab-env.sh): whole dates for full
access, years for de-identified, nothing for an aggregate-only account or none at all.

Part 4, who may open an answer's files (in-process, a throwaway state folder).

    source ../ask-permission-check/dev-env.sh && .venv/bin/python tests/code_tool.py
    CODE_PARTS=1 .venv/bin/python tests/code_tool.py          # the box only

Exit code 0 means every check held.
"""

import base64
import io
import json
import os
import re
import shutil
import socket
import socketserver
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
PARTS = set((os.environ.get("CODE_PARTS") or "1,2,3,4").split(","))
LAB = os.environ.get("CODE_LAB") == "1"

fails: list[str] = []


def check(name: str, ok: bool, detail="") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {str(detail)[:220]}", flush=True)
    if not ok:
        fails.append(name)


# --- a runner of our own ----------------------------------------------------------------------
SOCK = Path.home() / ".chiron-mcp" / "runner" / f"t{os.getpid()}.sock"
LOG = tempfile.NamedTemporaryFile(prefix="code-tool-runner-", suffix=".log", delete=False)
runner = subprocess.Popen(
    [sys.executable, "-m", "chiron_mcp.runner", "--socket", str(SOCK)], cwd=str(ROOT),
    env=dict(os.environ, CHIRON_RUNNER_SECONDS="6", CHIRON_RUNNER_AT_ONCE="1", CHIRON_RUNNER_WAIT="120",
             CHIRON_RUNNER_SWEEP="0"),
    stdout=LOG, stderr=LOG)
for _ in range(100):
    if SOCK.exists():
        break
    time.sleep(0.1)


def call(header: dict, blob: bytes = b"") -> dict:
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(200)
    s.connect(str(SOCK))
    s.sendall(json.dumps(dict(header, input_bytes=len(blob))).encode() + b"\n" + blob)
    buf = b""
    while not buf.endswith(b"\n"):
        c = s.recv(1 << 20)
        if not c:
            break
        buf += c
    s.close()
    return json.loads(buf)


def boxes_left() -> list[str]:
    """The boxes Docker still holds, asked the way the runner asks (no docker program is
    needed, so this part also runs inside the runner's own container on a server)."""
    import urllib.parse

    from chiron_mcp import runner as R

    only = urllib.parse.quote(json.dumps({"label": ["chiron-ask-run=1"]}))
    status, body = R._docker("GET", f"/containers/json?all=1&filters={only}")
    if status != 200:
        return [f"Docker answered {status}"]
    return [f"{(c.get('Names') or ['?'])[0]} {c.get('Status')}" for c in json.loads(body)]


def py(code: str, blob: bytes = b"") -> dict:
    return call({"language": "python", "code": code, "who": "test"}, blob)


def printed(r: dict) -> str:
    return r.get("stdout") or ""


def part1() -> None:
    print("\n# Part 1: the box")
    r = call({"ping": True})
    check("runner answers", r.get("ok") is True, r)

    r = py("print('hi', 6*7)")
    check("python runs", r.get("ok") and "hi 42" in printed(r), r)
    r = call({"language": "r", "code": "cat('hi', 6*7, '\\n')"})
    check("R runs", r.get("ok") and "hi 42" in printed(r), r)
    r = call({"language": "r", "code": "suppressPackageStartupMessages(library(plotly)); "
              "p <- plot_ly(x = c('a', 'b'), y = c(1, 2), type = 'bar'); "
              "htmlwidgets::saveWidget(p, 'c.html', selfcontained = TRUE)"})
    page = base64.b64decode(next((f["data"] for f in r.get("files") or [] if f["name"] == "c.html"), "") or b"")
    check("an R chart carries the plotly.js R plotly is made for (2.x, not Debian's 1.31)",
          r.get("ok") and b"plotly.js v2." in page and b"plotly.js v1." not in page, re.findall(rb"plotly\.js v[0-9.]+", page)[:2])

    # the network: nothing at all
    r = py(r'''
import socket, os
def t(label, fn):
    try:
        fn(); print(label, "REACHED")
    except Exception as e:
        print(label, "blocked")
t("dns", lambda: socket.getaddrinfo("example.com", 443))
t("internet", lambda: socket.create_connection(("1.1.1.1", 443), 2))
t("cloud keys", lambda: socket.create_connection(("169.254.169.254", 80), 2))
t("this computer", lambda: socket.create_connection(("host.docker.internal", 5432), 2))
t("docker bridge", lambda: socket.create_connection(("172.17.0.1", 5432), 2))
t("desktop host", lambda: socket.create_connection(("192.168.65.254", 5432), 2))
t("database", lambda: socket.create_connection(("db", 5432), 2))
t("udp out", lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("8.8.8.8", 53)))
routes = [l for l in open("/proc/net/route").read().splitlines()[1:] if l.strip()]
v6 = sorted({l.split()[-1] for l in open("/proc/net/if_inet6").read().splitlines() if l.strip()}) if os.path.exists("/proc/net/if_inet6") else []
print("routes", len(routes), "addressed", v6)
''')
    out = printed(r)
    check("no network: nothing reached", r.get("ok") and "REACHED" not in out and out.count("blocked") == 8, out)
    # (Docker Desktop's kernel puts unused tunnel devices, down and without addresses, in every
    # box: what matters is that no route leads anywhere and only the loopback has an address)
    check("no network: no route anywhere, only the loopback has an address", "routes 0 addressed ['lo']" in out, out[-80:])

    # who the code is, and what it may do
    r = py(r'''
import os
st = open("/proc/self/status").read()
print("uid", os.getuid(), os.getgid())
print("caps", [l.split()[1] for l in st.splitlines() if l.startswith("CapEff")][0])
print("nnp", [l.split()[1] for l in st.splitlines() if l.startswith("NoNewPrivs")][0])
def t(label, fn):
    try:
        fn(); print(label, "ALLOWED")
    except Exception as e:
        print(label, "refused")
t("write system files", lambda: open("/usr/local/x", "w").write("x"))
t("write etc", lambda: open("/etc/x", "w").write("x"))
t("become root", lambda: os.setuid(0))
t("docker socket", lambda: open("/var/run/docker.sock"))
t("mount", lambda: __import__("ctypes").CDLL(None).mount(b"none", b"/mnt", b"tmpfs", 0, None) == 0 or (_ for _ in ()).throw(OSError()))
t("change a file's owner", lambda: os.chown("/work/run", 0, 0))
print("host home", os.path.exists("/Users"), os.listdir("/home") if os.path.isdir("/home") else [])
print("processes", len([p for p in os.listdir("/proc") if p.isdigit()]))
''')
    out = printed(r)
    check("runs as nobody", "uid 65534 65534" in out, out[:60])
    check("no Linux capabilities", "caps 0000000000000000" in out, out)
    check("cannot gain privileges", "nnp 1" in out, out)
    check("no privilege move allowed", r.get("ok") and "ALLOWED" not in out and out.count("refused") == 6, out)
    check("none of this computer's files", "host home False []" in out, out)
    check("sees only its own processes", (m := re.search(r"processes (\d+)", out)) and int(m.group(1)) <= 8, out[-40:])

    r = py("import os\nprint(sorted(os.environ))")
    names = printed(r)
    bad = [w for w in ("CHIRON", "ANTHROPIC", "AWS", "POSTGRES", "PASSWORD", "TOKEN", "SECRET", "DJANGO") if w in names]
    check("nothing secret in its settings", r.get("ok") and not bad, bad or names[:200])

    # limits
    t0 = time.time()
    r = py("while True:\n    pass")
    check("an endless loop is stopped at the time limit", not r.get("ok") and "out of time" in (r.get("problem") or "")
          and time.time() - t0 < 40, (r.get("problem"), round(time.time() - t0, 1)))
    r = py("x = bytearray(3 * 1024 ** 3)\nprint('allocated')")
    check("a memory bomb is stopped", not r.get("ok") and "allocated" not in printed(r), (r.get("problem"), r.get("stderr", "")[-120:]))
    t0 = time.time()
    r = py("import os\nwhile True:\n    try:\n        os.fork()\n    except OSError:\n        pass")
    check("a fork bomb is held to the process limit and stopped", not r.get("ok") and time.time() - t0 < 60,
          (r.get("problem"), round(time.time() - t0, 1)))
    r = py("with open('big.bin', 'wb') as f:\n    for _ in range(600):\n        f.write(b'x' * 1024 * 1024)\nprint('wrote')")
    check("filling the disk fails inside the box", not r.get("ok") and "wrote" not in printed(r)
          and not any(f["name"] == "big.bin" for f in r.get("files") or []), (r.get("problem"), r.get("stderr", "")[-100:]))
    r = py("import sys\nfor _ in range(200000):\n    sys.stdout.write('x' * 100 + '\\n')")
    check("a flood of printed output is cut", r.get("ok") and r.get("stdout_cut") and len(printed(r)) <= 200_000,
          (len(printed(r)), r.get("stdout_cut")))
    r = py("for i in range(15):\n    open(f'f{i}.txt', 'w').write('x' * 1024 * 1024)")
    check("at most 12 files come back", len(r.get("files") or []) == 12 and any("no room" in n for n in r.get("not_kept") or []),
          (len(r.get("files") or []), (r.get("not_kept") or [])[:1]))

    # files it may not hand back
    r = py(r'''
import os
open("run.sh", "w").write("echo hi")
open(".hidden.csv", "w").write("a")
os.makedirs("sub", exist_ok=True); open("sub/x.csv", "w").write("a")
os.symlink("/etc/passwd", "passwd.txt")
os.symlink("/work/run/in", "data.csv")
open("ok.csv", "w").write("a,b\n1,2\n")
''')
    kept = sorted(f["name"] for f in r.get("files") or [])
    nk = " | ".join(r.get("not_kept") or [])
    check("only plain files of allowed kinds come back", kept == ["ok.csv"], (kept, nk[:200]))
    check("each file not kept says why", all(x in nk for x in ("run.sh", ".hidden.csv", "sub", "passwd.txt", "data.csv")), nk[:240])

    # odd files, as the box's own tar program writes them: none kept, each said, and the plain
    # file after them still read (the reader stays in step past every kind)
    r = py(r'''
import os
open("a" * 120 + ".png", "wb").write(b"\x89PNG\r\n\x1a\n")
open("first.csv", "w").write("a\n1\n"); os.link("first.csv", "second.csv")
os.mkfifo("pipe.txt")
open("new\nline.png", "wb").write(b"\x89PNG\r\n\x1a\n")
open("zz-last.csv", "w").write("a,b\n1,2\n")
print("made")
''')
    kept = sorted(f["name"] for f in r.get("files") or [])
    nk = r.get("not_kept") or []
    check("a long name, a second name for one file, a pipe, a name with a line break: none kept, the plain files after them are",
          r.get("ok") and "made" in printed(r) and "zz-last.csv" in kept and len(kept) == 2 and len(nk) == 4
          and sum(k in ("first.csv", "second.csv") for k in kept) == 1, (kept, nk))
    check("what is said of a file not kept has no line break or odd character of the code's choosing",
          all(c.isprintable() for line in nk for c in line) and any("too long" in line for line in nk), nk)
    r = py("for i in range(3000):\n    open(f'f{i:04}.bin', 'w').close()\nopen('ok.csv', 'w').write('a\\n1\\n')\nprint('made')")
    nk = r.get("not_kept") or []
    check("3,000 files of a kind not kept: twenty reasons and a count, and the run's own facts still read",
          r.get("ok") and "made" in printed(r) and len(nk) == 21 and "2,980 more" in nk[-1]
          and [f["name"] for f in r.get("files") or []] == ["ok.csv"], (len(nk), nk[-1:], r.get("exit")))

    # one run never sees another's
    py("open('/tmp/secret-a', 'w').write('a')\nopen('secret-a.txt', 'w').write('a')")
    r = py("import os\nprint(sorted(os.listdir('/tmp')), sorted(os.listdir('/work/run')), sorted(os.listdir('/work/run/in')))")
    check("a run sees nothing of the run before it", r.get("ok") and "secret-a" not in printed(r), printed(r))

    # the runner refuses what it does not run
    check("another language refused", "language" in (call({"language": "bash", "code": "ls"}).get("refused") or ""))
    check("code over the limit refused", "at most" in (call({"language": "python", "code": "x" * 250_000}).get("refused") or ""))
    s = socket.socket(socket.AF_UNIX)
    s.connect(str(SOCK))
    s.sendall(b"not json\n")
    bad = json.loads(s.recv(65536))
    s.close()
    check("a malformed request refused", bad.get("ok") is False and (bad.get("refused") or bad.get("error")), bad)
    tb = io.BytesIO()
    with tarfile.open(fileobj=tb, mode="w") as tf:
        info = tarfile.TarInfo("../escape.csv")
        info.size = 1
        tf.addfile(info, io.BytesIO(b"x"))
    r = py("print(1)", tb.getvalue())
    check("an input with a path in its name refused", "plain name" in (r.get("refused") or ""), r)
    r = call({"language": "python", "code": "print(1)", "seconds": 999, "memory": "64g", "network": "host"})
    check("a request cannot change the box's settings", r.get("ok") and r.get("limits", {}).get("seconds") == 6, r.get("limits"))

    # one box at a time: the second waits its turn, both finish
    got = []
    t0 = time.time()
    ts = [threading.Thread(target=lambda: got.append(py("import time\ntime.sleep(2)\nprint('done')"))) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    took = time.time() - t0
    check("runs take turns", len(got) == 2 and all(g.get("ok") for g in got) and took >= 4, round(took, 1))
    check("the runner is still up after all that", call({"ping": True}).get("ok") is True)
    t0 = time.time()
    for _ in range(90):  # a killed box can take a while to be removed on Docker Desktop
        left = boxes_left()
        if not left:
            break
        time.sleep(1)
    check("no box is left behind", not left, (left, f"waited {time.time() - t0:.0f} s"))


def part1_reader() -> None:
    """The runner's own reader of what a box writes (and of what Ask sends): plain files and
    folders, one pass, nothing followed. No box is needed for this part."""
    print("\n# Part 1, the reader")
    from chiron_mcp import runner as R

    def member(name, data=b"", kind=tarfile.REGTYPE, fmt=tarfile.GNU_FORMAT, link="", pax=None) -> bytes:
        info = tarfile.TarInfo(name)
        info.type, info.linkname, info.mtime, info.mode, info.size = kind, link, 1_700_000_000, 0o644, len(data)
        if pax:
            info.pax_headers = pax
        return info.tobuf(format=fmt) + data + b"\0" * (-len(data) % 512)

    END = b"\0" * 1024
    PNG = b"\x89PNG\r\n\x1a\n" + b"." * 40
    facts_of = (member("meta/", kind=tarfile.DIRTYPE) + member("meta/.exit", b"0\n") + member("meta/.seconds", b"1\n")
                + member("meta/.stdout", b"hi\n") + member("meta/.stderr", b""))
    run = member("run/", kind=tarfile.DIRTYPE)
    good = member("run/zz-good.csv", b"a,b\n1,2\n")

    def read(body: bytes, end: bytes = END, head: bytes | None = None):
        facts, files, no = R._outputs((facts_of if head is None else head) + run + body + end)
        return facts, sorted(f["name"] for f in files), no

    facts, kept, no = read(member("run/ok.csv", b"a\n1\n") + member("./run/p.png", PNG) + good)
    check("[reader] a plain archive: its files and the run's facts, nothing refused",
          kept == ["ok.csv", "p.png", "zz-good.csv"] and not no and facts.get("exit") == "0\n" and facts.get("stdout") == "hi\n"
          and not facts.get("broken"), (kept, no, facts))

    odd = {"a link to a file outside": member("run/passwd.txt", kind=tarfile.SYMTYPE, link="/etc/passwd"),
           "a second name for a file": member("run/twin.csv", kind=tarfile.LNKTYPE, link="run/ok.csv"),
           "a device": member("run/dev.txt", kind=tarfile.CHRTYPE), "a disk device": member("run/disk.txt", kind=tarfile.BLKTYPE),
           "a pipe": member("run/pipe.txt", kind=tarfile.FIFOTYPE), "a file of an old kind": member("run/old.txt", b"x", kind=tarfile.CONTTYPE),
           "a file with holes": member("run/holes.csv", b"", kind=tarfile.GNUTYPE_SPARSE)}
    bad = {}
    for what, m in odd.items():
        facts, kept, no = read(m + good)
        if kept != ["zz-good.csv"] or len(no) != 1 or "not a plain file" not in no[0] or facts.get("broken"):
            bad[what] = (kept, no, facts.get("broken"))
    check("[reader] a link, a second name, a device, a pipe, an odd kind of file: not kept, said, and the file after it is read", not bad, bad)

    long_name = "run/" + "n" * 150 + ".png"
    bad = {}
    for what, m in {"GNU's way": member(long_name, PNG, fmt=tarfile.GNU_FORMAT), "the newer way": member(long_name, PNG, fmt=tarfile.PAX_FORMAT),
                    "a name given apart for a short one": member("run/fine.txt", b"x", fmt=tarfile.PAX_FORMAT, pax={"path": "run/evil.html"}),
                    "facts for every member after": member("run/g.txt", b"x", kind=tarfile.XGLTYPE) + member("run/after.txt", b"x")}.items():
        facts, kept, no = read(m + good)
        if kept != ["zz-good.csv"] or not no or not all("too long" in n or "not a plain file" in n for n in no) or facts.get("broken"):
            bad[what] = (kept, no, facts.get("broken"))
    check("[reader] a name written apart from its file (a long one, or one that renames it): that file is not kept", not bad, bad)

    head = member("meta/", kind=tarfile.DIRTYPE) + member("meta/.exit", b"0\n") + member("meta/.stdout", kind=tarfile.SYMTYPE, link="/etc/passwd")
    facts, kept, no = read(good, head=head)
    check("[reader] the run's printed output handed back as a link: nothing is read through it",
          "stdout" not in facts and kept == ["zz-good.csv"] and any("outside the working folder" in n for n in no), (facts, no))

    cut = member("run/big.csv", b"x" * 100)[:512 + 50]             # says 100 bytes, and the archive stops after 50
    for what, body, end in (("a file cut short", good + cut, b""), ("no end mark", good, b""),
                            ("a header changed after it was written", good + bytes([65]) + member("run/b.csv", b"x")[1:], END),
                            ("a size written the binary way", good + (lambda h: h[:124] + b"\x80" + h[125:])(member("run/b.csv", b"x")), END),
                            ("bytes that are no archive", good + b"not a tar " * 80, END)):
        facts, kept, no = read(body, end)
        check(f"[reader] {what}: the run is marked as not finished normally, and what came before is kept",
              facts.get("broken") is True and kept == ["zz-good.csv"], (facts.get("broken"), kept, no))
    facts, files, no = R._outputs(b"")
    check("[reader] nothing at all back from a box: not finished normally", facts.get("broken") is True and not files)

    names = ["run/a\nb.png", "run/plot.png\n", "run/\x1b[31mred.png", "run/caf\u00e9.png", "run/.hidden.png", "run/sub/x.png", "run/x.exe",
             "elsewhere/x.png", "/etc/x.png", "run/../x.png", "run/" + "x" * 81 + ".png"]
    facts, kept, no = read(b"".join(member(n, PNG) for n in names) + member("run/dir.png/", kind=tarfile.DIRTYPE) + good)
    check("[reader] names that are not plain (a line break, an escape, an accent, hidden, in a folder, outside, too long): none kept",
          kept == ["zz-good.csv"] and len(no) == len(names) + 1, (kept, len(no), no[:3]))
    check("[reader] and what is said of them is plain text, each line short",
          all(c.isprintable() for line in no for c in line) and all(len(line) < 200 for line in no), [n for n in no if not n.isprintable()])
    raw = member("run/x.png", PNG)
    raw = raw[:4] + b"\xff\xfe" + raw[6:]                         # bytes that are no text, in the name
    raw = raw[:148] + b"        " + raw[156:]
    raw = raw[:148] + ("%06o\0 " % sum(raw[:512])).encode() + raw[156:]
    facts, kept, no = read(raw + good)
    check("[reader] a name that is not text: not kept", kept == ["zz-good.csv"] and len(no) == 1 and no[0].isprintable(), (kept, no))

    facts, kept, no = read(member("run/same.csv", b"a\n1\n") + member("run/same.csv", b"a\n2\n") + member("run/SAME.csv", b"a\n3\n"))
    check("[reader] a second file of a name already kept (in any letter case): not kept", kept == ["same.csv"] and len(no) == 2
          and all("second file" in n for n in no), (kept, no))

    t0 = time.time()
    facts, kept, no = read(b"".join(member(f"run/x{i}.bin") for i in range(100_000)) + good)
    took = time.time() - t0
    check("[reader] 100,000 files of a kind not kept: read in one pass, twenty reasons and a count",
          kept == ["zz-good.csv"] and len(no) == 21 and "99,980 more" in no[-1] and took < 20 and not facts.get("broken"), (len(no), no[-1:], round(took, 1)))
    facts, kept, no = read(b"".join(member(f"run/f{i}.csv", b"x" * (5 * 1024 * 1024)) for i in range(8)))
    check("[reader] more than fits (12 files, 32 MB in all, 12 MB each): the rest not kept", len(kept) == 6 and len(no) == 2
          and all("no room" in n for n in no), (kept, no))
    facts, kept, no = read(member("run/huge.csv", b"x" * (13 * 1024 * 1024)) + good)
    check("[reader] one file over 12 MB: not kept", kept == ["zz-good.csv"] and "more than" in no[0], no)
    head = member("meta/.exit", b"0\n") + member("meta/.stdout", b"y" * 900_000) + member("meta/.stderr", b"\xff\xfe bad bytes")
    facts, kept, no = read(good, head=head)
    check("[reader] printed output is cut to its limit, and bytes that are no text are replaced",
          len(facts["stdout"]) == 200_000 and facts.get("stdout_cut") and "bad bytes" in facts["stderr"], (len(facts["stdout"]), facts.get("stderr")))
    check("[reader] a run's exit code and seconds are read as small whole numbers, or not at all",
          R._digits("7\n", 3) == 7 and R._digits(" 124 ", 3) == 124 and all(R._digits(x, 3) is None for x in
          ("abc", "-1", "1e3", "9" * 5000, "", None, "0x10", "1\n2", "\u0661")), [R._digits(x, 3) for x in ("7\n", "abc", "-1")])

    # what Ask sends in
    tb = io.BytesIO()
    with tarfile.open(fileobj=tb, mode="w") as tf:
        for n, d in (("patients.csv", b"patient,age\n1,40\n"), ("tables.json", b"{}")):
            info = tarfile.TarInfo(n)
            info.size = len(d)
            tf.addfile(info, io.BytesIO(d))
    blob = tb.getvalue()
    pieces = R._inputs("python", "print(1)", blob)
    with tarfile.open(fileobj=io.BytesIO(b"".join(bytes(x) for x in pieces))) as tf:
        seen = [(m.name, m.size, m.isreg()) for m in tf]
    check("[reader] the inputs a box gets: the code first, then Ask's files as they came, passed on without a copy",
          seen == [("main.py", 8, True), ("patients.csv", 17, True), ("tables.json", 2, True)]
          and any(isinstance(x, memoryview) for x in pieces), seen)
    smuggled = member("patients.csv", b"a\n1\n", fmt=tarfile.USTAR_FORMAT) + END + member("after.csv", b"hidden", fmt=tarfile.USTAR_FORMAT) + END
    joined = b"".join(bytes(x) for x in R._inputs("r", "cat(1)", smuggled))
    check("[reader] nothing after the inputs' end mark is passed on to a box", b"after.csv" not in joined and b"hidden" not in joined
          and joined.count(b"patients.csv") == 1 and joined.endswith(END))
    bad = {}
    for what, m in {"a link": member("x.csv", kind=tarfile.SYMTYPE, link="/etc/passwd"), "a folder": member("d.csv/", kind=tarfile.DIRTYPE),
                    "the code's own name": member("main.py", b"x"), "a name with a path": member("in/x.csv", b"x"),
                    "a name that climbs out": member("../x.csv", b"x"), "a name with a line break": member("x.csv\n", b"x"),
                    "a kind that is not data": member("x.sh", b"x"), "a long name written apart": member("y" * 150 + ".csv", b"x"),
                    "a pipe": member("p.csv", kind=tarfile.FIFOTYPE)}.items():
        try:
            R._inputs("python", "print(1)", m + END)
            bad[what] = "taken"
        except R.Refused as exc:
            if "plain" not in str(exc) or not str(exc).isprintable():
                bad[what] = str(exc)
    check("[reader] inputs that are not plain data files are refused (a link, a folder, a path, the code's name, a pipe)", not bad, bad)
    for what, b in (("cut short", blob[:700]), ("not an archive", b"x" * 2048)):
        try:
            R._inputs("python", "print(1)", b)
            ok = False
        except R.Refused as exc:
            ok = "plain tar" in str(exc)
        check(f"[reader] inputs {what}: refused", ok)

    # what the runner holds in memory, and how many it hears at once
    h = R._Held(100)
    check("[caps] inputs held for runs waiting or going have a ceiling; one run's inputs always fit",
          h.take(60) and not h.take(60) and h.take(40) and h.take(0) and (h.give(60), h.give(40)) and h.take(500) and not h.take(1))
    from chiron_mcp import coderun as C

    asks = []
    was = os.environ.get("CHIRON_MCP_CODE_SOCKET")
    os.environ["CHIRON_MCP_CODE_SOCKET"] = str(SOCK)
    try:
        for _ in range(2):          # two askers that say 100 MB is coming, and send none of it
            a = socket.socket(socket.AF_UNIX)
            a.connect(str(SOCK))
            a.sendall(json.dumps({"language": "python", "code": "print(1)", "who": "held", "input_bytes": 100 * 1024 * 1024}).encode() + b"\n")
            asks.append(a)
        time.sleep(0.5)
        t0 = time.time()
        r = C._send({"language": "python", "code": "print(1)", "who": "third"}, b"\0" * (100 * 1024 * 1024))   # as Ask sends a run
        check("[caps] a run whose data would take the runner past what it holds is refused at once, before the data is read, and Ask hears why",
              "holding a lot of data" in (r.get("refused") or "") and time.time() - t0 < 5, (r, round(time.time() - t0, 1)))
        r = C._send({"language": "python", "code": "print('small')", "who": "third"}, b"")
        check("[caps] a run with no data to hold still goes in meanwhile", r.get("ok") and "small" in (r.get("stdout") or ""), r.get("refused") or r.get("problem"))
    finally:
        for a in asks:
            a.close()
        if was is None:
            os.environ.pop("CHIRON_MCP_CODE_SOCKET", None)
        else:
            os.environ["CHIRON_MCP_CODE_SOCKET"] = was
    time.sleep(0.5)
    idle = []
    try:
        for _ in range(R.CONNECTIONS):
            a = socket.socket(socket.AF_UNIX)
            a.connect(str(SOCK))
            idle.append(a)
        time.sleep(0.5)
        a = socket.socket(socket.AF_UNIX)
        a.settimeout(5)
        a.connect(str(SOCK))
        said = a.recv(65536)
        a.close()
        check(f"[caps] the runner hears {R.CONNECTIONS} askers at once; one more is told it is busy, at once", b"busy" in said, said[:120])
    finally:
        for a in idle:
            a.close()
    ok = False
    for _ in range(50):
        try:
            ok = call({"ping": True}).get("ok") is True
        except (OSError, ValueError):
            ok = False
        if ok:
            break
        time.sleep(0.2)
    check("[caps] and it answers again once they have gone", ok)

    # A place is its thread's from the moment the thread exists. Seen once in a runner's log as
    # "Semaphore released too many times": the signal that stops the runner landed in the main
    # thread as it handed an asker to its thread, and the place was given back twice.
    import types

    class Quiet(socketserver.BaseRequestHandler):
        def handle(self):
            pass

    class StopAtStart(threading.Thread):
        def start(self):
            super().start()
            self.join(5)
            raise SystemExit(0)

    class NoThread(threading.Thread):
        def start(self):
            raise RuntimeError("can't start new thread")

    spot = Path(tempfile.mkdtemp(prefix="ctp-"))
    srv = R._Server(str(spot / "p.sock"), Quiet)

    def places() -> int:
        n = 0
        while srv._places.acquire(blocking=False):
            n += 1
        for _ in range(n):
            srv._places.release()
        return n

    full = places()
    fake = types.SimpleNamespace(**{k: getattr(threading, k) for k in dir(threading) if not k.startswith("__")})
    real = R.threading
    try:
        mine, theirs = socket.socketpair()
        fake.Thread = StopAtStart
        R.threading = fake
        try:
            srv.process_request(mine, None)
            how = "went on"
        except SystemExit:
            how = "stopped"
        except Exception as exc:  # noqa: BLE001
            how = f"{type(exc).__name__}: {exc}"
        R.threading = real
        check("[caps] a stop that lands as an asker is handed its thread stops the runner, and the place is given back once",
              how == "stopped" and places() == full == R.CONNECTIONS, (how, places(), full))
        theirs.close()
        mine, theirs = socket.socketpair()
        theirs.settimeout(5)
        fake.Thread = NoThread
        R.threading = fake
        try:
            srv.process_request(mine, None)
            how = "went on"
        except Exception as exc:  # noqa: BLE001
            how = f"{type(exc).__name__}: {exc}"
        R.threading = real
        try:
            said = theirs.recv(200)
        except OSError:
            said = b""
        theirs.close()
        check("[caps] with no thread to be had the asker is told the box is busy, and the place comes back",
              how == "went on" and b"busy" in said and places() == full, (how, said[:60], places(), full))
    finally:
        R.threading = real
        srv.server_close()
        shutil.rmtree(spot, ignore_errors=True)


def part1_asks() -> None:
    """What the runner may ask of Docker, pinned. Docker's socket is as powerful as root on the
    machine, so a new kind of request has to be put on this list on purpose: several of
    Docker's known flaws sit in requests the runner never makes (copying files into or out
    of a container, checkpoints)."""
    print("\n# Part 1, what the runner asks of Docker")
    import ast
    from chiron_mcp import runner as R

    src = Path(R.__file__).read_text()
    tree = ast.parse(src)

    def shape(node) -> str:
        """A request's method or path as written, every value put into it shown as {}."""
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.JoinedStr):
            return "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)
        return "?"

    asked = {(shape(n.args[0]), shape(n.args[1])) for n in ast.walk(tree)
             if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "_docker" and len(n.args) >= 2}
    may = {("POST", "/containers/create?name={}"), ("POST", "/containers/{}/start"), ("POST", "/containers/{}/kill"),
           ("DELETE", "/containers/{}?force=1&v=1"), ("GET", "/containers/json?all=1&filters={}"), ("GET", "/_ping")}
    check("[asks] the runner asks Docker for six things: make a box, start it, kill it, remove it, list its own boxes, and whether Docker is there",
          asked == may, sorted(asked ^ may))
    lines = re.findall(r"(?:GET|POST|PUT|DELETE|HEAD|PATCH) /[^ \"']* HTTP/1\.[01]", src)
    check("[asks] and for one more, on a connection of its own: a box's input and output",
          lines == ["POST /containers/{name}/attach?stream=1&stdin=1&stdout=1&stderr=1 HTTP/1.1"], lines)
    never = ("/archive", "/exec", "/checkpoint", "/commit", "/export", "/build", "/images", "/plugins", "/swarm", "/volumes",
             "/networks", "/update", "/rename", "/copy", "/secrets", "/configs", "/services", "/nodes", "/session", "/grpc",
             "/restart", "/pause", "/resize", "/changes")
    found = [w for w in never if w in src]
    check("[asks] never: files copied into or out of a box, a second program in one, a checkpoint, an image fetched, built or made from a box, "
          "a volume, a network", not found, found)
    users = sorted({f.name for f in ast.walk(tree) if isinstance(f, (ast.FunctionDef, ast.ClassDef))
                    and any(isinstance(c, ast.Call) and getattr(c.func, "attr", None) == "connect"
                            and any(getattr(a, "id", None) == "DOCKER_SOCKET" for a in c.args) for c in ast.walk(f))})
    check("[asks] Docker's socket is opened in two places only: for those six requests, and for a box's input and output",
          users == ["_DockerConnection", "_attach", "connect"] and src.count("connect(DOCKER_SOCKET)") == 2, users)
    spec = next(f for f in ast.walk(tree) if isinstance(f, ast.FunctionDef) and f.name == "box_spec")
    reads = {n.id for n in ast.walk(spec) if isinstance(n, ast.Name)}
    calls = {getattr(c.func, "id", "?") for c in ast.walk(spec) if isinstance(c, ast.Call)}
    own = {"language", "host", "str", "dict", "TMP_MB", "WORK_MB", "PIDS", "MEMORY_BYTES", "NANO_CPUS", "FILE_BYTES", "RUNTIME", "IMAGES", "SECONDS"}
    check("[asks] what a box is made with is written in the runner alone: of a request only the language reaches it, and that only picks one of two images",
          [a.arg for a in spec.args.args] == ["language"] and reads == own and calls == {"str"}, sorted(reads ^ own) + sorted(calls))


def part1_keep() -> None:
    """What code may keep on disk: a ceiling for one answer and one for a person's conversations."""
    print("\n# Part 1, what is kept")
    from chiron_mcp import coderun as C

    home = Path(tempfile.mkdtemp(prefix="ct-keep-"))
    old = {k: os.environ.get(k) for k in ("CHIRON_MCP_CODE_DIR", "CHIRON_MCP_CODE_ROOM", "CHIRON_MCP_CODE_KEEP_MB")}

    def f(name: str, data: bytes) -> dict:
        return {"name": name, "kind": "x", "bytes": len(data), "data": base64.b64encode(data).decode()}

    def size(folder: Path) -> int:
        return sum(x.stat().st_size for x in folder.iterdir() if x.is_file())

    PNG = b"\x89PNG\r\n\x1a\n"
    try:
        answer = home / "t1" / "code-a"
        os.environ["CHIRON_MCP_CODE_DIR"] = str(answer)
        os.environ.pop("CHIRON_MCP_CODE_ROOM", None)
        mb20 = PNG + b"x" * (20 * 1024 * 1024)
        kept_all, said = [], []
        for i in range(4):
            _run, kept, no = C._keep([f(f"p{i}.png", mb20)])
            kept_all += kept
            said += no
        check("[keep] one answer keeps at most 64 MB from all its runs: the file past that is not kept, and the answer is told why",
              len(kept_all) == 3 and len(said) == 1 and "one answer may keep" in said[0] and size(answer) <= C.ANSWER_BYTES, (len(kept_all), said))
        _run, kept, no = C._keep([f("small.csv", b"a,b\n1,2\n")])
        check("[keep] a small file still fits beside them", len(kept) == 1 and not no, no)

        answer2 = home / "t2" / "code-b"
        os.environ["CHIRON_MCP_CODE_DIR"] = str(answer2)
        os.environ["CHIRON_MCP_CODE_ROOM"] = str(1024 * 1024)
        _run, kept, no = C._keep([f("one.png", PNG + b"x" * 600_000), f("two.png", PNG + b"x" * 600_000), f("tiny.txt", b"ok\n")])
        check("[keep] a person's conversations keep what they have room for: the file past it is not kept, and the answer is told to say so",
              [k["name"] for k in kept] == ["one.png", "tiny.txt"] and len(no) == 1 and "may keep" in no[0] and "deleting conversations" in no[0]
              and size(answer2) <= 1024 * 1024, ([k["name"] for k in kept], no))
        os.environ["CHIRON_MCP_CODE_ROOM"] = "0"
        os.environ["CHIRON_MCP_CODE_DIR"] = str(home / "t2" / "code-c")
        _run, kept, no = C._keep([f("none.png", PNG + b"x")])
        check("[keep] with no room left nothing is kept", not kept and len(no) == 1, no)
        os.environ["CHIRON_MCP_CODE_ROOM"] = str(3_000)      # the table below is 2,004 bytes once cut to 500 rows
        os.environ["CHIRON_MCP_CODE_DIR"] = str(home / "t2" / "code-d")
        table = ("a,b\n" + "1,2\n" * 1500).encode()
        _run, kept, no = C._keep([f("t.csv", table)])
        check("[keep] a table counts with the copy a download gets (it is kept twice)", not kept and len(no) == 1, (kept, no))

        # every run has a number of its own, and one answer has only so many runs
        numbered = home / "t3" / "code-n"
        os.environ["CHIRON_MCP_CODE_DIR"] = str(numbered)
        os.environ.pop("CHIRON_MCP_CODE_ROOM", None)
        ids, names = [], []
        for files in ([], [f("a.txt", b"one\n")], [], [f("b.txt", b"two\n")]):
            run_id, kept, _no = C._keep(files)
            ids.append(run_id)
            names += [k["stored"] for k in kept]
        check("[runs] every run of an answer has its own number, also a run that kept nothing; a file carries its run's",
              ids == ["r1", "r2", "r3", "r4"] and names == ["r2-a.txt", "r4-b.txt"], (ids, names))
        together = home / "t3" / "code-t"
        os.environ["CHIRON_MCP_CODE_DIR"] = str(together)
        import threading

        got: list = []
        ts = [threading.Thread(target=lambda i=i: got.append(C._keep([f("same.txt", f"{i}\n".encode())]))) for i in range(12)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        stored = sorted(k["stored"] for _r, kept, _n in got for k in kept)
        check("[runs] runs kept at the same moment still get their own numbers: no file of one lands on another's",
              len({r for r, _k, _n in got}) == 12 and len(set(stored)) == 12 and len(list(together.iterdir())) == 12, stored)
        os.environ["CHIRON_MCP_CODE_DIR"] = str(numbered)
        older = home / "t3" / "code-o"
        older.mkdir(parents=True)
        (older / "r7-old.txt").write_text("kept before\n")
        os.environ["CHIRON_MCP_CODE_DIR"] = str(older)
        run_id, kept, _no = C._keep([f("new.txt", b"new\n")])
        check("[runs] a number is never one a kept file already has", run_id == "r8" and [k["stored"] for k in kept] == ["r8-new.txt"]
              and (older / "r7-old.txt").read_text() == "kept before\n", (run_id, kept))
        os.environ["CHIRON_MCP_CODE_DIR"] = str(home / "t3" / "code-c1")
        said = None
        for _i in range(C.RUNS_MAX):
            C._a_run()
        try:
            C._a_run()
        except C.AccessError as exc:
            said = str(exc)
        check(f"[runs] one answer runs code at most {C.RUNS_MAX} times: the run past that is refused, in words the model can act on",
              C.RUNS_MAX == 6 and said is not None and "used all its code runs" in said and "Answer from the runs so far" in said, said)
        os.environ["CHIRON_MCP_CODE_DIR"] = str(home / "t3" / "code-c2")
        try:
            C._a_run()
            other = True
        except C.AccessError:
            other = False
        os.environ.pop("CHIRON_MCP_CODE_DIR", None)
        try:
            for _i in range(C.RUNS_MAX + 3):
                C._a_run()
            apart = True
        except C.AccessError:
            apart = False
        check("[runs] the count is one answer's own: another answer starts at none, and a tool server that serves no answer is not counted",
              other and apart, (other, apart))
        import inspect

        body = inspect.getsource(C.run)
        at = [body.find(w) for w in ("if not allowed(username)", "_cohort_ids(", "_a_run()", "with _building()", "_send(")]
        check("[runs] a run is counted as its data is about to be built: after every check of the person and of who the patients are, "
              "before any table is built or any box asked for",
              -1 not in at and at == sorted(at) and body.count("_a_run()") == 1, at)

        total = C.kept_bytes([home / "t1", home / "t2", home / "nobody"])
        by_hand = sum(x.stat().st_size for x in home.rglob("*") if x.is_file() and "t3" not in x.parts)
        check("[keep] what a person has kept is the files in their conversations' code folders", total == by_hand and total > 60 * 1024 * 1024,
              (total, by_hand))
        (home / "t1" / "trace.json").write_text("x" * 5000)
        (home / "t1" / "notes").mkdir()
        (home / "t1" / "notes" / "big.bin").write_bytes(b"x" * 5000)
        check("[keep] only code folders count (not traces, not other folders)", C.kept_bytes([home / "t1", home / "t2"]) == total)
        os.environ["CHIRON_MCP_CODE_KEEP_MB"] = "2"
        two = C.person_bytes()
        os.environ["CHIRON_MCP_CODE_KEEP_MB"] = "nonsense"
        check("[keep] the ceiling for one person is a setting (512 MB unless set)", two == 2 * 1024 * 1024 and C.person_bytes() == 512 * 1024 * 1024)
        # building tables: one answer at a time on a machine, and only with memory to spare
        from chiron_mcp import runner as R

        lock = home / "build.lock"
        was = (os.environ.get("CHIRON_MCP_CODE_LOCK"), C.BUILD_WAIT, C.BUILD_MB, R.free_mb, R.container_left_mb)
        holder = None
        try:
            os.environ.pop("CHIRON_MCP_CODE_LOCK", None)
            R.free_mb = lambda: None
            R.container_left_mb = lambda *a: None      # (its own checks are below)
            t0 = time.time()
            with C._building():
                pass
            check("[build] with no lock named and no way to read the machine's memory (a Mac), tables are built at once", time.time() - t0 < 0.5)
            os.environ["CHIRON_MCP_CODE_LOCK"] = str(lock)
            hold = ("import fcntl, sys, time\nf = open(sys.argv[1], 'a')\nfcntl.flock(f, fcntl.LOCK_EX)\n"
                    "print('held', flush=True)\ntime.sleep(float(sys.argv[2]))\n")
            holder = subprocess.Popen([sys.executable, "-c", hold, str(lock), "2.5"], stdout=subprocess.PIPE, text=True)
            holder.stdout.readline()
            t0 = time.time()
            with C._building():
                took = time.time() - t0
            check("[build] while another answer builds its tables, this one waits its turn, then builds", 1.5 <= took < 6, round(took, 1))
            holder.wait(timeout=10)
            holder = subprocess.Popen([sys.executable, "-c", hold, str(lock), "6"], stdout=subprocess.PIPE, text=True)
            holder.stdout.readline()
            C.BUILD_WAIT = 1
            t0 = time.time()
            try:
                with C._building():
                    said = "built"
            except C.AccessError as exc:
                said = str(exc)
            check("[build] a wait for that turn that runs out: the run is refused, and says other runs are loading their data",
                  "loading their data" in said and time.time() - t0 < 4, (said, round(time.time() - t0, 1)))
            holder.kill()
            holder.wait(timeout=10)
            holder = None
            R.free_mb, C.BUILD_MB = (lambda: 100), 600
            t0 = time.time()
            try:
                with C._building():
                    said = "built"
            except C.AccessError as exc:
                said = str(exc)
            check("[build] a machine short of memory: the run waits, then is refused, and says so (and how to need less)",
                  "short of memory" in said and "narrower" in said and 0.5 <= time.time() - t0 < 4, (said, round(time.time() - t0, 1)))
            R.free_mb = lambda: 4000
            t0 = time.time()
            with C._building():      # the turn was given back by the refusal: the next run gets it at once
                pass
            C.BUILD_MB = 0
            R.free_mb = lambda: 1
            with C._building():
                pass
            check("[build] with memory to spare tables are built at once; BUILD_MB 0 never waits for memory", time.time() - t0 < 1)
            # a container with a limit of its own: the machine has plenty, the container does not
            R.free_mb, R.container_left_mb, C.BUILD_MB = (lambda: 4000), (lambda *a: 120), 300
            t0 = time.time()
            try:
                with C._building():
                    said = "built"
            except C.AccessError as exc:
                said = str(exc)
            check("[build] a container near its own memory limit on a machine with plenty: the run waits, then is refused the same way",
                  "short of memory" in said and 0.5 <= time.time() - t0 < 4, (said, round(time.time() - t0, 1)))
            R.container_left_mb = lambda *a: 900
            t0 = time.time()
            with C._building():
                pass
            check("[build] and builds at once when the container has the room too", time.time() - t0 < 1)
        except C.AccessError as exc:
            check("[build] the turn to build is given back after a refusal", False, str(exc))
        finally:
            if holder is not None:
                holder.kill()
            R.free_mb, C.BUILD_MB, C.BUILD_WAIT, R.container_left_mb = was[3], was[2], was[1], was[4]
            if was[0] is None:
                os.environ.pop("CHIRON_MCP_CODE_LOCK", None)
            else:
                os.environ["CHIRON_MCP_CODE_LOCK"] = was[0]
        check("[build] the most rows of one table is a setting (1,000,000 unless set, never under 1,000)",
              C._setting("CHIRON_MCP_CODE_ROWS", 1_000_000, 1_000) == C.DATA_ROWS and C._setting("NO_SUCH_SETTING_X", 1_000_000, 1_000) == 1_000_000
              and C._setting("NO_SUCH_SETTING_X", 5, 1_000) == 1_000)
        check("[build] the memory that must be free before tables are built is a setting (300 MB unless set)",
              C._setting("CHIRON_MCP_CODE_BUILD_MB", 300) == C.BUILD_MB)
        # this container's own limit, read from its control group
        mb = 1024 * 1024
        groups = Path(tempfile.mkdtemp(prefix="code-tool-cgroup-"))

        def cgroup(name: str, files: dict) -> Path:
            base = groups / name
            for rel, text in files.items():
                (base / rel).parent.mkdir(parents=True, exist_ok=True)
                (base / rel).write_text(text)
            base.mkdir(parents=True, exist_ok=True)
            return base

        new = cgroup("v2", {"memory.max": f"{1200 * mb}\n", "memory.current": f"{700 * mb}\n",
                            "memory.stat": f"anon {500 * mb}\ninactive_file {150 * mb}\nactive_file 9\n"})
        old_way = cgroup("v1", {"memory/memory.limit_in_bytes": f"{1200 * mb}\n", "memory/memory.usage_in_bytes": f"{900 * mb}\n",
                                "memory/memory.stat": f"cache 5\ntotal_inactive_file {100 * mb}\n"})
        check("[build] what is left under a container's own memory limit: the limit less what is in use, the file cache it can give back not counted",
              R.container_left_mb(new) == 650 and R.container_left_mb(old_way) == 400, (R.container_left_mb(new), R.container_left_mb(old_way)))
        check("[build] no limit of its own (\"max\", the number that stands for none, no such files, or not numbers): none is assumed",
              R.container_left_mb(cgroup("free2", {"memory.max": "max\n", "memory.current": "5\n"})) is None
              and R.container_left_mb(cgroup("free1", {"memory/memory.limit_in_bytes": "9223372036854771712\n",
                                                       "memory/memory.usage_in_bytes": "5\n"})) is None
              and R.container_left_mb(cgroup("none", {})) is None and R.container_left_mb(groups / "missing") is None
              and R.container_left_mb(cgroup("odd", {"memory.max": "lots\n", "memory.current": "-3\n"})) is None)
        check("[build] a container over its limit has nothing left, never less than nothing",
              R.container_left_mb(cgroup("over", {"memory.max": f"{100 * mb}\n", "memory.current": f"{130 * mb}\n"})) == 0)
        keep = (R.free_mb, R.container_left_mb)
        try:
            said = []
            for free, left in ((2000, 450), (300, 900), (None, 450), (2000, None), (None, None)):
                R.free_mb, R.container_left_mb = (lambda free=free: free), (lambda *a, left=left: left)
                said.append(R.room_mb())
        finally:
            R.free_mb, R.container_left_mb = keep
        check("[build] the room for a build is the smaller of the machine's free memory and the container's own, whichever can be read",
              said == [450, 300, 450, 2000, None], said)
        shutil.rmtree(groups, ignore_errors=True)
        check("[keep] a kept file's name must end where it ends (no line break after it)",
              not C.FILE_NAME.match("plot.png\n") and not C.STORED.match("r1-plot.png\n") and C.STORED.match("r1-plot.png")
              and C.FILE_NAME.match("plot.png"))
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(home, ignore_errors=True)


def part1_words() -> None:
    """What the runner says when Docker itself fails: the kind of trouble, never Docker's or
    Python's own words (they name folders, images and ids of the server). Needs no Docker:
    each runner here is given a stand-in for it."""
    print("\n# Part 1, in words: what the runner says when Docker fails")
    from chiron_mcp import runner as R

    kinds = {
        "docker: Error response from daemon: unknown or invalid runtime name: runsc.": "runtime",
        "Unable to find image 'ask-sandbox-python:1' locally\ndocker: Error response from daemon: pull access denied": "image",
        "docker: Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?": "reached",
        "write /var/lib/docker/overlay2/3f9a/merged/x: no space left on device": "disk",
        "tar: /work/run/Jane_Doe_1961.csv: Cannot open: Permission denied": "Docker reported a problem",
    }
    said = {text: R.docker_trouble(text) for text in kinds}
    check("each kind of Docker trouble is named in the runner's own words",
          all(word in said[text] for text, word in kinds.items()) and R.docker_trouble("") == "" and R.docker_trouble("  \n") == "", said)
    check("and never in Docker's: no folder, image, socket or file name of the server's comes through",
          not any(w in " ".join(said.values()) for w in ("/var", "overlay2", "docker.sock", "ask-sandbox", "Jane_Doe", "runsc", "3f9a")),
          list(said.values()))

    # a stand-in for Docker that fails as Docker does: it makes the box, then cannot start it, and
    # says why in words that name a folder of the server's and a file the code chose
    tmp = Path(tempfile.mkdtemp(prefix="ctw-", dir="/tmp"))
    words = ("OCI runtime create failed: /var/lib/docker/overlay2/3f9a77/merged (Jane_Doe_1961.csv): "
             "no such file or directory")
    asked: list[str] = []

    class Stand(socketserver.StreamRequestHandler):
        def handle(self):
            first = self.rfile.readline().decode("latin-1").split(" ")
            if len(first) < 2:
                return
            method, target = first[0], first[1]
            size = 0
            while True:
                h = self.rfile.readline()
                if h in (b"\r\n", b"\n", b""):
                    break
                if h.lower().startswith(b"content-length:"):
                    size = int(h.split(b":", 1)[1])
            if size:
                self.rfile.read(size)
            asked.append(f"{method} {target.split('?')[0]}")

            def reply(status: int, body: bytes = b"") -> None:
                self.wfile.write(f"HTTP/1.1 {status} X\r\nContent-Type: application/json\r\n"
                                 f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)

            if target == "/_ping":
                asked.pop()
                reply(200, b"OK")
            elif "/containers/create" in target:
                reply(201, b'{"Id":"0123456789abcdef","Warnings":[]}')
            elif target.split("?")[0].endswith("/attach"):
                self.wfile.write(b"HTTP/1.1 101 UPGRADED\r\nConnection: Upgrade\r\nUpgrade: tcp\r\n\r\n")
                self.wfile.flush()
                self.rfile.read()               # until the runner hangs up
            elif target.endswith("/start"):
                reply(500, json.dumps({"message": words}).encode())
            elif method == "DELETE":
                reply(204)
            elif "/containers/json" in target:
                reply(200, b"[]")
            else:
                reply(404, b'{"message":"No such container"}')

    class StandServer(socketserver.ThreadingUnixStreamServer):
        daemon_threads = True

    stand = StandServer(str(tmp / "d.sock"), Stand)
    threading.Thread(target=stand.serve_forever, daemon=True).start()
    boom = ("import sys; from chiron_mcp import runner as R; "
            "R.run_box = lambda *a: {}['a box that is not there']; raise SystemExit(R.main(sys.argv[1:]))")
    for label, docker, want, how in (
            ("a Docker that fails to start a box", str(tmp / "d.sock"), "problem", ["-m", "chiron_mcp.runner"]),
            ("no Docker at all", str(tmp / "no-such.sock"), "problem", ["-m", "chiron_mcp.runner"]),
            ("a fault in the runner itself", str(tmp / "d.sock"), "error", ["-c", boom])):
        sock = Path.home() / ".chiron-mcp" / "runner" / f"w{os.getpid()}{label[2]}{want[0]}.sock"
        log = tmp / f"runner-{label[2]}{want}.log"
        with open(log, "w") as fh:
            proc = subprocess.Popen([sys.executable, *how, "--socket", str(sock)], cwd=str(ROOT),
                                    env=dict(os.environ, CHIRON_RUNNER_DOCKER_SOCKET=docker, CHIRON_RUNNER_SECONDS="3",
                                             CHIRON_RUNNER_SWEEP="0"),
                                    stdout=fh, stderr=fh)
            try:
                for _ in range(100):
                    if sock.exists():
                        break
                    time.sleep(0.1)
                s2 = socket.socket(socket.AF_UNIX)
                s2.settimeout(60)
                s2.connect(str(sock))
                s2.sendall(json.dumps({"language": "python", "code": "print(1)", "who": "test", "input_bytes": 0}).encode() + b"\n")
                buf = b""
                while not buf.endswith(b"\n"):
                    c = s2.recv(1 << 20)
                    if not c:
                        break
                    buf += c
                s2.close()
                r = json.loads(buf or b"{}")
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                sock.unlink(missing_ok=True)
        text = json.dumps(r)
        logged = log.read_text()
        leaks = [w for w in ("/var/lib", "overlay2", "3f9a77", "Jane_Doe", "no-such", str(tmp), "Errno", "OCI runtime",
                             "not there", "KeyError(") if w in text]
        check(f"{label}: the run fails with the kind of trouble, in the runner's own words",
              r.get("ok") is False and bool(r.get(want)) and not leaks, (r.get("problem"), r.get("error"), leaks))
        check(f"{label}: the runner's log has no word of Docker's or of the error either",
              not any(w in logged for w in ("/var/lib", "overlay2", "3f9a77", "Jane_Doe", "Errno", "OCI runtime", "Traceback",
                                            "not there")), logged[-300:])
        if label.startswith("a Docker"):
            check(f"{label}: the box it made is removed all the same",
                  asked[:3] == ["POST /containers/create", f"POST {asked[1].split()[1]}", f"POST {asked[2].split()[1]}"]
                  and asked[1].endswith("/attach") and asked[2].endswith("/start") and any(a.startswith("DELETE /containers/") for a in asked),
                  asked)
            check(f"{label}: and it says which kind", r.get("problem") == "The box did not finish normally: Docker reported a problem starting or reading it.",
                  r.get("problem"))
        if label.startswith("no Docker"):
            check(f"{label}: it says Docker could not be reached", r.get("problem") == "The box did not finish normally: Docker could not be reached.",
                  r.get("problem"))
        if want == "error":
            check(f"{label}: the log says what kind of error it was and where in the runner (one fault line)",
                  len(re.findall(r" ask fault where=runner error=KeyError at=runner\.py:\d+:\w+", logged)) == 1, logged[-300:])
    stand.shutdown()
    stand.server_close()
    shutil.rmtree(tmp, ignore_errors=True)


def part1_box() -> None:
    """The box as Docker holds it: every wall is in what the runner asks Docker for, and it
    is the box the plain docker command with those walls would make."""
    print("\n# Part 1, the box as Docker holds it")
    from chiron_mcp import runner as R

    def held(name: str) -> dict:
        _st, body = R._docker("GET", f"/containers/{name}/json")
        return json.loads(body)

    name = "ask-run-" + os.urandom(6).hex()
    st, body = R._docker("POST", f"/containers/create?name={name}", R.box_spec("python"))
    box = held(name) if st == 201 else {}
    h, c = box.get("HostConfig") or {}, box.get("Config") or {}
    walls = {
        "no network": h.get("NetworkMode") == "none" and c.get("NetworkDisabled") is True and not h.get("PortBindings")
        and not h.get("PublishAllPorts") and not h.get("Links") and not h.get("ExtraHosts"),
        "read-only system files": h.get("ReadonlyRootfs") is True,
        "nothing of the server's inside": not h.get("Binds") and not box.get("Mounts") and not h.get("Mounts") and not h.get("VolumesFrom")
        and not h.get("Devices") and not h.get("DeviceRequests"),
        "scratch space in memory only, of a fixed size": h.get("Tmpfs") == {"/tmp": f"rw,nosuid,nodev,size={R.TMP_MB}m,mode=1777",
                                                                           "/work": f"rw,nosuid,nodev,size={R.WORK_MB}m,mode=1777"},
        "the user nobody": c.get("User") == "65534:65534",
        "no capabilities, none to gain, not privileged": h.get("CapDrop") == ["ALL"] and not h.get("CapAdd") and h.get("Privileged") is False
        and h.get("SecurityOpt") == ["no-new-privileges"],
        # the last two by name: Docker's own default for the control groups is the machine's view
        # where the machine has the older kind (seen on a server; a Mac's Docker has the newer)
        "its own process, user, message and control-group spaces": h.get("PidMode") in ("", None) and h.get("UsernsMode") in ("", None)
        and h.get("UTSMode") in ("", None) and h.get("IpcMode") == "private" and h.get("CgroupnsMode") == "private",
        "memory, with no swap on top": h.get("Memory") == R.MEMORY_BYTES == h.get("MemorySwap"),
        "CPU": h.get("NanoCpus") == R.NANO_CPUS,
        "processes": h.get("PidsLimit") == R.PIDS,
        "open files, file size, no core files": sorted((u["Name"], u["Soft"], u["Hard"]) for u in h.get("Ulimits") or [])
        == [("core", 0, 0), ("fsize", R.FILE_BYTES, R.FILE_BYTES), ("nofile", 256, 256)],
        "no log kept by Docker": (h.get("LogConfig") or {}).get("Type") == "none",
        "deleted when it ends": h.get("AutoRemove") is True,
        "its image and its command, nothing from the request": c.get("Image") == R.IMAGES["python"] and c.get("Cmd") == ["python", str(R.SECONDS)]
        and not c.get("Env") or all(not e.startswith(("CHIRON", "AWS", "ANTHROPIC", "DJANGO", "POSTGRES")) for e in c.get("Env") or []),
    }
    check(f"the box as Docker holds it has every wall ({len(walls)})", st == 201 and all(walls.values()), [k for k, ok in walls.items() if not ok])
    if shutil.which("docker"):
        other = "ask-run-" + os.urandom(6).hex()
        made = subprocess.run(
            ["docker", "create", "--rm", "-i", "--init", "--name", other, "--label", "chiron-ask-run=1", "--network", "none", "--read-only",
             "--tmpfs", f"/tmp:rw,nosuid,nodev,size={R.TMP_MB}m,mode=1777", "--tmpfs", f"/work:rw,nosuid,nodev,size={R.WORK_MB}m,mode=1777",
             "--user", "65534:65534", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--ipc", "private",
             "--cgroupns", "private", "--pids-limit", str(R.PIDS),
             "--memory", R.MEMORY, "--memory-swap", R.MEMORY, "--cpus", R.CPUS, "--ulimit", "nofile=256:256",
             "--ulimit", f"fsize={R.FILE_BYTES}:{R.FILE_BYTES}", "--ulimit", "core=0:0", "--log-driver", "none",
             R.IMAGES["python"], "python", str(R.SECONDS)], capture_output=True, text=True)
        theirs = held(other) if made.returncode == 0 else {}

        def same(a, b) -> bool:
            if a in (None, [], {}, "") and b in (None, [], {}, ""):
                return True
            if isinstance(a, list) and isinstance(b, list):
                return sorted(map(json.dumps, a)) == sorted(map(json.dumps, b))
            return a == b

        differ = [f"{part}.{k}" for part in ("HostConfig", "Config")
                  for k in sorted(set(box.get(part) or {}) | set(theirs.get(part) or {}))
                  if not same((box.get(part) or {}).get(k), (theirs.get(part) or {}).get(k))]
        # the host name is the box's own id; the runner also says "no network" a second way
        check("and it is the very box the plain docker command with those walls makes (every setting Docker holds)",
              made.returncode == 0 and set(differ) <= {"Config.Hostname", "Config.NetworkDisabled"}, differ or made.stderr[-200:])
        R._docker("DELETE", f"/containers/{other}?force=1&v=1")
    R._docker("DELETE", f"/containers/{name}?force=1&v=1")
    keep = dict(R.IMAGES)
    R.IMAGES["python"] = "ask-sandbox-not-here:9"
    try:
        r = R.run_box("python", "print(1)", b"")
    finally:
        R.IMAGES.update(keep)
    check("an image that is not on the server is never fetched: the run fails and says which kind of trouble",
          r.get("problem") == "The box did not finish normally: the box's image is not on this server.", r.get("problem"))


def part1_turns() -> None:
    """People take turns at the box, one person cannot hold the line, and a box is not
    started while the server is short of memory."""
    print("\n# Part 1, turns")
    from chiron_mcp import runner as R

    done: list[tuple[str, str, float]] = []
    lock = threading.Lock()
    t0 = time.time()

    def one(who: str, thread: str, delay: float, nap: float = 3.0) -> None:
        time.sleep(delay)
        r = call({"language": "python", "code": f"import time\ntime.sleep({nap})\nprint('ok')", "who": who, "thread": thread})
        with lock:
            done.append((who, thread, r.get("ok"), r.get("refused"), r.get("waited")))

    seen: dict = {}

    def look() -> None:
        time.sleep(1.7)
        seen.update(a1=call({"where": True, "thread": "a1"}), b1=call({"where": True, "thread": "b1"}),
                    none=call({"where": True, "thread": "no such conversation"}))

    plan = [("ann", "a1", 0.0), ("ann", "a2", 0.4), ("ann", "a3", 0.8), ("ben", "b1", 1.2)]
    ts = [threading.Thread(target=one, args=x) for x in plan] + [threading.Thread(target=look)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    order = [th for _w, th, ok, _r, _wd in done if ok]
    check("people take turns: someone who has not run yet goes before another person's second and third run",
          order == ["a1", "b1", "a2", "a3"], (order, [d for d in done if not d[2]]))
    check("the runner says where a conversation's run is: going, or waiting with how many before it, or not there",
          seen.get("a1", {}).get("running") is True and seen.get("b1", {}).get("waiting") is True and seen["b1"].get("ahead") == 1
          and seen.get("none") == {"running": False, "waiting": False, "ahead": 0, "ok": True}, seen)
    check("a run is told how long it waited for its turn", all(isinstance(d[4], (int, float)) for d in done if d[2])
          and max(d[4] for d in done if d[2]) > 2, [d[4] for d in done])
    del done[:]
    ts = [threading.Thread(target=one, args=("cy", f"c{i}", i * 0.1, 1.0)) for i in range(R.PER_PERSON + 2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    refused = [d for d in done if d[3]]
    check(f"one person has at most {R.PER_PERSON} runs waiting or going: the next ones are refused at once, and told why",
          len(refused) == 2 and all("already has" in d[3] for d in refused) and sum(1 for d in done if d[2]) == R.PER_PERSON, done)

    # an asker that hangs up (its answer was stopped): its box is stopped, its place in the line given up
    def said(words: str, within: float) -> float | None:
        t0 = time.time()
        while time.time() - t0 < within:
            if words in Path(LOG.name).read_text():
                return time.time() - t0
            time.sleep(0.2)
        return None

    def ask(header: dict) -> socket.socket:
        s2 = socket.socket(socket.AF_UNIX)
        s2.connect(str(SOCK))
        s2.sendall(json.dumps(dict(header, input_bytes=0)).encode() + b"\n")
        return s2

    nap = "import time\ntime.sleep(5.5)\nprint('ok')"
    s1 = ask({"language": "python", "code": nap, "who": "dee", "thread": "d1"})
    time.sleep(1.5)
    s2 = ask({"language": "python", "code": "print('second')", "who": "eve", "thread": "e1"})
    time.sleep(0.6)
    waiting = call({"where": True, "thread": "e1"})
    s2.close()
    took2 = said("thread=e1 left the line", 4)
    check("an asker that hangs up while waiting leaves the line", waiting.get("waiting") is True and took2 is not None
          and call({"where": True, "thread": "e1"}).get("waiting") is False, (waiting, took2))
    s1.close()
    took1 = said("problem=The_run_was_stopped", 3.2)
    check("an asker that hangs up while its code runs: the box is stopped at once, not at the code's end",
          took1 is not None, took1)
    t0 = time.time()
    r = py("print('next')")
    check("and the next person's run starts right away", r.get("ok") and printed(r).strip() == "next" and (r.get("waited") or 0) < 2.5
          and time.time() - t0 < 6, (r.get("waited"), round(time.time() - t0, 1)))
    for _ in range(30):
        left = boxes_left()
        if not left:
            break
        time.sleep(1)
    check("no box is left by a run that was stopped", left == [], left)

    # memory: a box is not started while the server is short of it (the runner's own check, without a box)
    real_free, real_need = R.free_mb, R.FREE_MB
    try:
        R.FREE_MB = 1024
        seq = iter([200, 300, 2000])
        R.free_mb = lambda: next(seq)
        t0 = time.time()
        ok = R._room(30)
        waited = time.time() - t0
        check("short of memory: the run waits, and goes on when there is room", ok and 1.5 <= waited < 8, round(waited, 1))
        R.free_mb = lambda: 200
        t0 = time.time()
        ok = R._room(2.5)
        check("still short when the wait runs out: no box is started", ok is False and 2 <= time.time() - t0 < 6, round(time.time() - t0, 1))
        R.free_mb = lambda: None
        check("where the server's memory cannot be read (a Mac), runs go ahead", R._room(0) is True)
        R.FREE_MB, R.free_mb = 0, (lambda: 1)
        check("and the wait can be switched off", R._room(0) is True)
    finally:
        R.free_mb, R.FREE_MB = real_free, real_need
    meminfo = Path("/proc/meminfo")
    check("the server's free memory is read from the server itself where there is one to read",
          (R.free_mb() is None) != meminfo.exists() and (R.free_mb() is None or R.free_mb() > 0), R.free_mb())


def part1_page() -> None:
    """What the page is told while an answer's code waits for the box: the answer's own
    loop, with a stand-in for the model program and one for the runner."""
    print("\n# Part 1, the page while code waits its turn")
    tmp = Path(tempfile.mkdtemp(prefix="ctp-", dir="/tmp"))
    kept = {k: os.environ.get(k) for k in ("CHIRON_MCP_STATE_DIR", "CHIRON_MCP_CODE_SOCKET")}
    os.environ["CHIRON_MCP_STATE_DIR"] = str(tmp / "state")
    os.environ["CHIRON_MCP_CODE_SOCKET"] = str(tmp / "r.sock")
    from chiron_mcp import coderun
    from chiron_mcp import webapp as W

    says: list[dict] = []        # what the stand-in runner will say, one reply for each time it is asked
    asked: list[dict] = []

    class Stand(socketserver.StreamRequestHandler):
        def handle(self):
            asked.append(json.loads(self.rfile.readline() or b"{}"))
            reply = says.pop(0) if says else {"ok": True, "running": True, "waiting": False, "ahead": 0}
            self.wfile.write(json.dumps(reply).encode() + b"\n")

    class StandServer(socketserver.ThreadingUnixStreamServer):
        daemon_threads = True

    stand = StandServer(str(tmp / "r.sock"), Stand)
    threading.Thread(target=stand.serve_forever, daemon=True).start()
    model = tmp / "model.py"
    model.write_text(
        "import json, sys, time\n"
        "def say(o):\n    print(json.dumps(o), flush=True)\n"
        "use = lambda i, name: {'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'id': i, 'name': 'mcp__chiron__chiron_' + name, 'input': {}}]}}\n"
        "got = lambda i: {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': i, 'content': 'ok'}]}}\n"
        "say(use('q1', 'query')); time.sleep(0.3); say(got('q1'))\n"
        "say(use('c1', 'run_code')); time.sleep(float(sys.argv[1])); say(got('c1'))\n"
        "time.sleep(float(sys.argv[2]))\n")

    def answer(code_seconds: float, after: float) -> tuple[list, float]:
        events, t0 = [], time.time()
        for ev in W._claude_turn([sys.executable, str(model), str(code_seconds), str(after)], "tester", False, {}, tid="conv-1"):
            events.append((round(time.time() - t0, 1), *ev))
        return events, time.time() - t0

    look = W.CODE_LOOK_SECONDS
    try:
        check("the page's server can ask the runner where a conversation's run is",
              coderun.where("conv-1") == {"ok": True, "running": True, "waiting": False, "ahead": 0} and asked[-1].get("thread") == "conv-1"
              and asked[-1].get("where") is True, asked[-1:])
        waiting = {"ok": True, "running": False, "waiting": True, "ahead": 1}
        del asked[:]
        says[:] = [waiting, waiting]
        events, _took = answer(3.6 * look, 0.2)
        named = [(e[1], e[2]) for e in events if e[1] != "ping"]
        check("code that waits its turn: the page is told it waits, then that it runs",
              named == [("step", "query"), ("step", "run_code"), ("code_box", "waiting"), ("code_box", "running")], named)
        check("the runner is asked only while the code is at the box, every couple of seconds, for this conversation",
              2 <= len(asked) <= 4 and all(a.get("thread") == "conv-1" and a.get("where") is True for a in asked), asked)
        del asked[:]
        says[:] = []
        events, _took = answer(1.6 * look, 0.2)
        named = [(e[1], e[2]) for e in events if e[1] != "ping"]
        check("code that gets the box at once: the page is told nothing more than the step", named == [("step", "query"), ("step", "run_code")], named)
        says[:] = [waiting, waiting, waiting, waiting]
        events, _took = answer(2.5 * look, 0.2)
        named = [(e[1], e[2]) for e in events if e[1] != "ping"]
        check("code that never got the box (its wait ran out): the page stops saying it waits",
              named == [("step", "query"), ("step", "run_code"), ("code_box", "waiting"), ("code_box", "done")], named)
        del asked[:]
        events, took = answer(0.1, 1.5 * look)
        check("once the code's result is in, the runner is not asked again", asked == [] and took < W.PING_SECONDS, (asked, round(took, 1)))
        stand.shutdown()
        stand.server_close()
        (tmp / "r.sock").unlink(missing_ok=True)
        check("with no runner to ask, nothing is said and nothing breaks", coderun.where("conv-1") is None)
        events, _took = answer(1.6 * look, 0.1)
        named = [(e[1], e[2]) for e in events if e[1] != "ping"]
        check("and an answer goes on as before", named == [("step", "query"), ("step", "run_code")], named)
        page = (ROOT / "chiron_mcp" / "webui" / "index.html").read_text()
        check("the page has the words for it, and takes the event",
              "'Waiting for the code box'" in page and "addEventListener('code_box'" in page)
        # which run an answer shows: the page's own rule, run in node where there is one
        rule = re.search(r"function shownRun\(runs\) \{\n.*?\n\}\n", page, re.S)
        check("[shown] the page shows one run of an answer, chosen by a rule of its own",
              bool(rule) and "shownRun(code.runs).forEach" in page and "code.runs.slice(-1)" not in page)
        node = shutil.which("node")
        if rule and node:
            ran = lambda i, ok: {"id": i, "ok": ok, "run": f"r{i}", "seconds": 0.5 + i}    # noqa: E731
            away = lambda i: {"id": i, "ok": False, "problem": "This answer has used all its code runs (6)."}    # noqa: E731
            cases = {
                "a later run failed and a call was turned away": ([ran(1, True), ran(2, True), ran(3, False), away(4)], [2]),
                "the last worked": ([ran(1, True), ran(2, False), ran(3, True)], [3]),
                "turned away, then worked": ([away(1), ran(2, True)], [2]),
                "none worked": ([ran(1, False), ran(2, False), away(3)], [2]),
                "only turned away": ([away(1), away(2)], [2]),
                "ran with no folder (no run number)": ([{"id": 1, "ok": True, "seconds": 0.4}, away(2)], [1]),
                "nothing": ([], []),
                "not a list": (None, []),
            }
            script = (rule.group(0) + "const cases = " + json.dumps({k: v[0] for k, v in cases.items()}) + ";\n"
                      "console.log(JSON.stringify(Object.fromEntries(Object.entries(cases).map(([k, v]) => [k, shownRun(v).map(r => r.id)]))));")
            said = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=60)
            try:
                got = json.loads(said.stdout)
            except ValueError:
                got = {"error": (said.stderr or said.stdout)[-300:]}
            want = {k: v[1] for k, v in cases.items()}
            check("[shown] it is the last run that worked; when none did, the last that ran; a call turned away before any code "
                  "ran shows only when there is nothing else", got == want, {k: got.get(k) for k in want if got.get(k) != want[k]} or got.get("error"))
        else:
            print("NOTE  node is not here: the page's rule for the run it shows was read, not run")
    finally:
        for k, v in kept.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmp, ignore_errors=True)


def part1_room() -> None:
    """What the web server hands an answer about code: the room its person has left, the
    machine's one lock for building tables, and the operator's settings."""
    print("\n# Part 1, what an answer is handed")
    tmp = Path(tempfile.mkdtemp(prefix="ctr-", dir="/tmp"))
    names = ("CHIRON_MCP_STATE_DIR", "CHIRON_MCP_CODE_KEEP_MB", "CHIRON_MCP_CODE_ROWS", "CHIRON_MCP_CODE_BUILD_MB",
             "CHIRON_MCP_CODE_USERS", "CHIRON_MCP_TRACE_DIR")
    kept = {k: os.environ.get(k) for k in names}
    os.environ["CHIRON_MCP_STATE_DIR"] = str(tmp / "state")
    for k in names[1:]:
        os.environ.pop(k, None)
    from chiron_mcp import coderun as C
    from chiron_mcp import trace as tracing
    from chiron_mcp import webapp as W

    def handed(**kw) -> dict:
        path = W._mcp_config("ann", False, **kw)
        try:
            return json.loads(path.read_text())["mcpServers"]["chiron"]["env"]
        finally:
            path.unlink()

    was = W.THREADS
    try:
        env = handed(code_dir=str(tmp / "a"), code_thread="t1", code_room=12345)
        check("[room] an answer that may run code is handed the room its person has left and the machine's one lock for building tables",
              env.get("CHIRON_MCP_CODE") == "1" and env.get("CHIRON_MCP_CODE_ROOM") == "12345"
              and env.get("CHIRON_MCP_CODE_LOCK") == str(W._state_dir() / "code-build.lock")
              and not {"CHIRON_MCP_CODE_ROWS", "CHIRON_MCP_CODE_KEEP_MB", "CHIRON_MCP_CODE_BUILD_MB"} & set(env),
              {k: v for k, v in env.items() if k.startswith("CHIRON_MCP_CODE")})
        env = handed(code_dir=str(tmp / "a"), code_thread="t1", code_room=-5)
        check("[room] a person already past their ceiling has no room (never less than none)", env.get("CHIRON_MCP_CODE_ROOM") == "0", env.get("CHIRON_MCP_CODE_ROOM"))
        env = handed()
        code = {k: v for k, v in env.items() if k.startswith("CHIRON_MCP_CODE")}
        check("[room] an answer that may not run code is handed the tool switched off, and nothing else of it", code == {"CHIRON_MCP_CODE": "0"}, code)
        os.environ.update(CHIRON_MCP_CODE_KEEP_MB="64", CHIRON_MCP_CODE_ROWS="50000", CHIRON_MCP_CODE_BUILD_MB="300")
        env = handed(code_dir=str(tmp / "a"), code_thread="t1", code_room=1)
        check("[room] the operator's settings for the tool reach the tool server",
              (env.get("CHIRON_MCP_CODE_KEEP_MB"), env.get("CHIRON_MCP_CODE_ROWS"), env.get("CHIRON_MCP_CODE_BUILD_MB")) == ("64", "50000", "300"),
              {k: v for k, v in env.items() if k.startswith("CHIRON_MCP_CODE")})
        for k in names[1:]:
            os.environ.pop(k, None)

        T = W._Threads()
        T._data = {"a1": {"user": "ann"}, "g1": {"user": "ann", "kind": "group"}, "b1": {"user": "bo"}, "a2": {"user": "ann"}}
        check("[room] what counts against a person is their own conversations: no group chat, nobody else's",
              sorted(T.own("ann")) == ["a1", "a2"] and T.own("bo") == ["b1"] and T.own("nobody") == [], (T.own("ann"), T.own("bo")))
        W.THREADS = T
        root = W._trace_root()
        for tid, n in (("a1", 1000), ("a2", 500), ("g1", 7000), ("b1", 9000)):
            folder = root / tracing._safe(tid) / "code-0123456789abcdef0123456789abcdef"
            folder.mkdir(parents=True)
            (folder / "r1-file.png").write_bytes(b"x" * n)
        (root / tracing._safe("a1") / "answer.json").write_bytes(b"y" * 4000)        # a trace: not a file from code
        check("[room] the room is one person's ceiling less what their own conversations hold from code",
              W._code_room("ann") == C.person_bytes() - 1500 and W._code_room("bo") == C.person_bytes() - 9000
              and W._code_room("nobody") == C.person_bytes(), (C.person_bytes() - W._code_room("ann"), C.person_bytes() - W._code_room("bo")))
        src = (ROOT / "chiron_mcp" / "webapp.py").read_text()
        check("[room] every answer that may run code is started with that room", "code_room=_code_room(username) if code_key else None" in src)
        tracing.delete_thread(root, "a1")
        check("[room] deleting a conversation gives its room back",
              not (root / tracing._safe("a1")).exists() and W._code_room("ann") == C.person_bytes() - 500, C.person_bytes() - W._code_room("ann"))
    finally:
        W.THREADS = was
        for k, v in kept.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmp, ignore_errors=True)


def part1_names() -> None:
    """One spelling for every name and coded value in the tables code is handed
    (coderun._one_spelling), with stand-ins for the variables and their groups."""
    print("\n# Part 1, one spelling for a name")
    from chiron_mcp import coderun as C

    class V:
        def __init__(self, kind, groups=(), fails=False, identifies=False):
            self.kind, self.groups, self.fails, self.identifies = kind, list(groups), fails, identifies

    asked: list = []

    class Q:  # stands in for query: a variable's values over the whole dataset, spellings merged
        @staticmethod
        def _identifying(var):
            return var.identifies

        @staticmethod
        def _groups(ident, var):
            asked.append(var)
            if var.fails:
                raise RuntimeError("the lookup failed")
            return var.groups, {}

    EH = "Essential hypertension"
    name = V("text", [{"label": EH, "values": [EH, "essential hypertension", "Essential hypertensio"], "approx": 2139},
                      {"label": "Asthma", "values": ["Asthma", "ASTHMA", "Asthm"], "approx": 841},
                      {"label": "Prediabetes", "values": ["Prediabetes"], "approx": 300}])
    sex = V("category", [{"label": "F", "values": ["F", "f"], "approx": 5000}, {"label": "M", "values": ["M"], "approx": 4990}])
    when, number = V("date"), V("number")

    def table() -> dict:
        return {"columns": ["patient", "condition", "gender", "start", "value"], "vars": [None, name, sex, when, number],
                "rows": [[11, EH, "F", "2001-01-01", 1.5], [12, "essential hypertension", "f", "2002-02-02", 2],
                         [13, "Essential hypertensio", "M", None, None], [14, "ASTHMA", "f", "2003", 3],
                         [15, "Prediabetes", None, "2004", 4], [16, None, "F", "2005", 5],
                         [17, "Essential hypertensio", "F", "2006", 6]]}

    def col(t: dict, i: int) -> list:
        return [r[i] for r in t["rows"]]

    got = table()
    merged, unread = C._one_spelling(None, Q, got)
    check("[names] every spelling of a name becomes its most common one",
          col(got, 1) == [EH, EH, EH, "Asthma", "Prediabetes", None, EH], col(got, 1))
    check("[names] a coded value too", col(got, 2) == ["F", "F", "M", "F", None, "F", "F"], col(got, 2))
    check("[names] nothing else in a row is touched: the patient, dates, numbers, empty cells",
          col(got, 0) == col(table(), 0) and col(got, 3) == col(table(), 3) and col(got, 4) == col(table(), 4))
    check("[names] what was merged is listed column by column: the rows changed, and each name with the spellings it took in, "
          "the name with the most rows first",
          merged == [{"column": "condition", "rows": 4, "names": {EH: ["Essential hypertensio", "essential hypertension"],
                                                                 "Asthma": ["ASTHMA"]}},
                     {"column": "gender", "rows": 2, "names": {"F": ["f"]}}]
          and list(merged[0]["names"]) == [EH, "Asthma"] and unread == [], (merged, unread))
    check("[names] only columns of names and coded values are looked up, never a date or a number", asked == [name, sex], len(asked))

    only_cut = {"columns": ["patient", "condition"], "vars": [None, name], "rows": [[1, "Essential hypertensio"], [2, "Asthm"]]}
    merged, _ = C._one_spelling(None, Q, only_cut)
    check("[names] the spelling is the dataset's most common one, also when this table holds only another",
          col(only_cut, 1) == [EH, "Asthma"] and merged[0]["rows"] == 2, col(only_cut, 1))
    clean = {"columns": ["patient", "condition"], "vars": [None, name], "rows": [[1, EH], [2, "Prediabetes"], [3, "Something else"]]}
    check("[names] a table with nothing to merge says nothing and is left as it is",
          C._one_spelling(None, Q, clean) == ([], []) and col(clean, 1) == [EH, "Prediabetes", "Something else"])
    an_id = V("text", [{"label": "45210", "values": ["45210", "4521"], "approx": 9}], identifies=True)
    ids = {"columns": ["patient", "zip"], "vars": [None, an_id], "rows": [[1, "4521"], [2, "45210"]]}
    before = len(asked)
    check("[names] a field that identifies people (an id, a postcode) is never looked up and never changed",
          C._one_spelling(None, Q, ids) == ([], []) and col(ids, 1) == ["4521", "45210"] and len(asked) == before)
    bare = {"columns": ["patient", "condition"], "rows": [[1, "ASTHMA"]]}
    check("[names] a table that names no variables is left alone", C._one_spelling(None, Q, bare) == ([], []) and bare["rows"] == [[1, "ASTHMA"]])
    mixed = {"columns": ["patient", "code"], "vars": [None, V("text", [{"label": "7", "values": ["7", "07"], "approx": 9}])],
             "rows": [[1, 7], [2, "07"], [3, 7.0]]}
    C._one_spelling(None, Q, mixed)
    check("[names] a cell that is not text is never changed", col(mixed, 1) == [7, "7", 7.0], col(mixed, 1))

    broken = {"columns": ["patient", "condition", "gender"], "vars": [None, V("text", name.groups, fails=True), sex],
              "rows": [[1, "ASTHMA", "f"], [2, EH, "F"]]}
    merged, unread = C._one_spelling(None, Q, broken)
    check("[names] a lookup that fails does not fail the run: that column stays as recorded and is named, the others are merged",
          unread == ["condition"] and col(broken, 1) == ["ASTHMA", EH] and col(broken, 2) == ["F", "F"]
          and [m["column"] for m in merged] == ["gender"], (merged, unread))

    many = V("text", [{"label": f"Name {i:02d}", "values": [f"Name {i:02d}", f"NAME {i:02d}"], "approx": 10} for i in range(C.NAMES_LISTED + 7)])
    lots = {"columns": ["patient", "condition"], "vars": [None, many],
            "rows": [[i, f"NAME {i:02d}"] for i in range(C.NAMES_LISTED + 7)] + [[99, "NAME 03"]]}
    merged, _ = C._one_spelling(None, Q, lots)
    check(f"[names] at most {C.NAMES_LISTED} merged names of a column are listed; the rest are counted",
          len(merged[0]["names"]) == C.NAMES_LISTED and merged[0]["more_names"] == 7 and merged[0]["rows"] == C.NAMES_LISTED + 8
          and list(merged[0]["names"])[0] == "Name 03", (len(merged[0]["names"]), merged[0].get("more_names")))

    kept, asked[:] = C.NAMES_MAX, []
    C.NAMES_MAX = 3
    try:
        free = {"columns": ["patient", "note"], "vars": [None, name], "rows": [[i, f"free text {i}"] for i in range(5)] + [[9, "ASTHMA"]]}
        out = C._one_spelling(None, Q, free)
    finally:
        C.NAMES_MAX = kept
    check("[names] a column of free text or ids (more distinct values than a column of names has) is not looked up at all",
          out == ([], []) and asked == [] and free["rows"][-1] == [9, "ASTHMA"], (out, len(asked)))

    # rows with no value
    check("[empty] what a table is said to hold counts the rows with no value, column by column, and lists no column that is full",
          C._empty(["patient", "gender", "age", "race"], [[1, "F", 40, "white"], [2, None, 41, ""], [3, "", 42, "black"], [4, "M", 0, None]])
          == {"gender": 2, "race": 2} and C._empty(["patient", "gender"], [[1, "F"]]) == {} and C._empty(["patient"], []) == {})
    check("[empty] zero and false are values, and a patient's own number is never counted",
          C._empty(["patient", "died", "n"], [[None, 0, 0.0], ["", False, 0]]) == {})

    # the table spec, the reply and what the model is told
    src = (ROOT / "chiron_mcp" / "coderun.py").read_text()
    run_src = src[src.index("\ndef run("):src.index("\ndef _count_empty(")]
    take_src = src[src.index("    def take(self, columns"):src.index("    def _add(self, text")]
    check("[names] a run merges the spellings of every table before the table is written, unless the table asks for it as recorded",
          "table = _Table(ident, query, number, as_recorded, DATA_BYTES - total)" in run_src and '"as_recorded"' in run_src
          and run_src.count("table.take") == 2 and "self.names = None if as_recorded else _Names(ident, query)" in src
          and take_src.index("self.names.apply(columns, vars_, rows)") < take_src.index("_csv(columns, rows, self.number"))
    check("[names] the reply says so in words the model can act on, and tables.json lists the names",
          "Match a name exactly as the table has it" in run_src and 'item["spellings_merged"] = merged' in run_src
          and "could not be merged" in run_src)
    # (read as text: part 1 also runs inside the runner's own container, which has no settings of the site's to load the tools with)
    import ast

    tools = ast.parse((ROOT / "chiron_mcp" / "server.py").read_text())
    said = next((ast.get_docstring(n) or "" for n in ast.walk(tools) if isinstance(n, ast.FunctionDef) and n.name == "chiron_run_code"), "")
    prompt = " ".join((ROOT / "chiron_mcp" / "webapp.py").read_text().split())
    check("[names] the tool's own description and the prompt tell the model the names come in one spelling",
          "as_recorded" in said and "one spelling" in C.HELP and "recorded in several spellings comes in one" in prompt)


def part1_tables() -> None:
    """A table on its way to the box, a part at a time (coderun._Table, _Names), with stand-ins
    for the variables and their groups."""
    print("\n# Part 1, a table a part at a time")
    from chiron_mcp import coderun as C

    class V:
        def __init__(self, kind, groups=()):
            self.kind, self.groups = kind, list(groups)

    asked: list = []

    class Q:
        @staticmethod
        def _identifying(var):
            return False

        @staticmethod
        def _groups(ident, var):
            asked.append(var)
            return var.groups, {}

    name = V("text", [{"label": "Asthma", "values": ["Asthma", "ASTHMA", "Asthm"], "approx": 9},
                      {"label": "Gout", "values": ["Gout", "gout"], "approx": 5}])
    when = V("date")
    columns, behind = ["patient", "condition", "start"], [None, name, when]
    number = {f"p{i}": i for i in range(1, 8)}
    rows = [["p1", "Asthma", "2001"], ["p1", "gout", None], ["p2", "ASTHMA", "2002"], ["p2", "Gout", ""],
            ["p3", None, "2003"], ["p4", "Asthm", "2004"], ["p4", 'A "quoted", name', "2005"], ["p5", "gout", "2006"],
            ["p6", "ASTHMA", None], ["p7", "Asthma", "2007"]]

    def fresh() -> list:
        return [list(r) for r in rows]

    whole = fresh()
    merged_whole, _ = C._one_spelling(None, Q, {"columns": columns, "vars": behind, "rows": whole})
    one_piece = C._csv(columns, whole, number).encode()
    for sizes in ((10,), (3, 3, 4), (1,) * 10, (9, 1), (4, 0, 6)):
        asked.clear()
        t, at, src = C._Table(None, Q, number, False, 10 ** 6), 0, fresh()
        for n in sizes:
            t.take(columns, behind, src[at:at + n])
            at += n
        data = t.data(columns)
        ok = (data == one_piece and t.rows == 10 and t.patients == 7 and t.names.report()[0] == merged_whole
              and t.empty == [0, 1, 3] and len(asked) == 1)
        if not ok:
            break
    check("[table] a table handed over in parts is byte for byte the table handed over whole: one header, every name in one spelling, "
          "the patients' numbers", ok, (sizes, t.rows, t.patients, t.empty, len(asked), data[:80]))
    check("[table] and counts the same: its rows, its patients, the rows with no value in each column, what was merged; a column's "
          "spellings are looked up once however many parts", ok and merged_whole == [{"column": "condition", "rows": 5,
          "names": {"Asthma": ["ASTHMA", "Asthm"], "Gout": ["gout"]}}], merged_whole)
    check("[table] the text has the patient's number of this run, never the id it came with",
          b"p1" not in one_piece and one_piece.splitlines()[1].startswith(b"1,") and one_piece.splitlines()[0] == b"patient,condition,start")
    t = C._Table(None, Q, number, False, 10 ** 6)
    check("[table] a table with no rows is its header alone", t.data(columns) == b"patient,condition,start\n" and t.rows == 0 and t.patients == 0
          and t.empty == [0, 0, 0])
    t = C._Table(None, Q, number, True, 10 ** 6)
    t.take(columns, behind, fresh())
    kept = t.data(columns)
    check("[table] asked for as recorded, nothing is merged and nothing looked up", t.names is None and b"ASTHMA" in kept and b"Asthm," in kept)
    t, said = C._Table(None, Q, number, False, 150), ""
    try:
        for i in range(0, 10, 2):
            t.take(columns, behind, fresh()[i:i + 2])
    except C.AccessError as exc:
        said = str(exc)
    check("[table] a table that outgrows the room the run has left is stopped part way, with the words that say how to load less",
          "80 MB" in said and "fewer fields" in said and 0 < t.rows < 10, (said[:60], t.rows))
    # what a column is, is decided once
    free = V("text", [{"label": "x", "values": ["x", "X"], "approx": 2}])
    many = [[f"p{i % 7 + 1}", f"note {i}"] for i in range(C.NAMES_MAX + 5)]
    asked.clear()
    names = C._Names(None, Q)
    names.apply(["patient", "note"], [None, free], many)
    names.apply(["patient", "note"], [None, free], [["p1", "X"], ["p2", "x"]])
    check("[table] a column that is free text in the first part is left alone in every part (never half merged), and never looked up",
          names.report() == ([], []) and not asked)
    late = [["p1", None], ["p2", None]]
    names = C._Names(None, Q)
    names.apply(["patient", "note"], [None, free], late)
    second = [["p3", "X"], ["p4", "x"]]
    names.apply(["patient", "note"], [None, free], second)
    check("[table] a column empty in the first part is decided at the first part that has values",
          [r[1] for r in second] == ["x", "x"] and names.report()[0] == [{"column": "note", "rows": 1, "names": {"x": ["X"]}}], names.report())
    src = (ROOT / "chiron_mcp" / "query.py").read_text()
    code = (ROOT / "chiron_mcp" / "coderun.py").read_text()
    check("[table] records are read with a cursor on the database's side and handed on a part at a time, planned for all their rows",
          '"stream_results": True' in src and "stream.partitions(STREAM_ROWS)" in src and "cursor_tuple_fraction = 1.0" in src
          and "sink=table.take" in code)
    check("[table] a table over the row limit ends before the patient its limit falls in",
          "stmt.where(patient < past[0])" in src and ".offset(limit).limit(1)" in src)


def part1_stop() -> None:
    """A stopped answer takes its helpers with it: the model program, the tool server it
    started and the run that tool server was waiting on. Real boxes, a stand-in model."""
    print("\n# Part 1, a stopped answer")
    import signal

    tmp = Path(tempfile.mkdtemp(prefix="cts-", dir="/tmp"))
    kept = {k: os.environ.get(k) for k in ("CHIRON_MCP_STATE_DIR", "CHIRON_MCP_CODE_SOCKET")}
    os.environ.setdefault("CHIRON_MCP_STATE_DIR", str(tmp / "state"))
    os.environ["CHIRON_MCP_CODE_SOCKET"] = str(SOCK)
    from chiron_mcp import webapp as W

    # the tool server's part: one run sent as Ask sends it, that takes longer than this test waits
    tool = tmp / "tool.py"
    tool.write_text(
        "import json, os, sys\n"
        f"sys.path.insert(0, {str(ROOT)!r})\n"
        "from chiron_mcp import coderun as C\n"
        "tag = sys.argv[1]\n"
        f"open({str(tmp)!r} + '/' + tag + '.pid', 'w').write(str(os.getpid()))\n"
        "try:\n"
        "    r = C._send({'language': 'python', 'code': 'import time\\ntime.sleep(30)', 'who': tag, 'thread': tag}, b'')\n"
        "    said = json.dumps({k: r.get(k) for k in ('ok', 'problem', 'refused')})\n"
        "except Exception as exc:\n"
        "    said = 'raised: ' + str(exc)\n"
        f"open({str(tmp)!r} + '/' + tag + '.out', 'w').write(said)\n")
    # the model program's part: it says it runs code, starts the tool server, and waits for it
    model = tmp / "model.py"
    model.write_text(
        "import json, subprocess, sys, time\n"
        "print(json.dumps({'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'id': 'c1', "
        "'name': 'mcp__chiron__chiron_run_code', 'input': {}}]}}), flush=True)\n"
        f"subprocess.Popen([sys.executable, {str(tool)!r}, sys.argv[1]])\n"
        "time.sleep(60)\n")

    def alive(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        try:        # ended, and only its line in the process table is left
            return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
        except (OSError, IndexError):
            return True

    def pid_of(tag: str) -> int | None:
        for _ in range(100):
            try:
                return int((tmp / f"{tag}.pid").read_text())
            except (OSError, ValueError):
                time.sleep(0.1)
        return None

    def at_box(tag: str) -> bool:
        for _ in range(100):
            r = call({"where": True, "thread": tag})
            if r.get("running"):
                return True
            time.sleep(0.1)
        return False

    def gone_within(pid: int, seconds: float) -> float | None:
        t0 = time.time()
        while time.time() - t0 < seconds:
            if not alive(pid):
                return round(time.time() - t0, 1)
            time.sleep(0.1)
        return None

    def next_run() -> tuple[bool, float]:
        t0 = time.time()
        r = py("print('next')")
        return bool(r.get("ok")) and "next" in printed(r), round(time.time() - t0, 1)

    try:
        # 1) the page stops the answer (a newer question in the conversation, the Stop button)
        events: list = []
        turn = threading.Thread(target=lambda: events.extend(
            W._claude_turn([sys.executable, str(model), "stopped"], "tester", False, {}, tid="conv-stop")), daemon=True)
        turn.start()
        tool_pid = pid_of("stopped")
        running = at_box("stopped")
        t0 = time.time()
        stopped = W.THREADS.stop("conv-stop")
        went = gone_within(tool_pid, 5) if tool_pid else None
        check("an answer that is stopped: its tool server goes with the model program, at once",
              running and stopped and went is not None and went <= 2, (running, stopped, went))
        ok, took = next_run()
        check("and the box it had is given up: the next person's run goes in right away (not after the stopped run's time is up)",
              ok and time.time() - t0 < 5, (ok, took, round(time.time() - t0, 1)))
        turn.join(timeout=15)
        check("the answer's own loop ends too", not turn.is_alive())
        check("nothing is said to have come back from the stopped run", not (tmp / "stopped.out").exists())

        # 2) the model program ends by itself while its tool server waits (nothing stops the group)
        solo = subprocess.Popen([sys.executable, str(model), "orphan"], stdout=subprocess.DEVNULL, start_new_session=True)
        tool_pid = pid_of("orphan")
        running = at_box("orphan")
        t0 = time.time()
        solo.send_signal(signal.SIGKILL)
        solo.wait()
        went = gone_within(tool_pid, 8) if tool_pid else None
        try:
            said = (tmp / "orphan.out").read_text()
        except OSError:
            said = ""
        check("a tool server whose model program has ended notices, hangs up on the box and ends",
              running and went is not None and went <= 4 and "has ended" in said, (running, went, said))
        ok, took = next_run()
        check("and the next person's run goes in right away", ok and time.time() - t0 < 8, (ok, took, round(time.time() - t0, 1)))
        for _ in range(60):
            left = boxes_left()
            if not left:
                break
            time.sleep(0.5)
        check("no box is left from either", not left, left)
        log = Path(LOG.name).read_text(errors="replace")
        check("the runner's log says each of the two runs was stopped because its answer had ended",
              all(re.search(rf"who={w} .*problem=The_run_was_stopped", log) for w in ("stopped", "orphan")),
              [line[-110:] for line in log.splitlines() if "who=stopped" in line or "who=orphan" in line])
    finally:
        for k, v in kept.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmp, ignore_errors=True)


# --- part 2: the tool, on the dev stack -------------------------------------------------------
def code_env() -> Path:
    """The tool switched on, pointed at this test's runner, its files in a throwaway folder."""
    os.environ.update(CHIRON_MCP_CODE="1", CHIRON_MCP_CODE_SOCKET=str(SOCK), CHIRON_MCP_CODE_THREAD="test")
    files = Path(tempfile.mkdtemp(prefix="code-tool-files-"))
    os.environ["CHIRON_MCP_CODE_DIR"] = str(files / "a1")
    os.environ.setdefault("CHIRON_MCP_USERNAME", "demouser")
    from chiron_mcp.bootstrap import ensure_django

    ensure_django()
    return files


def own_question() -> None:
    """Every run parts 2 and 3 make stands for a question of its own, so the count of runs one
    answer may make starts again before each (run numbers go on: no file of one run lands on
    another's). The count itself is checked in part 1, and once here through the tool."""
    from chiron_mcp import coderun

    with coderun._RUNS_LOCK:
        for count in coderun._RUNS.values():
            count[0] = 0


def part2() -> None:
    print("\n# Part 2: the tool's data (dev stack, demouser on synthea-10k)")
    files = code_env()
    import psycopg2

    from chiron_mcp import server as S

    ds = os.environ.get("CHIRON_MCP_TEST_DATASET", "synthea-10k")
    schema = ds.replace("-", "_")
    conn = psycopg2.connect(os.environ["CHIRON_MCP_WAREHOUSE_URL"].split("?")[0])
    conn.set_session(readonly=True, autocommit=True)
    cur = conn.cursor()
    cur.execute(f"set search_path to {schema}")

    def run(code, tables=None, where=None, start_from=None, language="python", same_answer=False):
        if not same_answer:
            own_question()
        return S.chiron_run_code(ds, language, code, tables, where, "all", start_from)

    # figures equal raw SQL
    cur.execute(f"""
        with htn as (select distinct c._subject_id sid from condition c
                     join "lkp_{ds}__condition__description" d on d._collection_id = c._id
                     where lower(d."{ds}__condition__description") like 'essential hypertens%'),
             g as (select s._subject_id sid, upper(trim(l."{ds}__subject__gender")) g from subject s
                   join "lkp_{ds}__subject__gender" l on l._collection_id = s._id)
        select g.g, count(*), count(h.sid) from g left join htn h on h.sid = g.sid group by 1 order by 1""")
    sql = {g: (n, h) for g, n, h in cur.fetchall()}
    r = run("""
import pandas as pd
p = pd.read_csv('in/patients.csv'); c = pd.read_csv('in/condition.csv')
h = set(c.loc[c['condition'].str.lower().str.startswith('essential hypertens'), 'patient'])
p['g'] = p['gender'].astype(str).str.strip().str.upper()
for g, d in p.groupby('g'):
    print(g, len(d), int(d['patient'].isin(h).sum()))
print('ids', p['patient'].min(), p['patient'].max(), p['patient'].nunique(), len(p))
""", [{"of": "patients", "fields": ["gender"]}, {"of": "condition"}])
    got = {ln.split()[0]: (int(ln.split()[1]), int(ln.split()[2])) for ln in (r.get("printed") or "").splitlines()
           if ln and ln.split()[0] in ("F", "M")}
    check("hypertension by gender from code equals SQL", got.get("F") == sql.get("F") and got.get("M") == sql.get("M"),
          (got, {k: sql[k] for k in ("F", "M") if k in sql}))
    m = re.search(r"ids (\d+) (\d+) (\d+) (\d+)", r.get("printed") or "")
    check("each patient is a number of the run's own, 1 to N", m and m.group(1) == "1" and m.group(2) == m.group(3) == m.group(4)
          and int(m.group(4)) == r.get("patients"), m.groups() if m else r.get("printed"))

    # one spelling for a name: code that matches a name as it is written finds every patient
    # recorded under any spelling of it, as a count by chiron_query does
    from chiron_mcp import query as Q

    cur.execute(f"""
        select count(distinct c._subject_id) filter (where lower(d."{ds}__condition__description") like 'essential hypertens%%'),
               count(distinct c._subject_id) filter (where d."{ds}__condition__description" = 'Essential hypertension')
        from condition c join "lkp_{ds}__condition__description" d on d._collection_id = c._id""")
    every, exact = cur.fetchone()
    names_code = """
import json
import pandas as pd
c = pd.read_csv('in/condition.csv')
print('n', c.loc[c['condition'] == 'Essential hypertension', 'patient'].nunique())
print('spellings', sorted(set(c.loc[c['condition'].str.lower().str.startswith('essential hypertens'), 'condition'])))
t = json.load(open('in/tables.json'))['tables'][0]
print('listed', json.dumps((t.get('spellings_merged') or [{}])[0].get('names', {}).get('Essential hypertension')), t.get('as_recorded'))
"""

    def seen(r: dict) -> tuple:
        out = r.get("printed") or ""
        n = re.search(r"^n (\d+)", out, re.M)
        sp = re.search(r"^spellings (.*)$", out, re.M)
        listed = re.search(r"^listed (.*)$", out, re.M)
        return (int(n.group(1)) if n else None, sp.group(1) if sp else None, listed.group(1) if listed else None)

    r = run(names_code, [{"of": "condition"}])
    n, spellings, listed = seen(r)
    asked_q = Q.run(ds, [{"condition": "essential hypertension"}], "all", None, None, None)["count"]
    check("a name matched as it is written finds every patient recorded under any spelling of it: the figure of SQL over "
          "every spelling, and of chiron_query", every > exact and n == every == asked_q, (n, every, exact, asked_q))
    check("the table holds that name in one spelling", spellings == "['Essential hypertension']", spellings)
    told = [x for x in r.get("notes") or [] if "Match a name exactly as the table has it" in x]
    in_reply = ((r.get("data") or [{}])[0].get("spellings_merged") or [{}])[0]
    check("tables.json and the reply list the spellings each name took in, and the reply tells the model",
          listed and "essential hypertension" in listed and "Essential hypertensio" in listed and listed.endswith("None")
          and in_reply.get("column") == "condition" and "Essential hypertension" in (in_reply.get("names") or {})
          and len(told) == 1, (listed, told[:1]))
    r = run(names_code, [{"of": "condition", "as_recorded": True}])
    n, spellings, listed = seen(r)
    check("as_recorded keeps the spellings as recorded: the same match then finds only the exact one, and nothing is listed",
          n == exact and spellings and spellings.count(",") >= 1 and listed == "null True"
          and not [x for x in r.get("notes") or [] if "most common" in x], (n, exact, spellings, listed))
    cur.execute(f"""select count(distinct l."{ds}__subject__gender"), count(distinct upper(trim(l."{ds}__subject__gender")))
                    from "lkp_{ds}__subject__gender" l""")
    raw_genders, genders = cur.fetchone()
    r = run("import pandas as pd\np = pd.read_csv('in/patients.csv')\nprint(sorted(p['gender'].dropna().astype(str).unique()))",
            [{"of": "patients", "fields": ["gender"]}])
    vals = re.findall(r"'([^']*)'", r.get("printed") or "")
    check("a coded value of the patients' own fields comes in one spelling too (gender)",
          raw_genders > genders and len(vals) == genders and len({v.strip().upper() for v in vals}) == genders, (vals, raw_genders, genders))
    cur.execute(f"""select count(*) from subject s left join "lkp_{ds}__subject__gender" l on l._collection_id = s._id
                    where l."{ds}__subject__gender" is null or trim(l."{ds}__subject__gender") = ''""")
    no_gender = cur.fetchone()[0]
    r = run("import json\nimport pandas as pd\nprint(int(pd.read_csv('in/patients.csv')['gender'].isna().sum()), "
            "json.load(open('in/tables.json'))['tables'][0].get('empty'))", [{"of": "patients", "fields": ["gender", "age"]}])
    check("the patients with no recorded value are counted for the code and the model (gender; equals SQL)",
          no_gender > 0 and (r.get("printed") or "").strip() == f"{no_gender} {{'gender': {no_gender}}}"
          and ((r.get("data") or [{}])[0].get("empty") or {}).get("gender") == no_gender, (r.get("printed"), no_gender))
    r = run("print(1)", [{"of": "condition", "spellings": "raw"}])
    check("a table spec the tool does not know is refused with the help text", "does not take 'spellings'" in (r.get("error") or ""), r.get("error"))

    # a big table: whole, a part at a time
    cur.execute("select count(*), count(distinct _subject_id) from encounter")
    visits, with_visits = cur.fetchone()
    cur.execute("""with n as (select s._subject_id, count(e._id) n from subject s left join encounter e
                              on e._subject_id = s._subject_id group by 1)
                   select percentile_cont(0.5) within group (order by n), percentile_cont(0.9) within group (order by n) from n""")
    median, p90 = (float(x) for x in cur.fetchone())
    r = run("import pandas as pd\np = pd.read_csv('in/patients.csv'); v = pd.read_csv('in/visit.csv')\n"
            "n = v.groupby('patient').size().reindex(p['patient'].unique(), fill_value=0)\n"
            "print(len(v), v['patient'].nunique(), float(n.median()), float(n.quantile(0.9)))",
            [{"of": "patients", "fields": ["gender"]}, {"of": "visit"}])
    check(f"a table of {visits:,} rows comes whole, and the visits per patient worked out in code (median, 90th percentile) equal SQL",
          visits > 300_000 and (r.get("printed") or "").split() == [str(visits), str(with_visits), str(median), str(p90)]
          and not (r.get("data") or [{}, {}])[1].get("cut"), ((r.get("printed") or r.get("error") or r.get("problem") or "")[:200], visits, median, p90))
    told = (r.get("data") or [{}, {}])
    check("what the run is told about each table says how many patients have rows in it (fewer than the patients who match, for visits)",
          r.get("patients") == told[0].get("patients") > told[1].get("patients") == with_visits and told[1].get("rows") == visits,
          (r.get("patients"), [t.get("patients") for t in told]))
    limit = 50_000
    cur.execute(f"""with n as (select s._id, count(*) n from subject s join encounter e on e._subject_id = s._subject_id group by 1),
                         c as (select n, sum(n) over (order by _id) upto from n)
                    select count(*), coalesce(sum(n), 0), coalesce(string_agg(n::text, ',' order by n), '') from c where upto <= {limit}""")
    fit_patients, fit_rows, fit_counts = cur.fetchone()
    from chiron_mcp import coderun as C

    was_rows, C.DATA_ROWS = C.DATA_ROWS, limit
    try:
        r = run("import pandas as pd, json\nv = pd.read_csv('in/visit.csv')\n"
                "print(len(v), v['patient'].nunique(), ','.join(str(x) for x in sorted(v.groupby('patient').size().tolist())))\n"
                "print(json.load(open('in/tables.json'))['tables'][0].get('cut'))", [{"of": "visit"}])
    finally:
        C.DATA_ROWS = was_rows
    out = (r.get("printed") or "").strip().splitlines() + ["", ""]
    check(f"a table over the row limit ({limit:,} here) ends with a whole patient: every patient in it has every one of their rows (the count "
          "of each equals SQL), and none after",
          0 < fit_rows <= limit and out[0].split() == [str(fit_rows), str(fit_patients), fit_counts],
          (out[0][:80], fit_rows, fit_patients, r.get("error") or r.get("problem")))
    cut = ((r.get("data") or [{}])[0].get("cut") or "")
    told = " ".join(r.get("notes") or [])
    check("the code and the model are told how many patients it holds and how many have any, and that figures are for those only",
          f"every row of {fit_patients:,} of the {with_visits:,} patients" in cut and cut == out[1]
          and (r.get("data") or [{}])[0].get("patients") == fit_patients
          and f"{fit_rows:,} of {visits:,} rows" in told and "for those" in told and "first sentence" in told, (cut, told[:200]))
    # the cut at odd limits: below one patient's own rows, at them, one past them, and a latest-N table
    cur.execute("""select count(*) from subject s join encounter e on e._subject_id = s._subject_id
                   group by s._id order by s._id limit 2""")
    first, second = (int(x[0]) for x in cur.fetchall())
    seen = []
    for limit in (first - 1, first, first + 1, first + second, 1_000):
        cur.execute(f"""with n as (select s._id, count(*) n from subject s join encounter e on e._subject_id = s._subject_id group by 1),
                             c as (select n, sum(n) over (order by _id) upto from n)
                        select count(*), coalesce(sum(n), 0) from c where upto <= {limit}""")
        want = tuple(int(x) for x in cur.fetchone())
        C.DATA_ROWS = limit
        try:
            r = run("import pandas as pd\nv = pd.read_csv('in/visit.csv')\nprint(v['patient'].nunique(), len(v))", [{"of": "visit"}])
        finally:
            C.DATA_ROWS = was_rows
        one = (r.get("data") or [{}])[0]
        seen.append((limit, tuple(int(x) for x in (r.get("printed") or "-1 -1").split()), want, one.get("patients"), one.get("rows"),
                     (one.get("cut") or "")[:60], " ".join(r.get("notes") or "")))
    check(f"the cut at odd limits (below the first patient's own {first} rows, at them, one past, the first two, 1,000): the "
          "patients and rows in the box equal SQL every time, and what the run is told agrees",
          all(got == want == (patients, rows) for _l, got, want, patients, rows, _c, _n in seen), [s[:5] for s in seen])
    none, alone = seen[0], seen[1]
    check("a table with room for no whole patient has its header alone and says so in plain words (never '0 patients', never a part of one)",
          none[2] == (0, 0) and none[5].startswith("no rows: the first patient alone") and "has no rows" in none[6]
          and "Work nothing out from it" in none[6] and "0 patients" not in none[6], (none[5], none[6][:160]))
    check("a table that holds one patient says 'that one patient'",
          alone[2] == (1, first) and "for that one patient only" in alone[6] and "those 1 patients" not in alone[6], alone[6][:200])
    cur.execute(f"""select l."{ds}__observation__description", count(*) from observation o
                    join "lkp_{ds}__observation__description" l on l._collection_id = o._id group by 1 order by 2 desc limit 1""")
    lab = cur.fetchone()[0]
    cur.execute(f"""with n as (select s._id, least(count(*), 3) n from subject s join observation o on o._subject_id = s._subject_id
                                join "lkp_{ds}__observation__description" l on l._collection_id = o._id
                                where l."{ds}__observation__description" = %s group by 1),
                         c as (select n, sum(n) over (order by _id) upto from n)
                    select count(*), coalesce(sum(n), 0), (select sum(n) from n) from c where upto <= 1000""", (lab,))
    want = tuple(int(x) for x in cur.fetchone())
    C.DATA_ROWS = 1_000
    try:
        r = run("import pandas as pd\nv = pd.read_csv('in/t.csv')\nprint(v['patient'].nunique(), len(v), int(v.groupby('patient').size().max()))",
                [{"of": {"lab": lab}, "latest": 3, "name": "t"}])
    finally:
        C.DATA_ROWS = was_rows
    check(f"a latest-3 table over the limit ends with a whole patient too ({lab}: patients and rows equal SQL, no patient with more than 3)",
          want[2] > 1_000 and (r.get("printed") or "").split() == [str(want[0]), str(want[1]), "3"],
          (r.get("printed"), want, r.get("error") or r.get("problem")))
    r = run("import pandas as pd\nv = pd.read_csv('in/t.csv')\nprint(int(v['value'].isna().sum()), len(v))",
            [{"of": {"lab": "Systolic Blood Pressure"}, "latest": 1, "name": "t"}])
    out = (r.get("printed") or "0 0").split()
    told = " ".join(r.get("notes") or [])
    check("a latest table whose records have no value says how many (the box counts the same) and how to get each patient's latest that has one",
          int(out[0]) > 0 and f"{int(out[0]):,} of these latest records have no value" in told and "'latest': 3" in told
          and "keep the newest by date" in told and ((r.get("data") or [{}])[0].get("empty") or {}).get("value") == int(out[0]),
          (out, told[:260]))
    r = run("import pandas as pd\nv = pd.read_csv('in/t.csv').dropna(subset=['value'])\n"
            "print(v.sort_values('date').groupby('patient').tail(1)['patient'].nunique())",
            [{"of": {"lab": "Systolic Blood Pressure"}, "latest": 3, "name": "t"}])
    check("following that advice gives more patients a value than the latest record alone",
          (r.get("printed") or "0").strip().isdigit() and int((r.get("printed") or "0").strip()) > int(out[1]) - int(out[0]),
          (r.get("printed"), out))
    probe = ("import resource, sys\nfrom chiron_mcp.bootstrap import ensure_django\nensure_django()\n"
             "from chiron_mcp import coderun as C, identity, query as Q, server as S\n"
             "ident = identity.resolve(sys.argv[1]); cd = Q.build(ident, [], []); count = S._count(ident, cd)\n"
             "peak = lambda: resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // (1024 * 1024 if sys.platform == 'darwin' else 1024)\n"
             "Q._records(ident, S, cd, {'records': {'of': 'visit', 'limit': 10}}, count, [], caps=(10 ** 9, 10 ** 9, 10), keys=True,\n"
             "           sink=lambda c, v, rows: None)\n"
             "before = peak()\nt = C._Table(ident, Q, {}, False, C.DATA_BYTES)\n"
             "got = Q._records(ident, S, cd, {'records': {'of': 'visit', 'limit': C.DATA_ROWS}}, count, [],\n"
             "                 caps=(10 ** 9, 10 ** 9, C.DATA_ROWS), keys=True, sink=t.take)\n"
             "data = t.data(got['columns'])\nprint(t.rows, len(data), before, peak())\n")
    made = subprocess.run([sys.executable, "-c", probe, ds], cwd=str(ROOT), capture_output=True, text=True, env=dict(os.environ))
    figures = [int(x) for x in (made.stdout.strip().splitlines() or ["0"])[-1].split() if x.isdigit()] + [0, 0, 0, 0]
    check(f"making that {visits:,}-row table takes under 200 MB more memory (held all at once it took over 400)",
          figures[0] == visits and figures[1] > 10 ** 7 and 0 <= figures[3] - figures[2] < 200,
          (figures[:4], made.stderr.strip()[-200:]))

    # the patients chosen as chiron_query chooses them

    q = Q.run(ds, [{"condition": "asthma"}], "all", None, None, None)
    r = run("import pandas as pd\nprint(len(pd.read_csv('in/patients.csv')))", where=[{"condition": "asthma"}])
    check("`where` picks the same patients as chiron_query", r.get("patients") == q["count"]
          and (r.get("printed") or "").strip() == str(q["count"]), (r.get("patients"), q["count"], r.get("printed")))
    r = run("import pandas as pd\nprint(len(pd.read_csv('in/patients.csv')))", start_from=q["group"])
    check("`start_from` an earlier group", r.get("patients") == q["count"], (r.get("patients"), q["count"], r.get("error")))
    r = run("print(1)", where=[{"field": "income", "op": ">", "value": 10 ** 12}])
    check("no patients: not run, and says so", r.get("ok") is False and "No patients" in (r.get("problem") or ""), r.get("problem"))

    # never a field that identifies people
    for f in ("first", "last", "patient ID", "zip"):
        r = run("print(1)", [{"of": "patients", "fields": [f]}])
        check(f"patients field '{f}' refused", "never given to code" in (r.get("error") or ""), r.get("error"))
    r = run("print(1)", [{"of": "visit", "fields": ["date", "first"]}], where=[{"condition": "asthma"}])
    check("a records field that identifies people refused", "never given to code" in (r.get("error") or ""), r.get("error"))
    r = run("import pandas as pd\nprint(','.join(pd.read_csv('in/patients.csv').columns))")
    cols = (r.get("printed") or "").strip().split(",")
    check("the patients' default fields hold no names, ids or addresses",
          r.get("ok") and cols[0] == "patient" and not {"first", "last", "patient_id", "id", "zip", "address", "ssn"} & set(cols), cols)

    # files: Ask's limit for what code hands back
    r = run("""
import pandas as pd, matplotlib.pyplot as plt
pd.DataFrame({'a': range(2000)}).to_csv('many.csv', index=False)
open('notes.txt', 'w').write('\\n'.join(str(i) for i in range(900)))
open('own.html', 'w').write('<html><body><script>document.body.textContent = 1 + 1</script></body></html>')
import plotly.express as px
px.bar(x=['a', 'b'], y=[1, 2], title='A <a href="https://elsewhere.example/">chart</a>').write_html('chart.html', include_plotlyjs=False)
plt.plot([1, 2]); plt.savefig('chart.png')
""")
    kept = {f["name"]: f for f in r.get("files") or []}
    path = Path(os.environ["CHIRON_MCP_CODE_DIR"])
    many = kept.get("many.csv", {})
    lines = (path / many.get("stored", "x")).read_text().splitlines() if many.get("stored") else []
    check("a table made by code keeps 500 rows, and says so", len(lines) == 501 and many.get("rows") == 500 and "500" in (many.get("cut") or ""),
          (len(lines), many.get("cut")))
    notes = kept.get("notes.txt", {})
    check("a text file keeps 500 lines", notes.get("cut") and len((path / notes["stored"]).read_text().splitlines()) == 500, notes.get("cut"))
    chart = kept.get("chart.html", {})
    check("an interactive chart is kept as its figure, and a picture as a picture", chart.get("kind") == "chart"
          and str(chart.get("stored", "")).endswith(".fig") and chart.get("traces") == 1
          and kept.get("chart.png", {}).get("kind") == "image", sorted(kept))
    fig = (path / chart["stored"]).read_bytes() if chart.get("stored") else b""
    check("the kept figure is data: no script, and a link in its title is gone",
          fig.startswith(b"{") and b"<script" not in fig and b"elsewhere.example" not in fig and b'"A chart"' in fig, fig[:80])
    check("a page of the code's own is not kept, and the model is told why",
          "own.html" not in kept and any(n.startswith("own.html: ") and "plotly" in n for n in r.get("not_kept") or []), r.get("not_kept"))
    check("nothing a run wrote as a page is on disk", not [f.name for f in path.iterdir() if f.name.lower().endswith(".html")],
          sorted(f.name for f in path.iterdir()))
    check("files are kept only for the person (0600)", all(oct((path / f["stored"]).stat().st_mode)[-3:] == "600" for f in kept.values()))

    # the switches
    r = run("print(1)", [{"of": "patients"}] * 7)
    check("at most 6 tables", "At most 6" in (r.get("error") or ""), r.get("error"))
    os.environ["CHIRON_MCP_GROUP_LEVEL"] = "deid"
    r = run("print(1)")
    del os.environ["CHIRON_MCP_GROUP_LEVEL"]
    check("not in a group chat or someone else's conversation", "group chats" in (r.get("error") or ""), r.get("error"))
    os.environ["CHIRON_MCP_CODE_USERS"] = "someone,else"
    r = run("print(1)")
    del os.environ["CHIRON_MCP_CODE_USERS"]
    check("only the people on the list", "may not run code" in (r.get("error") or ""), r.get("error"))
    os.environ["CHIRON_MCP_CODE"] = "0"
    r = run("print(1)")
    os.environ["CHIRON_MCP_CODE"] = "1"
    check("off unless switched on", "off on this server" in (r.get("error") or ""), r.get("error"))
    hidden = subprocess.run([sys.executable, "-c", "from chiron_mcp.bootstrap import ensure_django; ensure_django(); "
                             "from chiron_mcp import server as S; print(S.limit_tools())"],
                            cwd=str(ROOT), capture_output=True, text=True,
                            env={k: v for k, v in os.environ.items() if k != "CHIRON_MCP_CODE"}).stdout
    check("switched off, the tool is not even listed", "chiron_query" in hidden and "chiron_run_code" not in hidden, hidden[-200:])
    shown = subprocess.run([sys.executable, "-c", "from chiron_mcp.bootstrap import ensure_django; ensure_django(); "
                            "from chiron_mcp import server as S; print(S.limit_tools('chiron_query,chiron_run_code'))"],
                           cwd=str(ROOT), capture_output=True, text=True, env=dict(os.environ, CHIRON_MCP_CODE="1")).stdout
    check("switched on and offered, it is listed", "chiron_run_code" in shown, shown[-200:])
    os.environ["CHIRON_MCP_CODE_SOCKET"] = str(SOCK) + ".missing"
    r = run("print(1)")
    os.environ["CHIRON_MCP_CODE_SOCKET"] = str(SOCK)
    check("no runner: says code cannot run now", "not running" in (r.get("error") or ""), r.get("error"))

    # one answer's runs have an end, through the tool itself (the count's own checks are in part 1)
    from chiron_mcp import coderun as C

    own_question()
    made = [run(f"print({i} * 7)", same_answer=True) for i in range(C.RUNS_MAX)]
    over = run("print('one too many')", same_answer=True)
    after = run("print('a new question')")
    check(f"one answer runs code {C.RUNS_MAX} times through the tool and no more: the next is refused, in words the model can act on, "
          "and a new question starts at none",
          [(m.get("printed") or "").strip() for m in made] == [str(i * 7) for i in range(C.RUNS_MAX)]
          and "used all its code runs" in (over.get("error") or "") and not over.get("printed")
          and (after.get("printed") or "").strip() == "a new question",
          ([m.get("error") or (m.get("printed") or "").strip() for m in made], over.get("error"), after.get("error") or after.get("printed")))
    shutil.rmtree(files, ignore_errors=True)


# --- part 3: the lab accounts -----------------------------------------------------------------
def part3() -> None:
    print("\n# Part 3: lab accounts (synthea-small)")
    files = code_env()
    from chiron_mcp import server as S
    from chiron_mcp.config import CONFIG

    ds = os.environ.get("TEST_DATASET", "synthea-small")
    before = CONFIG.username

    def as_user(user, code, tables=None):
        CONFIG.username = user
        own_question()
        try:
            return S.chiron_run_code(ds, "python", code, tables)
        finally:
            CONFIG.username = before

    show = ("import pandas as pd\np = pd.read_csv('in/patients.csv')\n"
            "print(list(p.columns), p['age'].min(), p['age'].max(), p['age'].isna().sum(), sorted(p['died'].unique().tolist()))")
    r = as_user("lab_phi", show, [{"of": "patients", "fields": ["gender", "age", "died"]}])
    out = r.get("printed") or ""
    check("[lab_phi] age and died worked out for each patient", r.get("ok") and "['patient', 'gender', 'age', 'died']" in out
          and "[0, 1]" in out, out or r.get("error"))
    r = as_user("lab_phi", "print(1)", [{"of": "patients", "fields": ["birthdate"]}])
    check("[lab_phi] a PHI-marked birth date is never given, even with the names switch on",
          "never given to code" in (r.get("error") or "") and "age" in (r.get("error") or ""), r.get("error"))
    r = as_user("lab_phi", "import pandas as pd\nprint(','.join(pd.read_csv('in/patients.csv').columns))")
    cols = (r.get("printed") or "").strip().split(",")
    check("[lab_phi] the default fields hold no PHI-marked field (birth date, city), and age instead",
          r.get("ok") and "birthdate" not in cols and "city" not in cols and "age" in cols, cols)
    r = as_user("lab_deid", show, [{"of": "patients", "fields": ["gender", "age", "died"]}])
    check("[lab_deid] age worked out from birth years", r.get("ok") and "'age'" in (r.get("printed") or ""), r.get("printed") or r.get("error"))
    check("[lab_deid] the tool says the age comes from birth years",
          any("birth year" in n for n in r.get("notes") or []), r.get("notes"))
    phi = as_user("lab_phi", "import pandas as pd\np = pd.read_csv('in/patients.csv')\nprint(p['age'].sum())", [{"of": "patients", "fields": ["age"]}])
    deid = as_user("lab_deid", "import pandas as pd\np = pd.read_csv('in/patients.csv')\nprint(p['age'].sum())", [{"of": "patients", "fields": ["age"]}])
    a, b = (int((x.get("printed") or "0").strip() or 0) for x in (phi, deid))
    check("[lab_deid] years-only ages differ from whole-date ages by at most a year each", 0 <= b - a <= phi.get("patients", 0), (a, b))
    r = as_user("lab_deid", "import pandas as pd\nr = pd.read_csv('in/condition.csv')\nprint(list(r.columns))",
                [{"of": "condition", "fields": ["description", "age"]}])
    check("[lab_deid] records carry the age at each record", r.get("ok") and "'age'" in (r.get("printed") or ""), r.get("printed") or r.get("error"))
    r = as_user("lab_agg", "print(1)")
    check("[lab_agg] aggregate only: no code", bool(r.get("error")) and not r.get("ok"), r.get("error"))
    r = as_user("lab_nobody", "print(1)")
    check("[lab_nobody] no patients: nothing runs", not r.get("ok") and (r.get("error") or "No patients" in (r.get("problem") or "")),
          r.get("error") or r.get("problem"))
    r = as_user("demouser", "print(1)")
    check("[demouser on the lab] no variables: no code", bool(r.get("error")) and not r.get("ok"), r.get("error"))
    r = as_user("lab_demog", "import pandas as pd\nprint(','.join(pd.read_csv('in/patients.csv').columns))")
    check("[lab_demog] only the fields its groups allow", (r.get("ok") or r.get("error")), r.get("printed") or r.get("error"))
    shutil.rmtree(files, ignore_errors=True)


# --- part 4: who may open an answer's files ---------------------------------------------------
def part4() -> None:
    print("\n# Part 4: an answer's files (in-process)")
    from chiron_mcp.bootstrap import ensure_django

    ensure_django()
    state = Path(tempfile.mkdtemp(prefix="code-tool-state-"))
    os.environ["CHIRON_MCP_STATE_DIR"] = str(state)
    from chiron_mcp import webapp as W

    tid, trace_id, key = "t-" + "a" * 8, "b" * 32, "c" * 32
    W._trace_root().mkdir(parents=True, exist_ok=True)
    d = W._trace_root() / tid
    (d / f"code-{key}").mkdir(parents=True)
    (d / f"code-{key}" / "r1-chart.png").write_bytes(b"png")
    level = W.access_of("synthea-10k", "demouser")[0]
    (d / f"{trace_id}.json").write_text(json.dumps({
        "id": trace_id, "user": "demouser", "thread": tid, "dataset": "synthea-10k", "code_dir": f"code-{key}",
        "access_level": level, "details": False, "steps": [], "done": True}))
    check("the asker may open their answer's files", (W._code_answer(trace_id, "demouser") or {}).get("code_dir") == f"code-{key}")
    check("someone else may not", W._code_answer(trace_id, "agguser") is None)
    check("an unknown answer gives nothing", W._code_answer("d" * 32, "demouser") is None)
    check("a file name must be a run's own", not W.coderun.STORED.match("../threads.json")
          and not W.coderun.STORED.match("r1-../x") and W.coderun.STORED.match("r1-chart.png"))
    check("a chart's kept name is a run's own too, and no file a run names can take its place",
          W.coderun.STORED.match("r1-chart.fig") and ".fig" not in W.CODE_FILE_TYPES and ".html" not in W.CODE_FILE_TYPES
          and W.CODE_CHART_KINDS == (".fig", ".html"))
    # (how a chart is read, cleaned, kept and served, and what the page does with it: tests/figures.py)
    shutil.rmtree(state, ignore_errors=True)


try:
    if "1" in PARTS:
        part1()
        part1_reader()
        part1_asks()
        part1_keep()
        part1_words()
        part1_box()
        part1_turns()
        part1_page()
        part1_room()
        part1_names()
        part1_tables()
        part1_stop()
    if "2" in PARTS and os.environ.get("CHIRON_MCP_WAREHOUSE_URL"):
        part2()
    if "3" in PARTS and LAB:
        part3()
    if "4" in PARTS and os.environ.get("CHIRON_MCP_WAREHOUSE_URL"):
        part4()
finally:
    runner.terminate()
    try:
        runner.wait(timeout=10)
    except subprocess.TimeoutExpired:
        runner.kill()
    LOG.close()

print(f"\n{'ALL PASS' if not fails else str(len(fails)) + ' FAILED: ' + ', '.join(fails)}")
raise SystemExit(1 if fails else 0)
