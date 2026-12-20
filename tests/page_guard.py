"""Chiron's page is never left blank when its own files cannot load.

Behind a sign-on gateway an expired sign-in sends the page's own code and styling (the
files under assets/) to the sign-in page, the browser blocks them, and without a guard the
page stays white with nothing to click. Two things keep that from happening:

  [cache]    the page itself is checked with the server on every visit (deploy/routes.caddy),
             so a stored copy cannot outlive the sign-in it came with; its files keep their
             caching (they get a new name with every build);
  [guard]    the page carries a small script of its own, inline (a file would be blocked the
             same way): when one of its own files fails, it goes through Chiron's login page
             once (which sends a signed-in person straight back), and if that does not help,
             it says so, with a Sign in again button, instead of showing nothing;
  [browser]  the same script in a real browser (headless Chrome, when this computer has it),
             against a stand-in for the gateway: signed in, sign-in expired, sign-in that does
             not help (no circle), and failures of files that are not the page's own (left alone).

    .venv/bin/python tests/page_guard.py

Exit code 0 means every check held.
"""

import html
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "vendor" / "is4r-chiron-ui" / "index.html"
ROUTES = ROOT / "deploy" / "routes.caddy"
BASE = "/app/chiron/"

FAILED = 0
NOTES = 0


def check(name: str, ok: bool, detail: object = "") -> bool:
    global FAILED
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  {detail}" if detail not in ("", None) else ""))
    if not ok:
        FAILED += 1
    return ok


def note(text: str) -> None:
    global NOTES
    NOTES += 1
    print(f"NOTE  {text}")


def guard_script(text: str) -> str:
    """The page's inline script (the guard): the first <script> without a src."""
    m = re.search(r"<script>(.*?)</script>", text, re.S)
    return m.group(1) if m else ""


def part_cache() -> None:
    text = ROUTES.read_text() if ROUTES.exists() else ""
    block = re.search(r"handle \{\s*root \* /srv/ui(.*?)\n\}", text, re.S)
    body = block.group(1) if block else ""
    check("[cache] the page is checked with the server on every visit (no-cache), its files under assets/ are not",
          '@page not path /assets/*' in body and 'header @page Cache-Control "no-cache"' in body,
          "deploy/routes.caddy" if body else "no UI block in deploy/routes.caddy")


def part_guard(text: str) -> None:
    js = guard_script(text)
    check("[guard] the page carries its guard inline (a file of its own would be blocked the same way)", bool(js))
    first_module = text.find('<script type="module"')
    check("[guard] it comes before the page's own code", 0 <= text.find("<script>") < first_module, first_module)
    check("[guard] it listens for failed files in the capture phase (a failed file's error does not bubble)",
          re.search(r'addEventListener\("error",[\s\S]*\}, true\);', js) is not None)
    check("[guard] it reacts only to the page's own code and styling: same site, under assets/",
          "url.origin === location.origin" in js and r"assets\/[^/]+$" in js
          and 'el.tagName === "SCRIPT"' in js and "stylesheet" in js)
    check("[guard] it goes through Chiron's login page and back to the same address",
          '"accounts/login/?next=" + encodeURIComponent(location.pathname + location.search)' in js
          and "location.replace(signin)" in js)
    check("[guard] at most once in two minutes, remembered for the tab, so it cannot go round in a circle",
          "WAIT = 120000" in js and "sessionStorage.setItem(KEY" in js and "Date.now() - last > WAIT" in js)
    check("[guard] otherwise it says so, with a Sign in again button, and writes no page text as HTML",
          "Chiron could not load" in js and "Sign in again" in js and "innerHTML" not in js)


# ---------------------------------------------------------------------------------------
# a real browser against a stand-in for the gateway

def chrome() -> str | None:
    for c in (os.environ.get("CHROME"), "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              shutil.which("google-chrome"), shutil.which("chromium"), shutil.which("chromium-browser")):
        if c and Path(c).exists():
            return c
    return None


class Gateway:
    """The page and its files on one address; the sign-in page on another (a different
    origin, as a real sign-in service is). `signed_in` decides whether the files are served
    or sent to the sign-in; `login_signs_in` whether Chiron's login page fixes that."""

    def __init__(self, guard: str, signed_in: bool, login_signs_in: bool, extra: str = ""):
        self.signed_in, self.login_signs_in = signed_in, login_signs_in
        self.pages, self.logins = 0, []
        self.html = ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>Chiron</title>"
                     f"<script>{guard}</script>"
                     f'<script type="module" crossorigin src="{BASE}assets/index-test.js"></script>'
                     f'<link rel="stylesheet" crossorigin href="{BASE}assets/index-test.css">'
                     f"</head><body><div id=\"root\"></div>{extra}</body></html>").encode()
        gw = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # quiet
                pass

            def send(self, code, body=b"", ctype="text/html", headers=()):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                for k, v in headers:
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                u = urlsplit(self.path)
                if self.server is gw.signin_server:
                    return self.send(200, b"<!DOCTYPE html><p>sign-in service</p>")
                if u.path.startswith(BASE + "assets/index-test."):
                    if not gw.signed_in:
                        return self.send(302, headers=[("Location", f"http://localhost:{gw.signin_port}/idp/sso")])
                    if u.path.endswith(".js"):
                        return self.send(200, b"document.getElementById('root').setAttribute('data-app','started');"
                                              b"document.getElementById('root').textContent='app started';",
                                         "text/javascript")
                    return self.send(200, b"body{margin:0}", "text/css")
                if u.path == BASE + "accounts/login/":
                    nxt = parse_qs(u.query).get("next", [""])[0]
                    gw.logins.append(nxt)
                    if gw.login_signs_in:
                        gw.signed_in = True
                    safe = nxt if nxt.startswith("/") and not nxt.startswith("//") else BASE
                    return self.send(302, headers=[("Location", safe)])
                if u.path.startswith(BASE) and "/assets/" not in u.path and "/elsewhere/" not in u.path:
                    gw.pages += 1
                    return self.send(200, gw.html)
                return self.send(404, b"not found", "text/plain")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.signin_server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port, self.signin_port = self.server.server_address[1], self.signin_server.server_address[1]
        for s in (self.server, self.signin_server):
            threading.Thread(target=s.serve_forever, daemon=True).start()

    def close(self):
        for s in (self.server, self.signin_server):
            s.shutdown()
            s.server_close()


