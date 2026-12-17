"""Lighter charts (chartlib.py): a chart's libraries kept once, and put back as it is shown.

Part 1 (no Docker, no Chiron): taking a library out and putting it back, byte for byte;
only scripts that are exactly a library the boxes ship are ever taken out (a look-alike of
the same length stays); a kept library is served only whole; the lock goes first in a chart
the page puts together, before anything of the chart's, after a doctype.

Part 2 (in-process web server, identities faked): code-file gives the page the chart
without its libraries (as text, the lock first) and anything else the chart whole as
before; code-lib gives a library only to someone signed in, only one the boxes ship, cached
for good, and refuses another site's page.

Part 3 (needs Docker and the code boxes, sandbox/README.md; CHART_BOXES=0 skips it): charts
made in both boxes lose their libraries (KNOWN is in step with the boxes) and come back
exactly as made.

    .venv/bin/python tests/chart_libs.py

Exit code 0 means every check held.
"""

import base64
import hashlib
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
STATE = Path(tempfile.mkdtemp(prefix="chart-libs-"))
os.environ["CHIRON_MCP_STATE_DIR"] = str(STATE)
os.environ.setdefault("CHIRON_MCP_USERNAME", "tester")

from chiron_mcp import chartlib as C  # noqa: E402

fails: list[str] = []


def check(name: str, ok: bool, detail="") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {str(detail)[:220]}", flush=True)
    if not ok:
        fails.append(name)


# A stand-in library, made KNOWN for parts 1 and 2 (the real ones are megabytes).
FAKE = b"/** fake.js v1 */ window.Fake = { draw: function (x) { return x; } };" * 50
FAKE_SHA = hashlib.sha256(FAKE).hexdigest()
C.KNOWN[FAKE_SHA] = ("fake.js 1", len(FAKE))
C.LENGTHS.add(len(FAKE))


def page(lib: bytes = FAKE, own: bytes = b"Fake.draw(1);") -> bytes:
    return (b"<!DOCTYPE html>\n<html>\n<head><meta charset=\"utf-8\" />\n"
            b"<script charset=\"utf-8\" type=\"text/javascript\">" + lib + b"</script>\n"
            b"</head><body><div id=\"c\"></div><script>" + own + b"</script>\n</body></html>")


def part1() -> None:
    print("\n# Part 1: taking libraries out and putting them back")
    libs = STATE / "libs-1"
    orig = page()
    lean = C.lean(orig, libs)
    check("a known library is taken out", FAKE not in lean and len(lean) < len(orig) - len(FAKE) + 200, len(lean))
    check("its marker keeps the script's own attributes",
          f'<script charset="utf-8" type="text/javascript" data-ask-lib="{FAKE_SHA}"></script>'.encode() in lean)
    check("the chart's own script stays", b"<script>Fake.draw(1);</script>" in lean)
    check("the library is kept once, whole", (libs / f"{FAKE_SHA}.js").read_bytes() == FAKE)
    check("it is kept for the server only (0600)", oct((libs / f"{FAKE_SHA}.js").stat().st_mode & 0o777) == "0o600")
    check("putting it back gives the chart exactly as made", C.full(lean, libs) == orig)
    check("a chart names what it needs, once each", C.needs(lean + lean) == [FAKE_SHA])
    twice = page() + page()
    check("two copies in one chart: both out, both back", C.full(C.lean(twice, libs), libs) == twice
          and C.lean(twice, libs).count(b"data-ask-lib") == 2)
    look = bytearray(FAKE)
    look[5] ^= 1
    odd = page(bytes(look))
    check("a look-alike of the same length is left in place", C.lean(odd, libs) == odd)
    check("anything else is left exactly as it was", C.lean(b"<p>no scripts</p>", libs) == b"<p>no scripts</p>")
    check("with no folder for libraries, nothing is taken out", C.lean(orig, None) == orig if not C.libs_dir() else True)
    check("a library is served only if known", C.lib("0" * 64, libs) is None and C.lib("../x", libs) is None)
    check("and only whole", C.lib(FAKE_SHA, libs) == FAKE)
    (libs / f"{FAKE_SHA}.js").write_bytes(FAKE[:-1] + b"!")
    check("a changed library file is not served", C.lib(FAKE_SHA, libs) is None)
    check("nor put back into a chart (the marker stays)", C.full(lean, libs) == lean)
    C.lean(orig, libs)
    check("the next chart keeps it whole again", C.lib(FAKE_SHA, libs) == FAKE)

    from chiron_mcp import webapp as W

    framed = W.frame_page(lean)
    lock = b'<meta http-equiv="Content-Security-Policy"'
    check("a chart for the page: its lock right after the doctype", framed.startswith(b"<!DOCTYPE html>" + lock))
    check("the lock is the chart frame's own (no network, nothing but inline scripts)",
          b"connect-src 'none'" in framed and b"default-src 'none'" in framed and b"form-action 'none'" in framed
          and b"base-uri 'none'" in framed and b"sandbox" not in framed.split(b">")[1])
    check("and DNS prefetching off", b'x-dns-prefetch-control" content="off"' in framed)
    sneaky = W.frame_page(b"<script>steal()</script><!DOCTYPE html><p>x")
    check("a script before the doctype comes after the lock", sneaky.startswith(lock))
    check("with a byte-order mark and spaces first, still right after the doctype",
          W.frame_page(b"\xef\xbb\xbf  <!doctype html><p>x").startswith(b"\xef\xbb\xbf  <!doctype html>" + lock))
    check("the picture helper at the end, as for a whole chart", b"ask-picture" in framed and framed.rstrip().endswith(b"</html>"))
    pg = (W.WEBUI / "index.html").read_text()
    check("the page builds a chart in a sandboxed frame (scripts only) and falls back to the whole file",
          "setAttribute('sandbox', 'allow-scripts')" in pg and "fr.srcdoc = page" in pg and "fr.src = url" in pg)
    check("the page checks a library's SHA-256 before using it", "crypto.subtle.digest('SHA-256'" in pg)
    import re

    script = re.search(r"<script>(.*?)</script>", pg, re.S)
    check("the page's own script holds no closing script tag (it would end the script there)",
          script and "</script" not in script.group(1).lower() and "<!--" not in script.group(1)
          and len(script.group(1)) > 200_000, len(script.group(1)) if script else None)


