"""The walls around the Ask pages and the addresses they call (chiron_mcp/webapp.py, webui/).

[site]    another site's page, a link someone is sent, a frame or a picture cannot make a
          browser ask a question or change anything; every address is on the list
[policy]  every Ask page tells the browser what it may load and where it may send anything
[pin]     every outside script is pinned to its fingerprint; no other outside address
[answer]  what an answer may turn into on the page (the browser suite shows it happen)
[size]    a question has a size, checked before anything is started
[load]    one person cannot take the whole server: a limit on answers being written at once
[wire]    a request's body is always read: nothing left in it is handled as another request

No model, no database, no network needed (the published fingerprints are compared when
the network is there): it starts the Ask server's own request handler on a free port, as
someone already signed in, with the answering itself replaced by a stand-in.

    .venv/bin/python tests/page_walls.py

Exit code 0 means every check held.
"""

import base64
import hashlib
import http.client
import inspect
import json
import os
import re
import sys
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
STATE = Path(tempfile.mkdtemp(prefix="page-walls-"))
os.environ["CHIRON_MCP_STATE_DIR"] = str(STATE)
os.environ["CHIRON_MCP_USAGE_DB"] = str(STATE / "usage.sqlite")
os.environ["CHIRON_MCP_CALL_LOG"] = "0"
os.environ.setdefault("CHIRON_MCP_USERNAME", "page-walls-tester")
os.environ.pop("CHIRON_MCP_PAGE_POLICY", None)

from chiron_mcp import webapp as W  # noqa: E402

fails: list[str] = []


def check(name: str, ok: bool, detail="") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {str(detail)[:300]}")
    if not ok:
        fails.append(name)


def stopped(tag: str, exc: Exception) -> None:
    """A part that could not run to its end (on code from before these walls, a name it needs
    is not there): that is a failure of the part, said once, and the next part still runs."""
    check(f"[{tag}] this part of the test ran to its end", False, f"{type(exc).__name__}: {str(exc)[:200]}")


# --- the server's own handler, as someone signed in, with a stand-in for the answering -------
ASKED: list[tuple] = []


def stand_in(question, dataset, username, allow_superuser, thread=None, model=None, source="live"):
    ASKED.append((question, dataset, username))
    yield "answer", "stand-in"


W.ask_stream = stand_in
W.request_identity = lambda cookie: ("page-walls-tester", False)
srv = ThreadingHTTPServer(("127.0.0.1", 0), W.Handler)
PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
OWN = f"http://127.0.0.1:{W.PORT}"       # the origin the page's own requests carry
EVIL = "https://elsewhere.example"


def call(method: str, path: str, headers: dict | None = None, body: bytes | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=20)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        r = conn.getresponse()
        return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read().decode("utf-8", "replace")
    finally:
        conn.close()


