"""Behind a sign-on gateway, the Ask server acts only for the person the gateway names.

Chiron signs a person in from the header a gateway puts on every request, and keeps that in
a session cookie. The Ask server is reached beside Chiron with the same cookie. A cookie can
be someone else's: an account whose password a person knows (the demo accounts' is
published), a browser two people use one after the other. Chiron switches such a session on
its next request; the Ask server never sees that request, so it must hold to the header
itself (chiron_mcp/webapp.py, Handler._who; the reading of the header is chiron_mcp/gateway.py).

[rule]   the one reading of the gateway's header, shared with Chiron's sign-on
[who]    a session counts only when the gateway names the same person on that very request
[every]  every address of the Ask server answers such a request as it answers nobody
[one]    there is one place in the server that says who is asking, and every handler asks it
[said]   what the person is told, and what the log keeps
[arrives] an administrator can see whether the gateway's header reaches Ask at all

No model, no database, no network: the Ask server's own request handler on a free port, a
stand-in for the answering, and sessions that are names in a cookie.

    .venv/bin/python tests/gateway_person.py

Exit code 0 means every check held.
"""

import ast
import contextlib
import http.client
import inspect
import io
import json
import os
import re
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
STATE = Path(tempfile.mkdtemp(prefix="gateway-person-"))
os.environ["CHIRON_MCP_STATE_DIR"] = str(STATE)
os.environ["CHIRON_MCP_USAGE_DB"] = str(STATE / "usage.sqlite")
os.environ["CHIRON_MCP_CALL_LOG"] = "0"
os.environ.setdefault("CHIRON_MCP_USERNAME", "gateway-person-tester")
for name in ("CHIRON_SSO_USER_HEADER", "CHIRON_SSO_STRIP_DOMAIN", "CHIRON_MCP_PAGE_POLICY"):
    os.environ.pop(name, None)

from chiron_mcp import gateway as G  # noqa: E402
from chiron_mcp import webapp as W  # noqa: E402

fails: list[str] = []


def check(name: str, ok: bool, detail="") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {str(detail)[:300]}")
    if not ok:
        fails.append(name)


def stopped(tag: str, exc: Exception) -> None:
    check(f"[{tag}] this part of the test ran to its end", False, f"{type(exc).__name__}: {str(exc)[:200]}")


# ================================================================ [rule]
try:
    print("# [rule] the one reading of the gateway's header")
    KEYS = {"OBLIX_UID": "HTTP_OBLIX_UID", "Oblix-Uid": "HTTP_OBLIX_UID", "oblix-uid": "HTTP_OBLIX_UID",
            "X-Remote-User": "HTTP_X_REMOTE_USER", "eppn": "HTTP_EPPN", "HTTP_EPPN": "HTTP_EPPN",
            "REMOTE_USER": "REMOTE_USER", " Oblix-Uid ": "HTTP_OBLIX_UID", "": None, None: None}
    got = {k: G.meta_key(k) for k in KEYS}
    check("[rule] a header's name is read as Django reads it", got == KEYS, {k: v for k, v in got.items() if v != KEYS[k]})
    NAMES = [("abc1de", False, "abc1de"), ("  ABC1DE ", False, "abc1de"), ("Pat.Person@Example.org", False, "pat.person@example.org"),
             ("Pat.Person@Example.org", True, "pat.person"), ("a@b@c", True, "a"), ("", False, ""), (None, False, ""), ("   ", True, "")]
    bad = [(v, s, G.username(v, s)) for v, s, want in NAMES if G.username(v, s) != want]
    check("[rule] a value is the account it stands for: trimmed, lower-cased, without its domain when the site says so", not bad, bad)
    H = [("Host", "x"), ("Oblix-Uid", "Dana"), ("Cookie", "sessionid=1")]
    check("[rule] the people a request names: one, from the gateway", G.named(H, "OBLIX_UID") == {"dana"}, G.named(H, "OBLIX_UID"))
    check("[rule] however the header's name is spelled on the way",
          all(G.named([(n, "dana")], setting) == {"dana"} for n in ("Oblix-Uid", "OBLIX-UID", "oblix_uid", "OBLIX_UID", "oBlIx-uId")
              for setting in ("OBLIX_UID", "Oblix-Uid", "HTTP_OBLIX_UID")))
    check("[rule] none, when the request carries no such header (a request from inside)", G.named([("Host", "x")], "OBLIX_UID") == set())
    check("[rule] none for a blank one, as Chiron's sign-on reads it", G.named([("Oblix-Uid", "  ")], "OBLIX_UID") == set())
    check("[rule] none when sign-on is off, or the setting is the web server's own variable, which is no header",
          G.named(H, "") == set() and G.named(H, None) == set() and G.named([("Remote-User", "dana")], "REMOTE_USER") == set())
    check("[rule] two, when a request names two people (the header twice, or in two spellings)",
          G.named([("Oblix-Uid", "dana"), ("Oblix_Uid", "omar")], "OBLIX_UID") == {"dana", "omar"}
          and G.named([("Oblix-Uid", "dana"), ("Oblix-Uid", "omar")], "OBLIX_UID") == {"dana", "omar"})
    check("[rule] another header that only looks alike names nobody",
          G.named([("X-Oblix-Uid", "omar"), ("Oblix-Uid-2", "omar"), ("Oblix", "omar")], "OBLIX_UID") == set())
    check("[rule] the reading needs nothing but the standard library (both programs can import it)",
          not [n for n in ast.walk(ast.parse(Path(G.__file__).read_text())) if isinstance(n, (ast.Import, ast.ImportFrom))
               and (getattr(n, "module", None) or n.names[0].name) != "__future__"])