def part2() -> None:
    print("\n# Part 2: code-file and code-lib, over HTTP")
    from http.server import ThreadingHTTPServer

    from chiron_mcp import webapp as W

    libs = W._code_libs()
    tid, trace_id, key = "t-" + "a" * 8, "b" * 32, "c" * 32
    d = W._trace_root() / tid / f"code-{key}"
    d.mkdir(parents=True)
    orig = page()
    (d / "r1-chart.html").write_bytes(C.lean(orig, libs))     # kept the new way
    (d / "r2-old.html").write_bytes(orig)                     # kept whole, by an older Ask
    data = {"id": trace_id, "user": "dana", "thread": tid, "code_dir": f"code-{key}"}
    W._code_answer = lambda t, who: data if (t == trace_id and who == "dana") else None
    who = {"name": "dana"}
    W.request_identity = lambda cookie: (who["name"], False)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), W.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    def get(path, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("GET", path, headers=dict({"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Dest": "empty"}, **(headers or {})))
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, {k.lower(): v for k, v in r.getheaders()}, body

    q = f"trace={trace_id}&name="
    st, h, body = get(f"/code-file?{q}r1-chart.html&lean=1")
    check("the page gets a lean chart: text, the lock first, the library named",
          st == 200 and h.get("content-type", "").startswith("text/plain") and FAKE not in body
          and body.startswith(b"<!DOCTYPE html><meta http-equiv=\"Content-Security-Policy\"")
          and FAKE_SHA.encode() in body, (st, h.get("content-type"), len(body)))
    check("never stored by the browser", h.get("cache-control") == "no-store")
    st, h, body = get(f"/code-file?{q}r2-old.html&lean=1")
    check("a chart kept whole by an older Ask comes lean too", st == 200 and FAKE not in body and FAKE_SHA.encode() in body)
    check("its file is left as it was", (d / "r2-old.html").read_bytes() == orig)
    st, h, body = get(f"/code-file?{q}r1-chart.html", {"Sec-Fetch-Dest": "iframe"})
    check("in a frame of its own, the chart is whole, as before",
          st == 200 and FAKE in body and b"data-ask-lib" not in body and h.get("content-type", "").startswith("text/html")
          and "sandbox allow-scripts" in h.get("content-security-policy", ""), (st, len(body)))
    check("with DNS prefetching off", h.get("x-dns-prefetch-control") == "off")
    st, h, body = get(f"/code-file?{q}r1-chart.html", {"Sec-Fetch-Dest": "document"})
    check("opened as a page of its own, the chart still sits in a sandboxed frame",
          st == 200 and b'sandbox="allow-scripts"' in body and FAKE not in body)
    st, h, body = get(f"/code-lib?sha={FAKE_SHA}")
    check("a library for someone signed in", st == 200 and body == FAKE, st)
    check("as text, never to be run from Ask's address",
          h.get("content-type", "").startswith("text/plain") and h.get("x-content-type-options") == "nosniff"
          and "sandbox" in h.get("content-security-policy", ""))
    check("cached for good (a library never changes under its SHA-256)",
          "immutable" in h.get("cache-control", "") and "max-age=31536000" in h.get("cache-control", "")
          and "private" in h.get("cache-control", ""))
    st, _, _ = get("/code-lib?sha=" + "0" * 64)
    check("not a library the boxes ship: nothing", st == 404, st)
    st, _, _ = get("/code-lib?sha=../../threads.json")
    check("not a SHA-256: nothing", st == 404, st)
    st, _, _ = get(f"/code-lib?sha={FAKE_SHA}", {"Sec-Fetch-Site": "cross-site"})
    check("another site's page gets nothing", st == 403, st)
    who["name"] = ""
    st, _, _ = get(f"/code-lib?sha={FAKE_SHA}")
    check("someone not signed in gets nothing", st == 403, st)
    st, _, _ = get(f"/code-file?{q}r1-chart.html&lean=1")
    check("nor a chart", st == 403, st)
    who["name"] = "omar"
    st, _, _ = get(f"/code-file?{q}r1-chart.html&lean=1")
    check("a chart is still only for those who may read its answer", st == 404, st)
    srv.shutdown()


def part3() -> None:
    print("\n# Part 3: charts from both code boxes")
    from chiron_mcp import runner as R  # noqa: F401  (the runner module must import)

    sock = Path.home() / ".chiron-mcp" / "runner" / f"cl{os.getpid()}.sock"
    log = tempfile.NamedTemporaryFile(prefix="chart-libs-runner-", suffix=".log", delete=False)
    proc = subprocess.Popen([sys.executable, "-m", "chiron_mcp.runner", "--socket", str(sock)], cwd=str(ROOT),
                            env=dict(os.environ, CHIRON_RUNNER_SECONDS="60", CHIRON_RUNNER_AT_ONCE="1",
                                     CHIRON_RUNNER_WAIT="120", CHIRON_RUNNER_SWEEP="0"),
                            stdout=log, stderr=log)
    try:
        for _ in range(100):
            if sock.exists():
                break
            time.sleep(0.1)

        def call(header: dict) -> dict:
            s = socket.socket(socket.AF_UNIX)
            s.settimeout(240)
            s.connect(str(sock))
            s.sendall(json.dumps(dict(header, input_bytes=0, who="test")).encode() + b"\n")
            buf = b""
            while not buf.endswith(b"\n"):
                c = s.recv(1 << 20)
                if not c:
                    break
                buf += c
            s.close()
            return json.loads(buf)

        jobs = [("python", "import plotly.express as px\npx.bar(x=['a','b'], y=[1,2]).write_html('c.html', include_plotlyjs=True)"),
                ("r", "suppressPackageStartupMessages(library(plotly)); p <- plot_ly(x = c('a','b'), y = c(1,2), type = 'bar'); "
                      "htmlwidgets::saveWidget(p, 'c.html', selfcontained = TRUE)")]
        libs = STATE / "libs-3"
        for lang, code in jobs:
            r = call({"language": lang, "code": code})
            made = next((base64.b64decode(f["data"]) for f in r.get("files") or [] if f["name"] == "c.html"), b"")
            check(f"{lang}: the box makes a chart", r.get("ok") and len(made) > 1_000_000, (r.get("ok"), len(made), (r.get("stderr") or "")[-200:]))
            lean = C.lean(made, libs)
            check(f"{lang}: its libraries are taken out (KNOWN is in step with the box)",
                  b"plotly.js v" not in lean and len(lean) < 300_000, f"{len(made):,} -> {len(lean):,} bytes")
            check(f"{lang}: and come back exactly as made", C.full(lean, libs) == made)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()


def boxes_ready() -> bool:
    if os.environ.get("CHART_BOXES") == "0" or not shutil.which("docker"):
        return False
    out = subprocess.run(["docker", "images", "--format", "{{.Repository}}:{{.Tag}}"], capture_output=True, text=True)
    return "ask-sandbox-python:1" in out.stdout and "ask-sandbox-r:1" in out.stdout


try:
    part1()
    part2()
    if boxes_ready():
        part3()
    else:
        print("\n# Part 3 skipped: no Docker or no code boxes here")
finally:
    shutil.rmtree(STATE, ignore_errors=True)

print(f"\n{'ALL PASS' if not fails else str(len(fails)) + ' FAILED: ' + ', '.join(fails)}")
sys.exit(1 if fails else 0)
