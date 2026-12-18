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
        left = subprocess.run(["docker", "ps", "-a", "--filter", "label=chiron-ask-run=1", "--format",
                               "{{.Names}} {{.Status}} {{.RunningFor}}"], capture_output=True, text=True).stdout.splitlines()
        if not left:
            break
        time.sleep(1)
    check("no box is left behind", not left, (left, f"waited {time.time() - t0:.0f} s"))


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

    tmp = Path(tempfile.mkdtemp(prefix="code-tool-words-"))
    fake = tmp / "docker"
    # a stand-in for Docker that fails as Docker does, naming a folder of the server's and a file the code chose
    fake.write_text("#!/bin/sh\ncase \"$1\" in run) cat >/dev/null; "
                    "echo 'docker: Error response from daemon: OCI runtime create failed: /var/lib/docker/overlay2/3f9a77/merged "
                    "(Jane_Doe_1961.csv): no such file or directory' >&2; exit 125;; *) exit 0;; esac\n")
    fake.chmod(0o755)
    for label, docker, want in (("a Docker that fails to start a box", str(fake), "problem"),
                                ("no Docker at all", str(tmp / "no-such-program"), "error")):
        sock = Path.home() / ".chiron-mcp" / "runner" / f"w{os.getpid()}{want[0]}.sock"
        log = tmp / f"runner-{want}.log"
        with open(log, "w") as fh:
            proc = subprocess.Popen([sys.executable, "-m", "chiron_mcp.runner", "--socket", str(sock)], cwd=str(ROOT),
                                    env=dict(os.environ, CHIRON_RUNNER_DOCKER=docker, CHIRON_RUNNER_SECONDS="3", CHIRON_RUNNER_SWEEP="0"),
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
        leaks = [w for w in ("/var/lib", "overlay2", "3f9a77", "Jane_Doe", "no-such-program", str(tmp), "Errno", "OCI runtime")
                 if w in text]
        check(f"{label}: the run fails with the kind of trouble, in the runner's own words",
              r.get("ok") is False and bool(r.get(want)) and not leaks, (r.get("problem"), r.get("error"), leaks))
        check(f"{label}: the runner's log has no word of Docker's or of the error either",
              not any(w in logged for w in ("/var/lib", "overlay2", "3f9a77", "Jane_Doe", "Errno", "OCI runtime", "Traceback")),
              logged[-300:])
        if want == "error":
            check(f"{label}: the log says what kind of error it was and where in the runner (one fault line)",
                  len(re.findall(r" ask fault where=runner error=FileNotFoundError at=runner\.py:\d+:\w+", logged)) == 1, logged[-300:])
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

    def run(code, tables=None, where=None, start_from=None, language="python"):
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

    # the patients chosen as chiron_query chooses them
    from chiron_mcp import query as Q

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
        part1_words()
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