except Exception as exc:  # noqa: BLE001
    stopped("rule", exc)

# --- the server's own handler; a session is a name in a cookie --------------------------------
ASKED: list[tuple] = []
SESSIONS = {"s-dana": "dana", "s-omar": "omar", "s-admin": "admin", "s-pat": "pat.person"}


def stand_in(question, dataset, username, allow_superuser, thread=None, model=None, source="live"):
    ASKED.append((question, dataset, username))
    yield "answer", f"an answer for {username}"


def identity(cookie):
    m = re.search(r"sessionid=([\w-]+)", cookie or "")
    who = SESSIONS.get(m.group(1)) if m else None
    return (who, who == "admin") if who else (None, False)


def info_of(who, allow_su):
    return {"username": who, "name": who.title(), "first_name": who.title(), "last_name": "", "email": f"{who}@example.org",
            "staff": who == "admin", "superuser": who == "admin",
            "datasets": [{"id": "d", "name": "D", "access_level": "deid", "names": False}]}


W.ask_stream = stand_in
W.request_identity = identity
W.user_info = info_of
W.dataset_refusal = lambda dataset, username, allow_superuser=False: None
W.access_of = lambda dataset, who: ("deid", False)
W.starter_pool = lambda dataset, who, allow_su: []
W.access_listing = lambda: {"people": [], "datasets": []}
srv = ThreadingHTTPServer(("127.0.0.1", 0), W.Handler)
PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
OWN = f"http://127.0.0.1:{W.PORT}"
PAGE = {"Sec-Fetch-Site": "same-origin", "Origin": OWN}


def call(method: str, path: str, headers=None, body: bytes | None = None):
    """One request; headers may be a dict or a list of pairs (to send one name twice)."""
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=20)
    try:
        conn.putrequest(method, path)
        pairs = list(headers.items()) if isinstance(headers, dict) else list(headers or [])
        if body is not None:
            pairs.append(("Content-Length", str(len(body))))
        for k, v in pairs:
            conn.putheader(k, v)
        conn.endheaders(body)
        r = conn.getresponse()
        return r.status, r.read().decode("utf-8", "replace")
    finally:
        conn.close()


def as_who(session: str | None, named=None, header: str = "Oblix-Uid", extra=None) -> list:
    """The headers of a request with this session cookie that the gateway says is from `named`
    (one name, several, or None for a request that did not come through the gateway)."""
    pairs = list((extra or PAGE).items())
    if session:
        pairs.append(("Cookie", f"csrftoken=x; sessionid={session}; other=1"))
    for person in ([named] if isinstance(named, str) else list(named or [])):
        pairs.append((header, person))
    return pairs


def whoami(headers) -> dict:
    status, body = call("GET", "/whoami", headers)
    return json.loads(body) if status == 200 else {"status": status}