def _chrome(binary: str, profile: str, *args: str, out=subprocess.DEVNULL) -> subprocess.Popen:
    return subprocess.Popen([binary, "--headless=new", f"--user-data-dir={profile}", "--no-first-run",
                             "--no-default-browser-check", "--disable-extensions", "--disable-gpu", *args],
                            stdout=out, stderr=subprocess.DEVNULL, text=True, start_new_session=True)


def _stop(proc: subprocess.Popen) -> None:
    """The browser and every helper it started (they share its process group)."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.communicate()


def run_browser(binary: str, url: str) -> str | None:
    """What the page shows in the end: its <body> as the browser left it (the head holds the
    guard's own source, message words included, so it is left out). None when the page never
    settled: it kept going to new pages."""
    with tempfile.TemporaryDirectory() as profile:
        proc = _chrome(binary, profile, "--virtual-time-budget=8000", "--dump-dom", url, out=subprocess.PIPE)
        try:
            out, _ = proc.communicate(timeout=45)
        except subprocess.TimeoutExpired:
            _stop(proc)
            return None
    body = re.search(r"<body[\s\S]*</body>", out or "")
    return body.group(0) if body else ""


def run_live(binary: str, url: str, seconds: float = 6.0) -> None:
    """The page left open in a real browser for a while, in real time (the DOM dump above
    stops once the page is quiet, so a circle could hide behind it): the stand-in counts the visits."""
    with tempfile.TemporaryDirectory() as profile:
        proc = _chrome(binary, profile, "--remote-debugging-port=0", url)
        try:
            time.sleep(seconds)
        finally:
            _stop(proc)


# what a page that never settled shows: nothing to pass on
NEVER = "(the page never settled: it kept going to new pages)"


def part_browser(guard: str) -> None:
    binary = chrome()
    if not binary:
        note("no Chrome on this computer: the browser part did not run (it runs on a computer with Chrome)")
        return
    where = BASE + "cohorts/42?tab=2"

    gw = Gateway(guard, signed_in=True, login_signs_in=True)
    try:
        dom = run_browser(binary, f"http://127.0.0.1:{gw.port}{where}") or NEVER
        check("[browser] signed in: the page starts, the login page is not visited",
              'data-app="started"' in dom and not gw.logins and gw.pages == 1, dom if dom == NEVER else (gw.pages, gw.logins))
    finally:
        gw.close()

    gw = Gateway(guard, signed_in=False, login_signs_in=True)
    try:
        dom = run_browser(binary, f"http://127.0.0.1:{gw.port}{where}") or NEVER
        check("[browser] sign-in expired: once through the login page, back to the same address, and the page starts",
              'data-app="started"' in dom and gw.logins == [where] and gw.pages == 2, dom if dom == NEVER else (gw.pages, gw.logins))
    finally:
        gw.close()

    gw = Gateway(guard, signed_in=False, login_signs_in=False)
    try:
        dom = run_browser(binary, f"http://127.0.0.1:{gw.port}{where}") or NEVER
        link = re.search(r'<a href="([^"]+)"[^>]*>Sign in again</a>', dom)
        check("[browser] sign-in that does not help: no circle (the login page once), and the page says so",
              gw.logins == [where] and gw.pages == 2 and "Chiron could not load" in dom and 'role="alert"' in dom,
              (gw.pages, gw.logins))
        gw.logins, gw.pages = [], 0
        run_live(binary, f"http://127.0.0.1:{gw.port}{where}")
        check("[browser] and left open for a while, it stays put: the login page once, the page twice",
              gw.logins == [where] and gw.pages == 2, (gw.pages, len(gw.logins)))
        check("[browser] its Sign in again button goes to the login page and back to the same address",
              link is not None and html.unescape(link.group(1)) == BASE + "accounts/login/?next=" + "%2Fapp%2Fchiron%2Fcohorts%2F42%3Ftab%3D2",
              link.group(1) if link else "no button")
    finally:
        gw.close()

    extra = (f'<img src="{BASE}assets/missing.png" alt="">'
             f'<script src="{BASE}elsewhere/missing.js"></script>'
             f'<script src="http://localhost:1/nothing.js"></script>')
    gw = Gateway(guard, signed_in=True, login_signs_in=True, extra=extra)
    try:
        dom = run_browser(binary, f"http://127.0.0.1:{gw.port}{where}") or NEVER
        check("[browser] a failed picture, a failed file elsewhere on the site and one from another site are left alone",
              'data-app="started"' in dom and not gw.logins and gw.pages == 1 and "Chiron could not load" not in dom,
              (gw.pages, gw.logins))
    finally:
        gw.close()


def main() -> int:
    text = PAGE.read_text() if PAGE.exists() else ""
    if not check("[guard] Chiron's page is here to read", bool(text), str(PAGE.relative_to(ROOT))):
        return 1
    part_cache()
    part_guard(text)
    part_browser(guard_script(text))
    print()
    print(f"{FAILED} FAILED" if FAILED else "ALL PASS", f" ({NOTES} note(s))" if NOTES else "")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