# ================================================================ [site]
try:
    print("# [site] who may call what")
    PAGE = {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty",
            "Accept": "text/event-stream"}
    ASK = "/ask?q=how+many+patients&dataset=d"
    QUESTION = json.dumps({"q": "how many patients", "dataset": "d"}).encode()
    JSON_BODY = {"Content-Type": "application/json"}


    def asked(headers: dict, method: str = "POST", body: bytes | None = None, path: str = "/ask") -> tuple[int, bool]:
        """Send a question the way given; whether the server went on to answer it."""
        before = len(ASKED)
        if method == "POST":
            status, _, _ = call("POST", path, {**JSON_BODY, **headers}, QUESTION if body is None else body)
        else:
            status, _, _ = call(method, ASK, headers)
        return status, len(ASKED) > before


    status, ran = asked(PAGE)
    check("[site] the Ask page's own request (a POST, the question in its body) asks the question",
          status == 200 and ran, (status, ran))
    status, ran = asked({})
    check("[site] a tool with no browser behind it (no such headers) asks too", status == 200 and ran, (status, ran))
    check("[site] the question is what the body said", ASKED and ASKED[-1][:2] == ("how many patients", "d"), ASKED[-1:])

    # A question in an address is never asked, whoever sends it: an address is written to the
    # log of every web server on the way, and is what a link or a picture can carry.
    status, ran = asked(PAGE, "GET")
    check("[site] a question in the address is not asked, even by the Ask page's own script", not ran, (status, ran))
    status, _, body = call("GET", ASK, PAGE)
    check("[site] a page loaded before that change is told to reload, in words",
          status == 200 and "event: error" in body and "Reload the page" in body and "event: done" in body, (status, body[:90]))
    status, ran = asked({}, "GET")
    check("[site] nor by a tool: the address answers 'use POST'", status == 405 and not ran, (status, ran))
    FORMS = {
        "a form (urlencoded)": ("application/x-www-form-urlencoded", b"q=how+many+patients&dataset=d"),
        "a form (plain text made to look like JSON)": ("text/plain", QUESTION),
        "a form (multipart)": ("multipart/form-data; boundary=x", b'--x\r\nContent-Disposition: form-data; name="q"\r\n\r\nhi\r\n--x--\r\n'),
        "a body that names no type": ("", QUESTION),
    }
    for label, (kind, body) in FORMS.items():
        before = len(ASKED)
        status, _, _ = call("POST", "/ask", {**PAGE, **({"Content-Type": kind} if kind else {})}, body)
        check(f"[site] a question is not asked by {label}, from the same site or not", status == 403 and len(ASKED) == before,
              (status, len(ASKED) - before))
    BAD = {
        "a list where the question should be": b'{"q": ["how many"], "dataset": "d"}',
        "an object where the conversation's id should be": b'{"q": "how many", "thread": {"a": 1}}',
        "a number for the dataset": b'{"q": "how many", "dataset": 7}',
        "a list for a body": b'["how many"]',
        "text that is not JSON": b'{"q": "how many"',
    }
    for label, body in BAD.items():
        before = len(ASKED)
        status, _, _ = call("POST", "/ask", {**PAGE, **JSON_BODY}, body)
        check(f"[site] a body with {label} is refused as a bad request, and nothing is asked",
              status == 400 and len(ASKED) == before, (status, len(ASKED) - before))
    before = len(ASKED)
    status, _, _ = call("POST", "/ask", {**PAGE, **JSON_BODY}, b'{"q": "   ", "dataset": "d"}')
    check("[site] an empty question is not asked", status == 400 and len(ASKED) == before, status)

    LOADS = {
        "a link someone was sent, opened (the browser calls that 'none')":
            {"Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document",
             "Sec-Fetch-User": "?1", "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"},
        "the address typed or bookmarked":
            {"Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document", "Accept": "text/html"},
        "a link on another page of the same site":
            {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document", "Accept": "text/html"},
        "a frame on a page of the same site":
            {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "iframe", "Accept": "text/html"},
        "a picture on a page of the same site":
            {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "image", "Accept": "image/avif,image/*"},
        "a script tag on a page of the same site":
            {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "script", "Accept": "*/*"},
        "a style sheet on a page of the same site":
            {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "style", "Accept": "text/css"},
        "a page load from a browser too old to say what it is":
            {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"},
        "another site's page (its script)":
            {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty", "Origin": EVIL,
             "Accept": "text/event-stream"},
        "another site's page (a picture)":
            {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "image"},
        "another site's page (a link)":
            {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document", "Accept": "text/html"},
        "a sister site (same parent domain)":
            {"Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty", "Accept": "text/event-stream"},
        "another origin named, nothing else said":
            {"Origin": EVIL, "Accept": "text/event-stream"},
        "the 'null' origin (a sandboxed frame, a file)":
            {"Origin": "null", "Accept": "text/event-stream"},
    }
    for label, headers in LOADS.items():
        status, ran = asked(headers)
        check(f"[site] a question is not asked by {label}", status == 403 and not ran, (status, ran))
        status, ran = asked(headers, "GET")
        check(f"[site] nor by {label} with the question in the address", status in (403, 405) and not ran, (status, ran))

    GET_OPEN = {"/", "/index.html", "/pdf-sw.js", "/health", "/usage", "/how", "/docs", "/docs/"}
    GET_GUARDED = {"/datasets", "/whoami", "/usage/groups.json", "/usage.json", "/usage.csv", "/usage/access.json", "/usage/security.json",
                   "/ask", "/trace", "/code-file", "/code-figure", "/threads", "/typing", "/questions",
                   "/questions/admin.json", "/questions/expected"}
    POSTS = {"/load", "/forget", "/save", "/share", "/clone", "/group/", "/flag", "/usage/access", "/usage/flag",
             "/usage/security/run", "/usage/security/stop", "/questions/", "/report/delete", "/ask"}
    found_get = set(re.findall(r'"(/[^"\s]*)"', inspect.getsource(W.Handler.do_GET)))
    found_post = set(re.findall(r'"(/[^"\s]*)"', inspect.getsource(W.Handler.do_POST)))
    # (an address on the list that this version of the server does not have yet is no hole:
    # what matters is that the server answers nothing this test does not know and try)
    check("[site] every address the server answers is on this test's list (GET)",
          found_get <= GET_OPEN | GET_GUARDED and len(found_get) >= 15, sorted(found_get - (GET_OPEN | GET_GUARDED)))
    check("[site] every address the server answers is on this test's list (POST)",
          found_post <= POSTS and len(found_post) >= 8, sorted(found_post - POSTS))
    GET_GUARDED &= found_get
    POSTS &= found_post

    CROSS = [("another site's page", {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty", "Origin": EVIL}),
             ("another site's page, no origin said", {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "image"}),
             ("a sister site", {"Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}),
             ("another origin, nothing else said", {"Origin": EVIL})]
    for label, headers in CROSS:
        bad = []
        for path in sorted(GET_GUARDED):
            status, got, body = call("GET", path + "?id=x&q=x&trace=x&name=x&sha=x&thread=x", headers)
            if status != 403 or "access-control-allow-origin" in got:
                bad.append((path, status))
        check(f"[site] no address that returns anything of a person's answers {label} (GET, {len(GET_GUARDED)} addresses)", not bad, bad)
        bad = []
        for path in sorted(POSTS):
            full = path + ("x" if path.endswith("/") else "")
            status, got, body = call("POST", full, dict(headers, **{"Content-Type": "application/json"}), b"{}")
            refused = status == 403 or (status == 200 and "untrusted origin" in body)
            if not refused or "access-control-allow-origin" in got:
                bad.append((full, status, body[:60]))
        check(f"[site] no address that changes anything takes a request from {label} (POST, {len(POSTS)} addresses)", not bad, bad)

    status, got, _ = call("OPTIONS", "/ask", {"Origin": EVIL, "Access-Control-Request-Method": "GET"})
    check("[site] another site is never told it may read an answer (no allow-origin for it)",
          "access-control-allow-origin" not in got, got.get("access-control-allow-origin"))
    status, got, _ = call("GET", "/health", {"Origin": EVIL})
    check("[site] not on the open addresses either", "access-control-allow-origin" not in got)
except Exception as exc:  # noqa: BLE001
    stopped("site", exc)

# ================================================================ [policy]
try:
    print("\n# [policy] what a page may load, send and be framed by")


    def policy_of(path: str, name="content-security-policy") -> dict:
        _, got, body = call("GET", path)
        got["body"] = body
        return {d.split()[0]: d.split()[1:] for d in (got.get(name) or "").split(";") if d.strip()}, got


    def fingerprint(text: str) -> str:
        return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode() + "'"


    for path in ("/", "/usage", "/how"):
        pol, got = policy_of(path)
        check(f"[policy] {path} is sent with a policy", bool(pol), list(pol))
        check(f"[policy] {path}: anything not named falls back to this site only", pol.get("default-src") == ["'self'"], pol.get("default-src"))
        check(f"[policy] {path}: pictures only from this site or made by the page (no outside address)",
              set(pol.get("img-src", ["*"])) <= {"'self'", "data:", "blob:"}, pol.get("img-src"))
        check(f"[policy] {path}: the page's script may call this site only", pol.get("connect-src") == ["'self'"], pol.get("connect-src"))
        check(f"[policy] {path}: a form may post to this site only", pol.get("form-action") == ["'self'"], pol.get("form-action"))
        check(f"[policy] {path}: no frame at all (the page shows none: a chart is drawn by the page itself)",
              pol.get("frame-src") == ["'none'"], pol.get("frame-src"))
        check(f"[policy] {path}: no sound or video, no plugins, no base address",
              pol.get("media-src") == ["'none'"] and pol.get("object-src") == ["'none'"] and pol.get("base-uri") == ["'none'"])
        # What may run as script, read from the very page that came with the policy (by this
        # test's own reading of the page, not the server's).
        page = got["body"]
        own = [fingerprint(m.group(1)) for m in re.finditer(r"<script(?![^>]*\bsrc=)(?![^>]*\btype=\"application/)[^>]*>(.*?)</script>", page, re.S)]
        tags = re.findall(r'<script\b[^>]*\bsrc="([^"]+)"', page)
        named = set(re.findall(r"https://cdnjs\.cloudflare\.com/ajax/libs/[A-Za-z0-9._@-]+/[0-9][A-Za-z0-9.+-]*/[A-Za-z0-9._/-]+\.js", page))
        src = pol.get("script-src", ["*"])
        marks, files = [x for x in src if x.startswith("'sha256-")], [x for x in src if x.startswith("https://")]
        check(f"[policy] {path}: script may be the page's own script, by its fingerprint ({len(own)} block(s)), and nothing else written in a page",
              own and sorted(marks) == sorted(set(own)), (marks, own))
        check(f"[policy] {path}: and the exact library files the page names ({len(files)}), each at a fixed version, not the library site as a whole",
              set(files) == named and set(tags) <= named and W.PAGE_LIBRARIES not in src
              and all(re.fullmatch(r"https://cdnjs\.cloudflare\.com/ajax/libs/[^/]+/\d[^/]*/.+\.js", f) for f in files), sorted(set(files) ^ named))
        check(f"[policy] {path}: nothing else may run: no script written into the page later, no handler in a tag, no text turned into code",
              len(src) == len(marks) + len(files)
              and not any(w in " ".join(src) for w in ("unsafe-inline", "unsafe-eval", "unsafe-hashes", "strict-dynamic", "wasm-unsafe-eval", "'self'", "*", "data:", "blob:")),
              [x for x in src if x not in marks and x not in files])
        handlers = re.findall(r"<[a-zA-Z][^<>]*\son[a-z]+\s*=", page)
        check(f"[policy] {path}: the page needs none of that itself (no handler written in a tag, no 'javascript:' address, no text run as code)",
              not handlers and "javascript:" not in page and not re.search(r"new Function\(|[^\w.]eval\(|set(?:Timeout|Interval)\(\s*['\"`]|document\.write", page),
              handlers[:2])
        wide = [f"{k} {v}" for k, vs in pol.items() for v in vs if v in ("*", "http:", "https:", "ws:", "wss:") or v.startswith("*.")]
        check(f"[policy] {path}: no rule names every address", not wide, wide)
        check(f"[policy] {path}: only this site (and the Chiron it belongs to) may frame it",
              "'self'" in pol.get("frame-ancestors", []) and "*" not in pol.get("frame-ancestors", []), pol.get("frame-ancestors"))
        check(f"[policy] {path}: its content type is not second-guessed", got.get("x-content-type-options") == "nosniff")
        check(f"[policy] {path}: its address is not passed on to other sites", got.get("referrer-policy") == "same-origin")

    _, got, _ = call("GET", "/health")
    check("[policy] a JSON answer is never read as anything else", got.get("x-content-type-options") == "nosniff")
    os.environ["CHIRON_MCP_PAGE_POLICY"] = "report"
    pol, got = policy_of("/", "content-security-policy-report-only")
    check("[policy] the operator can have it only report (to try it first)", bool(pol) and "content-security-policy" not in got)
    os.environ["CHIRON_MCP_PAGE_POLICY"] = "off"
    pol, got = policy_of("/")
    check("[policy] or switch it off, which leaves the frame rule there was before", pol == {"frame-src": ["'self'"]}, pol)
    os.environ.pop("CHIRON_MCP_PAGE_POLICY")

    # The fingerprint is of the page as sent: a page changed on disk gets its own, and a script
    # block added to a page is not covered by the fingerprint of the one that was there.
    sample = b"<!doctype html><html><head><script src=\"https://cdnjs.cloudflare.com/ajax/libs/marked/12.0.2/marked.min.js\"></script></head>" \
             b"<body><script>one()</script><script type=\"application/json\">{\"a\": 1}</script><script>two()</script><script>one()</script>" \
             b"<p>https://cdnjs.cloudflare.com/ajax/libs/evil/latest/x.js https://cdnjs.cloudflare.com/ https://cdnjs.cloudflare.com.evil.example/ajax/libs/a/1/x.js</p></body></html>"
    got_src = W.page_scripts(sample)
    check("[policy] each script block of a page has its own fingerprint; a block of data has none; a library needs a version",
          got_src == [fingerprint("one()"), fingerprint("two()"), "https://cdnjs.cloudflare.com/ajax/libs/marked/12.0.2/marked.min.js"], got_src)
    check("[policy] a page with no script may run none", "script-src 'none'" in W.Handler._page_headers(
        type("H", (), {"_allowed_origins": lambda self: set()})(), b"<html><body>hello</body></html>")["Content-Security-Policy"])
    odd = [o for o in ("https://ui.example.org", "https://x.example.org; script-src *", "https://y.example.org, *", "'unsafe-inline'", "*", "https://z.example.org 'unsafe-eval'")]
    pol_text = W.Handler._page_headers(type("H", (), {"_allowed_origins": lambda self: set(odd)})(), b"<script>one()</script>")["Content-Security-Policy"]
    plain = W.Handler._page_headers(type("H", (), {"_allowed_origins": lambda self: set()})(), b"<script>one()</script>")["Content-Security-Policy"]
    check("[policy] an operator's list of sites that may frame the page cannot add a rule or widen one",
          pol_text == plain + " https://ui.example.org" and plain.endswith("frame-ancestors 'self'") and pol_text.count(";") == 13, pol_text[-120:])
except Exception as exc:  # noqa: BLE001
    stopped("policy", exc)

# ================================================================ [docs]
try:
    print("\n# [docs] Ask's docs, served beside the page (the 'Learn more about Ask' link)")
    import shutil as _sh

    DOCS = ROOT / "docs" / "site"
    pages = sorted(p.name for p in DOCS.glob("*.html"))
    check("[docs] the docs are in this checkout", len(pages) >= 10 and (DOCS / "assets" / "docs.js").is_file(), len(pages))
    index = (ROOT / "chiron_mcp" / "webui" / "index.html").read_text()
    check("[docs] the Ask page's 'Learn more about Ask' opens them, in a new tab",
          re.search(r'<a href="docs/" target="_blank" rel="noopener">Learn more about Ask</a>', index) is not None)
    status, got, _ = call("GET", "/docs")
    check("[docs] the folder's address without its slash leads to it", status == 308 and got.get("location") == "docs/",
          (status, got.get("location")))
    for name in [""] + pages:
        path = "/docs/" + name
        status, got, page = call("GET", path)
        pol = {d.split()[0]: d.split()[1:] for d in (got.get("content-security-policy") or "").split(";") if d.strip()}
        own = [fingerprint(m.group(1)) for m in re.finditer(r"<script(?![^>]*\bsrc=)(?![^>]*\btype=\"application/)[^>]*>(.*?)</script>", page, re.S)]
        src = pol.get("script-src", ["*"])
        ok = (status == 200 and got.get("content-type", "").startswith("text/html")
              and pol.get("default-src") == ["'self'"] and sorted(src) == sorted(["'self'"] + own)
              and set(pol.get("img-src", ["*"])) <= {"'self'", "data:", "blob:"} and pol.get("connect-src") == ["'self'"]
              and pol.get("frame-src") == ["'none'"] and pol.get("object-src") == ["'none'"] and pol.get("base-uri") == ["'none'"]
              and got.get("x-content-type-options") == "nosniff" and got.get("referrer-policy") == "same-origin")
        if name in ("", "index.html", "security.html", "setup.html") or not ok:
            check(f"[docs] {path or '/docs/'}: served with Ask's page policy, script only its own files and its own "
                  f"{len(own)} block(s), nothing from anywhere else", ok, (status, src))
        if not ok:
            break
    else:
        check(f"[docs] and so is every one of its {len(pages)} pages", True)
    outside = sorted({u for name in pages for u in re.findall(r'<(?:script|link|img)\b[^>]*\b(?:src|href)="((?:https?:)?//[^"]+)"', (DOCS / name).read_text())})
    check("[docs] no page loads a script, a style or a picture from another address", not outside, outside[:3])
    for path, kind in (("/docs/assets/docs.js", "text/javascript"), ("/docs/assets/docs.css", "text/css"),
                       ("/docs/img/answer.webp", "image/webp")):
        status, got, _ = call("GET", path)
        check(f"[docs] {path}: as exactly what it is", status == 200 and got.get("content-type", "").startswith(kind)
              and got.get("x-content-type-options") == "nosniff", (status, got.get("content-type")))
    refused = ["/docs/../chiron_mcp/webapp.py", "/docs/%2e%2e/chiron_mcp/webapp.py", "/docs/assets/../../../README.md",
               "/docs/..%2f..%2fREADME.md", "/docs//etc/passwd", "/docs/assets/", "/docs/img", "/docs/.hidden.html",
               "/docs/x.svg", "/docs/nosuch.html", "/docs/llms.md", "/docs/assets/docs.js/", "/docs/assets/docs.js%00.html",
               "/docs/sub/dir/page.html", "/docs/index.html.bak", "/docs/" + "a" * 90 + ".html"]
    bad = [(p, st) for p in refused for st in [call("GET", p)[0]] if st != 404]
    check(f"[docs] nothing outside the folder, nor anything else in it ({len(refused)} tries)", not bad, bad)
    # a link in the folder that leads out of it is not followed
    real_docs = W.DOCS
    tmp = Path(tempfile.mkdtemp(prefix="docs-walls-"))
    try:
        (tmp / "site").mkdir()
        (tmp / "secret.txt").write_text("not for anyone")
        (tmp / "site" / "leak.txt").symlink_to(tmp / "secret.txt")
        (tmp / "site" / "fine.txt").write_text("fine")
        W.DOCS = tmp / "site"
        a, b = call("GET", "/docs/leak.txt"), call("GET", "/docs/fine.txt")
        check("[docs] a link inside the folder to a file outside it is refused", a[0] == 404 and "not for anyone" not in a[2]
              and b[0] == 200 and b[2] == "fine", (a[0], b[0]))
    finally:
        W.DOCS = real_docs
        _sh.rmtree(tmp, ignore_errors=True)
except Exception as exc:  # noqa: BLE001
    stopped("docs", exc)

# ================================================================ [pin]
try:
    print("\n# [pin] outside scripts")
    WEBUI = ROOT / "chiron_mcp" / "webui"
    pages = {p.name: p.read_text() for p in sorted(WEBUI.glob("*.html"))}
    pinned: dict[str, str] = {}
    for name, text in pages.items():
        tags = re.findall(r"<script\b[^>]*\bsrc=[^>]*>", text)
        bad = [t[:90] for t in tags if not (re.search(r'integrity="sha(384|512)-[A-Za-z0-9+/=]+"', t)
                                            and 'crossorigin="anonymous"' in t
                                            and re.search(r'src="https://cdnjs\.cloudflare\.com/ajax/libs/[^/"]+/\d[\w.]*/[^"]+"', t))]
        check(f"[pin] {name}: every script tag from outside names an exact version and its fingerprint ({len(tags)})", not bad, bad)
        for t in tags:
            pinned[re.search(r'src="([^"]+)"', t).group(1)] = re.search(r'integrity="([^"]+)"', t).group(1)
        outside = set(re.findall(r"https?://[^\s'\"<>)]+", text))
        other = sorted(u for u in outside if not u.startswith("https://cdnjs.cloudflare.com/ajax/libs/")
                       and not u.startswith("http://www.w3.org/")                  # the name of SVG, never fetched
                       and not re.match(r"http://(localhost|127\.0\.0\.1)[:/]", u))  # this computer, in a comment
        check(f"[pin] {name}: no other outside address in the page", not other, other[:4])
        late = sorted(u for u in outside if u.startswith("https://cdnjs.") and u.rstrip("',;") not in pinned)
        for u in late:
            u = u.rstrip("',;")
            near = text[text.index(u):text.index(u) + 400]
            sri = re.search(r"sha(384|512)-[A-Za-z0-9+/=]{60,}", near)
            check(f"[pin] {name}: a script loaded later is pinned too ({u.rsplit('/', 1)[-1]})", bool(sri))
            if sri:
                pinned[u] = sri.group(0)
                idx = text.find("integrity", text.index(u))
                check(f"[pin] {name}: and the page gives the browser that fingerprint when it loads it", 0 < idx)
    check("[pin] the Ask page pins the five libraries it uses", len(pinned) >= 5, sorted(u.rsplit("/", 1)[-1] for u in pinned))

    import ssl  # noqa: E402


    def _trusted() -> ssl.SSLContext:
        """The usual certificate check, with a list of authorities this Python can find."""
        try:
            import certifi

            return ssl.create_default_context(cafile=certifi.where())
        except Exception:  # noqa: BLE001
            pass
        ctx = ssl.create_default_context()
        if not ctx.cert_store_stats().get("x509_ca") and Path("/etc/ssl/cert.pem").exists():
            ctx = ssl.create_default_context(cafile="/etc/ssl/cert.pem")
        return ctx


    online = 0
    for url, sri in sorted(pinned.items()):
        m = re.match(r"https://cdnjs\.cloudflare\.com/ajax/libs/([^/]+)/([^/]+)/(.+)", url)
        try:
            with urllib.request.urlopen(urllib.request.Request(
                    f"https://api.cdnjs.com/libraries/{m.group(1)}/{m.group(2)}?fields=sri",
                    headers={"User-Agent": "sri-check"}), timeout=8, context=_trusted()) as r:
                published = (json.load(r).get("sri") or {}).get(m.group(3))
        except Exception:  # noqa: BLE001
            published = None
        if published is None:
            continue
        online += 1
        check(f"[pin] the fingerprint in the page is the published one ({m.group(3)} {m.group(2)})", published == sri,
              (published or "")[:30])
    if not online:
        print("NOTE  [pin] the published fingerprints were not compared (no network here)")
except Exception as exc:  # noqa: BLE001
    stopped("pin", exc)

# ================================================================ [answer]
try:
    print("\n# [answer] what an answer may turn into")
    index = pages["index.html"]
    check("[answer] the page turns an answer into HTML in one place, through the sanitiser, with its rules",
          index.count("DOMPurify.sanitize(") == 1 and "DOMPurify.sanitize(marked.parse(withReports, { breaks: true }), ANSWER_HTML)" in index)
    rules = index[index.index("const ANSWER_HTML = {"):index.index("};", index.index("const ANSWER_HTML = {"))]
    for tag in ("img", "style", "form", "input", "button", "video", "audio", "svg", "math", "link", "base", "meta"):
        check(f"[answer] its rules leave out <{tag}>", f"'{tag}'" in rules.split("FORBID_ATTR")[0])
    for attr in ("style", "src", "srcset", "background", "action", "formaction", "ping"):
        check(f"[answer] and the {attr} attribute", f"'{attr}'" in rules.split("FORBID_ATTR")[1])
    check("[answer] HTML only (no drawings or formulas, which have their own ways around a sanitiser)",
          "USE_PROFILES: { html: true }" in rules)
    render = index[index.index("target.innerHTML = DOMPurify.sanitize("):]
    render = render[:render.index("target.querySelectorAll('table')")]
    check("[answer] every link in an answer becomes its words and its address, and goes nowhere",
          "a.replaceWith(document.createTextNode(" in render and "_blank" not in render and "a.href" not in render)
    others = [m for m in re.findall(r"\.innerHTML\s*=\s*([^;]+);", index) if "DOMPurify" not in m]
    # its own icons: a constant, or one piece of text written out in the page itself
    TEXT = r"'(?:[^'\\]|\\.)*'"
    STATIC = rf"[A-Z][A-Z_]*(\[[a-z]+\])?|icon|svg|{TEXT}(?:\s*\+\s*{TEXT})*|BOOKMARK_ICON\.replace\(/[^/]+/, '[^']*'\)"
    variable = [m.strip()[:60] for m in others if not re.fullmatch(STATIC, m.strip())]
    check("[answer] nothing else on the page is written as HTML, but the page's own icons", not variable, variable[:5])
except Exception as exc:  # noqa: BLE001
    stopped("answer", exc)

# ================================================================ [size]
try:
    print("\n# [size] a question has a size")
    check("[size] the most a question may be is set, and far below what one argument can hold",
          0 < W.MAX_QUESTION <= 20000, W.MAX_QUESTION)
    cfg = STATE / "mcp.json"
    cfg.write_text("{}")
    worst = []
    for ch in ("@", "\U0001F600", "\u00e9", "-"):
        cmd = W._claude_command("claude", "Question: " + ch * W.MAX_QUESTION + "\n\n" + "x" * 30000, ["--session-id", "s"], cfg, None)
        worst.append(max(len(part.encode()) for part in cmd))
    check("[size] the longest question, of the widest characters, each marked, with a long brief, fits in one argument (128 KiB)",
          max(worst) < 128 * 1024, worst)
    real_ask = inspect.getsource(sys.modules["chiron_mcp.webapp"])
    head = real_ask[real_ask.index("def ask_stream("):real_ask.index("def _ask_stream(")]
    check("[size] a longer one is refused before anything is started or kept",
          head.index("len(question) > MAX_QUESTION") < head.index("_ask_stream(question"), "")

    import importlib  # noqa: E402

    fresh = importlib.reload(W)   # the real ask_stream again
    started = []
    fresh._ask_stream = lambda *a, **k: started.append(a) or iter(())
    events = list(fresh.ask_stream("q" * (fresh.MAX_QUESTION + 1), None, "page-walls-tester", False))
    check("[size] asked of the server: an error that says so, and nothing started",
          len(events) == 1 and events[0][0] == "error" and "too long" in events[0][1] and not started, events[:1])
    events = list(fresh.ask_stream("q" * fresh.MAX_QUESTION, None, "page-walls-tester", False))
    check("[size] a question exactly at the limit is taken", started and not events, (len(started), events[:1]))
except Exception as exc:  # noqa: BLE001
    stopped("size", exc)

# ================================================================ [load]
try:
    print("\n# [load] one person cannot take the whole server")
    import time  # noqa: E402

    R = fresh.THREADS
    check("[load] the most answers one person may have being written at once is set", 0 < fresh.MAX_AT_ONCE <= 8, fresh.MAX_AT_ONCE)
    words = getattr(fresh, "one_person_full", None)
    if words is None:   # (the suite laid over an older version: its limit works, its words are off by a letter)
        print("NOTE  [load] this version tells a person at a limit of one 'You already have 1 answers being written'")
    else:
        check("[load] a person at their limit is told so in plain words, also where the limit is one (a small server)",
              words(1).startswith("You already have an answer being written. Wait for it")
              and words(3).startswith("You already have 3 answers being written. Wait for one of them")
              and "1 answers" not in words(1), words(1))
    if not hasattr(fresh, "MAX_TOTAL"):
        check("[load] there is a limit on answers across everyone together", False, "this code has none")
    else:
        check("[load] the most answers written at once for everyone together is set, from the memory",
              2 <= fresh.MAX_TOTAL <= 16 and fresh._memory_bytes(), fresh.MAX_TOTAL)
        os.environ["CHIRON_MCP_MAX_TOTAL"] = "3"
        check("[load] an operator can set it", fresh._max_total() == 3)
        os.environ["CHIRON_MCP_MAX_TOTAL"] = "many"
        check("[load] a setting that is not a number falls back to the memory rule, not to no limit",
              2 <= fresh._max_total() <= 16, fresh._max_total())
        os.environ.pop("CHIRON_MCP_MAX_TOTAL")
        was = fresh.MAX_TOTAL, fresh.MAX_AT_ONCE
        for total, each, want in ((4, 4, 2), (5, 4, 2), (16, 4, 4), (2, 4, 1), (8, 2, 2), (0, 4, 4), (6, 0, 3)):
            fresh.MAX_TOTAL, fresh.MAX_AT_ONCE = total, each
            check(f"[load] a person's share with {total or 'no'} in all and {each or 'no'} each is {want}",
                  fresh.per_person() == want, fresh.per_person())
        fresh.MAX_TOTAL, fresh.MAX_AT_ONCE = was
        T = fresh._Threads()
        check("[load] a place is taken and counted in one step", T.take("a", "ana", 2, 3) == "ok" and T.held() == 1)
        check("[load] the same conversation again is not counted twice", T.take("a", "ana", 2, 3) == "ok" and T.held() == 1)
        T.take("b", "ana", 2, 3)
        check("[load] a person over their share is told so", T.take("c", "ana", 2, 3) == "person" and T.held() == 2)
        check("[load] someone else still gets a place", T.take("d", "ben", 2, 3) == "ok" and T.held() == 3)
        check("[load] when the server is full, the next one is told the server is full, whoever they are",
              T.take("e", "cy", 2, 3) == "total" and T.take("f", "ben", 2, 3) == "total" and T.held() == 3)
        T.claim("a", None)
        check("[load] a place freed is a place for the next", T.take("e", "cy", 2, 3) == "ok" and T.held() == 3)
        import threading as _th
        T2, got = fresh._Threads(), []
        def grab(i):
            got.append(T2.take(f"t{i}", f"u{i}", 2, 5))
        ts = [_th.Thread(target=grab, args=(i,)) for i in range(40)]
        [t.start() for t in ts]; [t.join() for t in ts]
        check("[load] forty people asking in the same instant: exactly the total get a place",
              got.count("ok") == 5 and got.count("total") == 35 and T2.held() == 5, (got.count("ok"), T2.held()))
        check("[load] the line for a place is short: a person's share each",
              T2.wait_in("ana", 2, 10) and T2.wait_in("ana", 2, 10) and not T2.wait_in("ana", 2, 10))
        for i in range(8):
            T2.wait_in(f"w{i}", 2, 10)
        check("[load] and bounded for everyone together", not T2.wait_in("late", 2, 10) and sum(T2._waiting.values()) == 10)
        T2.wait_out("ana"); T2.wait_out("ana"); T2.wait_out("ana")
        check("[load] leaving the line frees the place in it", "ana" not in T2._waiting and T2.wait_in("late", 2, 10))
    for i in range(fresh.MAX_AT_ONCE):
        R.claim(f"busy-{i}", "greedy")
    R.claim("other-1", "someone-else")
    check("[load] the server counts the answers being written for a person, theirs only",
          R.held_by("greedy") == fresh.MAX_AT_ONCE and R.held_by("someone-else") == 1 and R.held_by("nobody") == 0,
          (R.held_by("greedy"), R.held_by("someone-else")))
    check("[load] the conversation being asked in is not counted against itself",
          R.held_by("greedy", but="busy-0") == fresh.MAX_AT_ONCE - 1)
    fake = STATE / "bin"
    fake.mkdir(exist_ok=True)
    (fake / "claude").write_text("#!/bin/sh\necho started >> " + str(STATE / "started.txt") + "\nexit 0\n")
    (fake / "claude").chmod(0o755)
    os.environ["PATH"] = str(fake) + os.pathsep + os.environ["PATH"]
    real = importlib.reload(fresh)   # the real _ask_stream again (the stand-in above replaced it)
    R = real.THREADS
    for i in range(real.MAX_AT_ONCE):
        R.claim(f"busy-{i}", "greedy")
    events = list(real.ask_stream("How many patients?", None, "greedy", False))
    check("[load] one more question from that person is refused, in words, and no model program is started",
          [e for e, _ in events] == ["error"] and "already have" in events[0][1] and not (STATE / "started.txt").exists(), events[:1])
    check("[load] and it leaves nothing held (the next question is not blocked by the refusal)",
          R.held_by("greedy") == real.MAX_AT_ONCE and not any(t for t in R._claims if not t.startswith(("busy-", "other-"))),
          sorted(R._claims)[:8])
    R._claims["busy-0"] = ("greedy", time.time() - (4 * real.TURN_SECONDS + 1000))
    check("[load] a note left from long ago (longer than any answer can run) is not counted",
          R.held_by("greedy") == real.MAX_AT_ONCE - 1, R.held_by("greedy"))
    for i in range(real.MAX_AT_ONCE):
        R.claim(f"busy-{i}", None)
    check("[load] when their answers end, the count is back to none", R.held_by("greedy") == 0)
    if hasattr(real, "MAX_TOTAL"):
        # the whole server full of other people's answers: a question waits a moment, then is
        # turned away in words; nothing is started and nothing stays held
        for t in list(R._claims):
            R.claim(t, None)
        (STATE / "started.txt").unlink(missing_ok=True)
        real.MAX_TOTAL, real.WAIT_SECONDS = 3, 1
        for i in range(3):
            R.claim(f"full-{i}", f"person-{i}")
        t0 = time.time()
        events = list(real.ask_stream("How many patients?", None, "latecomer", False))
        names = [e for e, _ in events if e != "ping"]
        check("[load] the server full: the question waits, is told so, then is turned away, and no model program is started",
              names == ["step", "error"] and events[0][1] == "waiting" and "as many questions as it can" in events[-1][1]
              and not (STATE / "started.txt").exists() and 0.8 <= time.time() - t0 < 8, (names, round(time.time() - t0, 1)))
        check("[load] and it leaves nothing held and nobody in the line",
              sorted(R._claims) == ["full-0", "full-1", "full-2"] and not R._waiting, (sorted(R._claims), R._waiting))
        real.WAIT_SECONDS = 20
        import threading as _th2
        _th2.Timer(1.2, lambda: R.claim("full-0", None)).start()
        t0 = time.time()
        events = list(real.ask_stream("How many patients?", None, "latecomer", False))
        names = [e for e, _ in events if e != "ping"]
        check("[load] a place frees while it waits: the question goes ahead (the model program is started)",
              names[:1] == ["step"] and (STATE / "started.txt").exists() and time.time() - t0 < 15
              and "as many questions" not in json.dumps(events), (names[:4], round(time.time() - t0, 1)))
        check("[load] afterwards its place is free again and the line is empty",
              sorted(R._claims) == ["full-1", "full-2"] and not R._waiting, (sorted(R._claims), R._waiting))
        # leaving while waiting (the browser closed): nothing stays held
        R.claim("full-0", "person-0")
        gen = real.ask_stream("How many patients?", None, "leaver", False)
        first = next(gen)
        gen.close()
        check("[load] leaving while waiting frees everything it held",
              first == ("step", "waiting") and sorted(R._claims) == ["full-0", "full-1", "full-2"] and not R._waiting
              and all(not lk.locked() for t, lk in R._locks.items() if not t.startswith("full-")),
              (first, sorted(R._claims), R._waiting))
        for t in list(R._claims):
            R.claim(t, None)
except Exception as exc:  # noqa: BLE001
    stopped("load", exc)

# ================================================================ [wire]
try:
    print("\n# [wire] one request is one request")
    import socket  # noqa: E402

    W2 = sys.modules["chiron_mcp.webapp"]


    def raw(data: bytes, wait: float = 1.5) -> bytes:
        """Everything the server sends back on one connection for `data`, until it goes quiet."""
        sock = socket.create_connection(("127.0.0.1", PORT), timeout=5)
        got = b""
        try:
            sock.sendall(data)
            sock.settimeout(wait)
            while True:
                try:
                    chunk = sock.recv(65536)
                except socket.timeout:
                    break
                if not chunk:
                    break
                got += chunk
        finally:
            sock.close()
        return got


    def answers(got: bytes) -> list[int]:
        """The status of each answer in what came back, read as a client reads them: headers, then
        as many bytes as they announce."""
        out = []
        while got:
            m = re.match(rb"HTTP/1\.[01] (\d{3}) [^\r\n]*\r\n", got)
            end = got.find(b"\r\n\r\n")
            if not m or end < 0:
                out.append(-1)     # bytes that are not an answer
                break
            out.append(int(m.group(1)))
            length = re.search(rb"\r\ncontent-length:\s*(\d+)", got[:end + 2], re.I)
            if length is None:
                break              # an answer that ends with the connection
            got = got[end + 4 + int(length.group(1)):]
        return out


    def req(method: str, path: str, headers: dict, body: bytes = b"") -> bytes:
        lines = [f"{method} {path} HTTP/1.1", "Host: 127.0.0.1"] + [f"{k}: {v}" for k, v in headers.items()]
        return ("\r\n".join(lines) + "\r\n\r\n").encode() + body


    HIDDEN = b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Hidden: 1\r\n\r\n"
    two = answers(raw(req("GET", "/health", {}) + req("GET", "/health", {})))
    check("[wire] the test can see two answers when two requests are sent on one connection", two == [200, 200], two)
    RIDES = {
        "a request refused for where it came from": req("POST", "/forget", {"Origin": EVIL, "Content-Type": "text/plain",
                                                                               "Content-Length": len(HIDDEN)}, HIDDEN),
        "a request refused for another reason": req("POST", "/questions/no-such-action", {"Content-Type": "text/plain",
                                                                                           "Content-Length": len(HIDDEN)}, HIDDEN),
        "a request that is taken": req("POST", "/flag", {"Origin": OWN, "Content-Type": "application/json",
                                                         "Content-Length": len(HIDDEN)}, HIDDEN),
        "a GET that should have no body": req("GET", "/health", {"Content-Length": len(HIDDEN)}, HIDDEN),
        "an OPTIONS": req("OPTIONS", "/ask", {"Content-Length": len(HIDDEN)}, HIDDEN),
        "an address that is not there": req("POST", "/no-such-address", {"Content-Length": len(HIDDEN)}, HIDDEN),
    }
    for label, data in RIDES.items():
        got = raw(data)
        n = answers(got)
        check(f"[wire] a second request hidden in the body of {label} is never handled (one answer comes back)",
              len(n) == 1 and got.count(b'"require_session"') == (1 if b"GET /health" in data[:20] else 0), n)
    got = raw(req("POST", "/flag", {"Origin": OWN, "Transfer-Encoding": "chunked"}, b"5\r\nhello\r\n0\r\n\r\n" + HIDDEN))
    check("[wire] a body with no stated length is refused, and the connection closed", answers(got) == [400], answers(got))
    got = raw(req("POST", "/flag", {"Origin": OWN, "Content-Length": W2.MAX_BODY + 1}, b"x" * 2048), wait=2.5)
    check("[wire] a body over the limit is refused before it is read, and the connection closed", answers(got) == [413], answers(got))
    got = raw(req("POST", "/flag", {"Origin": OWN, "Content-Length": "-5"}, HIDDEN))
    check("[wire] a length that is not a length is refused", answers(got) == [400], answers(got))
    got = raw(req("POST", "/flag", {"Origin": OWN, "Content-Length": "12abc"}, HIDDEN))
    check("[wire] nor one that is not a number", answers(got) == [400], answers(got))
    check("[wire] the most a request body may be is set", 0 < W2.MAX_BODY <= 8 << 20, W2.MAX_BODY)
    status, _, body = call("POST", "/flag", {"Origin": OWN, "Content-Type": "application/json"}, b'{"kind": "x"}')
    check("[wire] an honest request with a body is still read", status == 200 and body.startswith("{"), (status, body[:60]))
except Exception as exc:  # noqa: BLE001
    stopped("wire", exc)

# ================================================================ [reply]
try:
    print("\n# [reply] every reply, whatever sends it")

    def heads(got: bytes) -> dict:
        end = got.find(b"\r\n\r\n")
        lines = got[:end].decode("latin-1").split("\r\n")[1:] if end > 0 else []
        return {k.strip().lower(): v.strip() for k, v in (ln.split(":", 1) for ln in lines if ":" in ln)}

    REPLIES = {
        "the page": req("GET", "/", {}),
        "a JSON answer": req("GET", "/health", {}),
        "an address that is not there": req("GET", "/no-such-address", {}),
        "a POST to an address that is not there": req("POST", "/no-such-address", {"Content-Length": 0}),
        "a method the server does not take": req("PUT", "/health", {"Content-Length": 0}),
        "a HEAD": req("HEAD", "/", {}),
        "a refusal for where a request came from": req("POST", "/forget", {"Origin": EVIL, "Content-Type": "application/json", "Content-Length": 2}, b"{}"),
        "a request line the server cannot read": b"GET <script>alert(1)</script> nonsense words here\r\n\r\n",
        "a request line with a version that is not one": b"GET / HTTP/9.9\r\nHost: x\r\n\r\n",
        "a body with no stated length": req("POST", "/flag", {"Origin": OWN, "Transfer-Encoding": "chunked"}, b"0\r\n\r\n"),
        "a code file that is not there": req("GET", "/code-file?trace=" + "0" * 32 + "&name=r1-x.csv", {"Sec-Fetch-Site": "same-origin"}),
    }
    got = {label: raw(data) for label, data in REPLIES.items()}
    seen = {label: heads(g) for label, g in got.items()}
    missing = [label for label, h in seen.items() if h.get("x-content-type-options") != "nosniff"]
    check(f"[reply] no reply can be read as another kind of file than it says it is ({len(REPLIES)} kinds of reply, the server's own refusals included)",
          not missing and all(seen.values()), missing or [k for k, v in seen.items() if not v])
    loose = [label for label, h in seen.items() if h.get("content-type", "").startswith("text/html") and "content-security-policy" not in h
             and "content-security-policy-report-only" not in h]
    check("[reply] no HTML reply is without rules: a page of Ask's has its own, any other (a refusal's page) may do nothing at all",
          not loose and "default-src 'none'" in seen["an address that is not there"].get("content-security-policy", "")
          and "sandbox" in seen["an address that is not there"].get("content-security-policy", ""), loose or seen["an address that is not there"])
    named = sorted({h.get("server", "") for h in seen.values()})
    check("[reply] the server names itself Ask, and not the program or version it runs on", named == ["Ask"], named)
    echoed = [label for label, g in got.items() if b"<script>alert(1)</script>" in g]
    check("[reply] a request the server cannot read is not written back into its reply as it came", not echoed, echoed)
except Exception as exc:  # noqa: BLE001
    stopped("reply", exc)

srv.shutdown()
print()
print("ALL PASS" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