def ask(headers, q="how many patients") -> tuple[int, str, list]:
    before = len(ASKED)
    status, body = call("POST", "/ask", list(headers) + [("Content-Type", "application/json")],
                        json.dumps({"q": q, "dataset": "d"}).encode())
    return status, body, ASKED[before:]


# ================================================================ [who]
try:
    print("\n# [who] a session counts only when the gateway names the same person")
    os.environ["CHIRON_SSO_USER_HEADER"] = "OBLIX_UID"
    me = whoami(as_who("s-dana", "dana"))
    check("[who] the gateway's person with their own session is that person", me.get("identity") == "dana" and (me.get("user") or {}).get("username") == "dana", me)
    status, body, ran = ask(as_who("s-dana", "dana"))
    check("[who] and their question is asked as them", status == 200 and ran == [("how many patients", "d", "dana")], (status, ran))

    me = whoami(as_who("s-admin", "dana"))
    check("[who] with another account's session (a password they knew, a shared browser) they are nobody",
          me.get("identity") is None and me.get("user") is None and "admin" not in json.dumps(me), me)
    status, body, ran = ask(as_who("s-admin", "dana"))
    check("[who] and nothing is asked: not as that account, not as themselves",
          not ran and "an answer for" not in body and W.NOT_LOGGED_IN in body, (status, ran, body[:120]))
    me = whoami(as_who("s-dana", "admin"))
    check("[who] the other way round too: an ordinary session the gateway says is the administrator's is nobody's",
          me.get("identity") is None, me)

    SPELLED = [("Oblix-Uid", "dana"), ("OBLIX-UID", "DANA"), ("oblix-uid", "  dana  "), ("Oblix_Uid", "Dana"), ("OBLIX_UID", "dana")]
    got = [(h, v, whoami(as_who("s-dana", v, header=h)).get("identity")) for h, v in SPELLED]
    check("[who] the same person however the gateway spells the header and their name", all(g[2] == "dana" for g in got), got)
    got = [(h, whoami(as_who("s-admin", "dana", header=h)).get("identity")) for h, _ in SPELLED]
    check("[who] and nobody, in every one of those spellings, with someone else's session", all(g[1] is None for g in got), got)

    me = whoami(as_who("s-dana", ["dana", "omar"]))
    check("[who] a request that names two people is nobody, whoever's session it carries", me.get("identity") is None, me)
    me = whoami(as_who("s-dana", ["omar", "dana"]))
    check("[who] in either order", me.get("identity") is None, me)
    pairs = as_who("s-dana", "omar") + [("Oblix_Uid", "dana")]
    check("[who] and when the second name comes in another spelling of the header", whoami(pairs).get("identity") is None, whoami(pairs))
    me = whoami(as_who("s-dana", ["dana", "DANA "]))
    check("[who] the same person named twice is that person", me.get("identity") == "dana", me)

    me = whoami(as_who("s-dana"))
    check("[who] a request that did not come through the gateway (no header: the deploy check, a test) keeps its session",
          me.get("identity") == "dana", me)
    me = whoami(as_who("s-dana", "   "))
    check("[who] a blank header is no header, as Chiron's sign-on reads it", me.get("identity") == "dana", me)
    me = whoami(as_who(None, "dana"))
    check("[who] the header alone signs nobody in: the server acts for a Chiron session, never for a header",
          me.get("identity") is None and me.get("error") == W.NOT_LOGGED_IN, me)
    me = whoami(as_who("s-none", "dana"))
    check("[who] nor with a cookie that is no session", me.get("identity") is None, me)

    os.environ["CHIRON_SSO_STRIP_DOMAIN"] = "1"
    check("[who] with the domain dropped from usernames, the header is read the same way",
          whoami(as_who("s-pat", "Pat.Person@Example.org")).get("identity") == "pat.person"
          and whoami(as_who("s-pat", "dana@example.org")).get("identity") is None)
    os.environ.pop("CHIRON_SSO_STRIP_DOMAIN")
    check("[who] and without that setting the whole value is the name",
          whoami(as_who("s-pat", "Pat.Person@Example.org")).get("identity") is None
          and whoami(as_who("s-pat", "pat.person")).get("identity") == "pat.person")

    os.environ["CHIRON_SSO_USER_HEADER"] = "X-Remote-User"
    check("[who] the header is the one the site names, not another",
          whoami(as_who("s-admin", "dana", header="X-Remote-User")).get("identity") is None
          and whoami(as_who("s-admin", "dana", header="Oblix-Uid")).get("identity") == "admin")
    os.environ.pop("CHIRON_SSO_USER_HEADER")
    me = whoami(as_who("s-admin", "dana"))
    check("[who] with sign-on off there is no gateway: a header means nothing, the session is the person", me.get("identity") == "admin", me)
    os.environ["CHIRON_SSO_USER_HEADER"] = "OBLIX_UID"
except Exception as exc:  # noqa: BLE001
    stopped("who", exc)

# ================================================================ [every]
try:
    print("\n# [every] every address answers such a request as it answers nobody")
    os.environ["CHIRON_SSO_USER_HEADER"] = "OBLIX_UID"
    # something of dana's to find: a conversation, as the server records one when it answers
    import uuid

    tid = str(uuid.uuid4())
    W.THREADS.touch(tid, "dana", "d", question="dana's own question")
    listed = call("GET", "/threads", as_who("s-dana", "dana"))[1]
    check("[every] (dana has a conversation the server lists for her)", "dana's own question" in listed, listed[:200])

    found_get = set(re.findall(r'"(/[^"\s]*)"', inspect.getsource(W.Handler.do_GET)))
    found_post = set(re.findall(r'"(/[^"\s]*)"', inspect.getsource(W.Handler.do_POST)))
    OPEN = {"/", "/index.html", "/pdf-sw.js", "/health", "/usage", "/how", "/docs", "/docs/"}  # pages and scripts, the same for everyone
    check("[every] the addresses are read from the server itself", len(found_get) >= 15 and len(found_post) >= 8, (len(found_get), len(found_post)))
    QUERY = f"?id={'0' * 32}&q=x&trace={'0' * 32}&name=r1-x.csv&sha=x&thread={tid or 'x'}&dataset=d"
    BODIES = [b"{}", json.dumps({"thread": tid or "x", "q": "what did dana ask", "dataset": "d", "token": "x", "saved": True,
                                 "trace": "0" * 32, "kind": "wrong", "user": "dana", "level": "phi"}).encode()]

    def volatile(text: str) -> str:
        """An answer without what changes from one request to the next (times, ids)."""
        text = re.sub(r'"(now|time|ts|at|elapsed|uptime|started|id|nonce)":\s*("[^"]*"|[\d.]+)', r'"\1": 0', text)
        # nobody is told one of two things: sign in, or (a session that is someone else's) open Chiron once
        text = text.replace(W.SESSION_NOT_YOURS, W.NOT_LOGGED_IN)
        return re.sub(r"\b\d{10,}(\.\d+)?\b", "0", text)

    def sweep(session, named, label_nobody) -> list:
        """Every address, as (session, named) and as nobody at all; where the answers differ."""
        differ = []
        for path in sorted(found_get - OPEN):
            a = call("GET", path + QUERY, as_who(session, named, extra=dict(PAGE, Accept="application/json")))
            b = call("GET", path + QUERY, as_who(None, label_nobody, extra=dict(PAGE, Accept="application/json")))
            if (a[0], volatile(a[1])) != (b[0], volatile(b[1])):
                differ.append(("GET", path, a[0], b[0], a[1][:80]))
        for path in sorted(found_post):
            for body in BODIES:
                full = path + ("x" if path.endswith("/") else "")
                extra = dict(PAGE, **{"Content-Type": "application/json"})
                a = call("POST", full, as_who(session, named, extra=extra), body)
                b = call("POST", full, as_who(None, label_nobody, extra=extra), body)
                if (a[0], volatile(a[1])) != (b[0], volatile(b[1])):
                    differ.append(("POST", full, a[0], b[0], a[1][:80]))
        return differ

    before = len(ASKED)
    differ = sweep("s-dana", "omar", "omar")
    check(f"[every] dana's session on a request the gateway says is omar's: every address answers as to nobody "
          f"({len(found_get - OPEN)} GET, {len(found_post)} POST, two bodies each)", not differ, differ[:4])
    differ = sweep("s-admin", "omar", "omar")
    check("[every] the administrator's session on such a request: the same", not differ, differ[:4])
    differ = sweep("s-dana", ["dana", "omar"], "omar")
    check("[every] a request that names two people, one of them the session's: the same", not differ, differ[:4])
    check("[every] and none of those requests asked anything", len(ASKED) == before, ASKED[before:])
    after = call("GET", "/threads", as_who("s-dana", "dana"))[1]
    check("[every] nor changed anything of dana's (her conversation is as it was)", volatile(after) == volatile(listed), after[:160])
    # the sweep can tell: with her own name on the request the same addresses do answer her
    differ = sweep("s-dana", "dana", "omar")
    check("[every] (the comparison can tell: as herself, addresses answer differently than to nobody)",
          len(differ) >= 4 and any(d[1] == "/threads" for d in differ), [d[:2] for d in differ])
    leaked = [p for p in sorted(found_get - OPEN) if "dana's own question" in call("GET", p + QUERY, as_who("s-dana", "omar"))[1]]
    check("[every] her question's words are in none of the answers to the other person", not leaked, leaked)
except Exception as exc:  # noqa: BLE001
    stopped("every", exc)

# ================================================================ [one]
try:
    print("\n# [one] one place says who is asking")
    source = Path(W.__file__).read_text()
    tree = ast.parse(source)
    handler = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Handler")

    def calls(node, name: str) -> list:
        out = []
        for n in ast.walk(node):
            if isinstance(n, ast.Call):
                f = n.func
                if (isinstance(f, ast.Name) and f.id == name) or (isinstance(f, ast.Attribute) and f.attr == name):
                    out.append(n.lineno)
        return out

    by_method = {m.name: m for m in handler.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))}
    outside = {name: calls(m, "request_identity") for name, m in by_method.items() if name != "_who" and calls(m, "request_identity")}
    check("[one] no handler works out who is asking by itself: only _who reads the session", not outside and calls(by_method["_who"], "request_identity"), outside)
    elsewhere = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "request_identity"]
    check("[one] nor does any function outside the handler", len(elsewhere) == 1, elsewhere)
    direct = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "session_username"]
    inside = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "request_identity")
    check("[one] the session cookie is read in one function", len(direct) == 1 and inside.lineno <= direct[0] <= inside.end_lineno, direct)
    cookie_reads = [n.lineno for n in ast.walk(handler) if isinstance(n, ast.Constant) and n.value == "Cookie"]
    who_fn = by_method["_who"]
    check("[one] and the request's cookie is handed to it in one place", len(cookie_reads) == 1 and who_fn.lineno <= cookie_reads[0] <= who_fn.end_lineno, cookie_reads)
    users = sorted(name for name, m in by_method.items() if calls(m, "_who"))
    check("[one] the handlers that act for a person ask there", len(users) >= 15, (len(users), users[:6]))
    # a handler that used a name for the asker without asking would be a hole: every use of
    # `who` in a handler method comes from _who() in that method, or was handed to it
    loose = []
    for name, m in by_method.items():
        params = {a.arg for a in m.args.args + m.args.kwonlyargs}
        uses = any(isinstance(n, ast.Name) and n.id == "who" and isinstance(n.ctx, ast.Load) for n in ast.walk(m))
        assigned_here = [n for n in ast.walk(m) if isinstance(n, ast.Assign) and any(
            isinstance(t, ast.Tuple) and any(isinstance(e, ast.Name) and e.id == "who" for e in t.elts) or (isinstance(t, ast.Name) and t.id == "who")
            for t in n.targets)]
        from_who = all(isinstance(a.value, ast.Call) and getattr(a.value.func, "attr", "") in ("_who", "_usage_who", "_library_who")
                       for a in assigned_here)
        if name != "_who" and uses and "who" not in params and not (assigned_here and from_who):
            loose.append(name)
    check("[one] wherever a handler names the asker, the name came from there", not loose, loose)
    src_who = inspect.getsource(W.Handler._who)
    check("[one] a mismatch is nobody, with no leftover right (never the session's account, never a superuser)",
          "return None, False" in src_who and "gateway_people(self.headers)" in src_who)
except Exception as exc:  # noqa: BLE001
    stopped("one", exc)

# ================================================================ [said]
try:
    print("\n# [said] what the person is told, and what the log keeps")
    os.environ["CHIRON_SSO_USER_HEADER"] = "OBLIX_UID"
    W._NOT_YOURS_SAID.clear()
    kept = io.StringIO()
    with contextlib.redirect_stderr(kept):
        me = whoami(as_who("s-admin", "dana"))
        for _ in range(25):
            whoami(as_who("s-admin", "dana"))
            call("GET", "/threads", as_who("s-admin", "dana"))
        whoami(as_who("s-omar", "dana"))
    lines = [ln for ln in kept.getvalue().splitlines() if "session" in ln]
    check("[said] the person is told what to do, in words: open Chiron once (which puts the session right)",
          me.get("error") == W.SESSION_NOT_YOURS and "Open Chiron" in me["error"] and "admin" not in me["error"], me)
    status, body = call("GET", "/datasets", as_who("s-admin", "dana"))
    check("[said] the page's own first call is told the same", status == 200 and json.loads(body).get("error") == W.SESSION_NOT_YOURS, body[:120])
    check("[said] the log keeps one line for the same two accounts, not one for every request (51 requests, 2 pairs)",
          len(lines) == 2 and "'dana'" in lines[0] and "'admin'" in lines[0] and "'omar'" in lines[1], lines)
    check("[said] that line names the two accounts and nothing else of the request (no cookie, no session id)",
          not any(s in kept.getvalue() for s in ("s-admin", "s-omar", "sessionid", "csrftoken")), kept.getvalue()[:200])
    W._NOT_YOURS_SAID.clear()
    kept = io.StringIO()
    with contextlib.redirect_stderr(kept):
        for i in range(700):
            W.session_not_gateway_person(f"u{i}", {"dana"})
    check("[said] what it remembers to stay quiet is bounded", len(W._NOT_YOURS_SAID) <= 501, len(W._NOT_YOURS_SAID))
    kept = io.StringIO()
    with contextlib.redirect_stderr(kept):
        whoami(as_who("s-dana", "dana"))
        whoami(as_who("s-dana"))
        whoami(as_who(None, "dana"))
    check("[said] nothing is logged for an ordinary request, one from inside, or one with no session", "session" not in kept.getvalue(), kept.getvalue()[:200])
except Exception as exc:  # noqa: BLE001
    stopped("said", exc)

# ================================================================ [arrives]
try:
    print("\n# [arrives] an administrator can see whether the gateway's header reaches Ask")
    os.environ["CHIRON_SSO_USER_HEADER"] = "OBLIX_UID"
    acc = json.loads(call("GET", "/usage/access.json", as_who("s-admin", "admin"))[1])
    check("[arrives] the access tab is told sign-on is on and that the header came with the request",
          acc.get("signon") == {"on": True, "arrives": True}, acc.get("signon") or acc)
    acc = json.loads(call("GET", "/usage/access.json", as_who("s-admin"))[1])
    check("[arrives] and when it did not (the gateway leaves the header off Ask's addresses), so the page can say so",
          acc.get("signon") == {"on": True, "arrives": False}, acc.get("signon") or acc)
    page = (ROOT / "chiron_mcp" / "webui" / "usage.html").read_text()
    check("[arrives] the page has words for that", "a.signon.on && !a.signon.arrives" in page and "did not arrive" in page)
    me = whoami(as_who("s-admin", "admin"))
    check("[arrives] whoami tells a staff account the same", (me.get("sso") or {}).get("arrives") is True
          and (whoami(as_who("s-admin")).get("sso") or {}).get("arrives") is False, me.get("sso"))
    check("[arrives] and tells an ordinary account nothing about the gateway", "sso" not in whoami(as_who("s-dana", "dana")))
    os.environ.pop("CHIRON_SSO_USER_HEADER")
    acc = json.loads(call("GET", "/usage/access.json", as_who("s-admin", "admin"))[1])
    check("[arrives] with sign-on off there is nothing to say", acc.get("signon") == {"on": False, "arrives": False}, acc.get("signon"))
    os.environ["CHIRON_SSO_USER_HEADER"] = "OBLIX_UID"
    status, body = call("GET", "/usage/access.json", as_who("s-dana", "dana"))
    check("[arrives] the access tab's data stays with those who may see everyone's", "signon" not in body and "Only a superuser" in body, body[:100])
except Exception as exc:  # noqa: BLE001
    stopped("arrives", exc)

srv.shutdown()
print()
print("ALL PASS" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
