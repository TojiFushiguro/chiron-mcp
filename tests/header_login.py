"""Sign-on by request header (chiron_mcp/header_login.py): the person a gateway names in
a header is logged into Django, created on first sight with names and email and no
rights, kept in step with the header, and left alone when the setting is off. The login
page is never a dead end for someone the gateway signed in, and signing out by address
works (the UI's Logout button and its idle timer).

A request that carries the header is that person from start to end: a login as another
account that a view makes on the way (anything that takes a password) is undone before the
session is saved, and the password form is not run at all.

Offline: a throwaway Django with auth and sessions in a temporary file, no Chiron, no server.

    .venv/bin/python tests/header_login.py

Exit code 0 means every check held.
"""

import atexit
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

# a file, not memory: the async checks below reach the database from another thread
_work = tempfile.mkdtemp(prefix="header-login-")
atexit.register(shutil.rmtree, _work, ignore_errors=True)

import django  # noqa: E402
from django.conf import settings  # noqa: E402

settings.configure(
    SECRET_KEY="test-only",
    INSTALLED_APPS=["django.contrib.auth", "django.contrib.contenttypes", "django.contrib.sessions"],
    DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": os.path.join(_work, "db.sqlite3")}},
    MIDDLEWARE=[
        "django.contrib.sessions.middleware.SessionMiddleware",
        "django.contrib.auth.middleware.AuthenticationMiddleware",
        "chiron_mcp.header_login.HeaderLoginMiddleware",
    ],
    AUTHENTICATION_BACKENDS=[
        "chiron_mcp.header_login.HeaderLoginBackend",
        "django.contrib.auth.backends.ModelBackend",
    ],
    CHIRON_SSO_USER_HEADER="OBLIX_UID",
    CHIRON_SSO_FIRST_NAME_HEADER="OBLIX_FNAME",
    CHIRON_SSO_LAST_NAME_HEADER="OBLIX_LNAME",
    CHIRON_SSO_DISPLAY_NAME_HEADER="displayName",
    CHIRON_SSO_EMAIL_HEADER="OBLIX_EMAIL",
    CHIRON_SSO_STRIP_DOMAIN="",
    CHIRON_SSO_DEFAULT_ACCESS="agg",
    ALLOWED_HOSTS=["testserver"],
    LOGIN_REDIRECT_URL="/app/chiron/",
    LOGOUT_REDIRECT_URL="/app/chiron/accounts/login/?signed_out=1",
    USE_TZ=True,
)
django.setup()

from django.contrib.auth import get_user_model  # noqa: E402
from django.contrib.auth.middleware import AuthenticationMiddleware  # noqa: E402
from django.contrib.sessions.middleware import SessionMiddleware  # noqa: E402
from django.core.management import call_command  # noqa: E402
from django.test import RequestFactory  # noqa: E402

from chiron_mcp import header_login as H  # noqa: E402

call_command("migrate", verbosity=0, run_syncdb=True)
User = get_user_model()
fails: list[str] = []


def check(label: str, cond: bool, detail: str = "") -> None:
    print(f"{'PASS' if cond else 'FAIL'}  {label}  {str(detail)[:200]}")
    if not cond:
        fails.append(label)


def request(headers: dict | None = None, session_key: str | None = None):
    """A request through the three middlewares, as Django would run them."""
    meta = {f"HTTP_{k.upper().replace('-', '_')}": v for k, v in (headers or {}).items()}
    req = RequestFactory().get("/", **meta)
    if session_key:
        req.COOKIES[settings.SESSION_COOKIE_NAME] = session_key
    noop = lambda r: None  # noqa: E731
    SessionMiddleware(noop).process_request(req)
    AuthenticationMiddleware(noop).process_request(req)
    H.HeaderLoginMiddleware(noop).process_request(req)
    req.session.save()
    return req


# --- header names -------------------------------------------------------------------
check("an HTTP header name becomes its META key",
      H.header_key("X-Remote-User") == "HTTP_X_REMOTE_USER" and H.header_key("OBLIX_UID") == "HTTP_OBLIX_UID"
      and H.header_key("eppn") == "HTTP_EPPN")
check("REMOTE_USER and HTTP_... are taken as they are",
      H.header_key("REMOTE_USER") == "REMOTE_USER" and H.header_key("HTTP_EPPN") == "HTTP_EPPN"
      and H.header_key("") is None)

# --- first sight ----------------------------------------------------------------------
req = request({"OBLIX_UID": "ABC1DE", "OBLIX_FNAME": "Ada", "OBLIX_LNAME": "Lovelace",
               "OBLIX_EMAIL": "ada@example.org"})
u = req.user
check("the person in the header is logged in, username lower-cased",
      u.is_authenticated and u.username == "abc1de", getattr(u, "username", None))
check("names and email come from the companion headers",
      u.first_name == "Ada" and u.last_name == "Lovelace" and u.email == "ada@example.org", (u.first_name, u.last_name, u.email))
check("never staff, never superuser, no usable password",
      not u.is_staff and not u.is_superuser and not u.has_usable_password())
check("one account", User.objects.filter(username="abc1de").count() == 1)
key = req.session.session_key

# --- again, with other names: the account is reused and its names kept --------------
req = request({"OBLIX_UID": "abc1de", "OBLIX_FNAME": "Someone", "OBLIX_LNAME": "Else"}, key)
check("the same person again is the same account, names left alone",
      req.user.username == "abc1de" and req.user.first_name == "Ada" and User.objects.count() == 1,
      (req.user.first_name, User.objects.count()))

# --- no header: a request from inside (a check, a suite); the session is left alone --
req = request({}, key)
check("a request without the header keeps the session's login", req.user.is_authenticated
      and req.user.username == "abc1de")
req = request({})
check("a request without the header and without a session is nobody", not req.user.is_authenticated)

# --- a different person on the same browser session ---------------------------------
req = request({"OBLIX_UID": "zzz9", "displayName": "Grace Hopper"}, key)
check("another header on the same session switches the login",
      req.user.is_authenticated and req.user.username == "zzz9", getattr(req.user, "username", None))
check("a display name is split when there are no first and last name headers",
      req.user.first_name == "Grace" and req.user.last_name == "Hopper", (req.user.first_name, req.user.last_name))

# --- domain stripping ------------------------------------------------------------------
settings.CHIRON_SSO_STRIP_DOMAIN = "1"
req = request({"OBLIX_UID": "Jane.Doe@Example.org"})
check("with CHIRON_SSO_STRIP_DOMAIN the domain is dropped from the username",
      req.user.username == "jane.doe", getattr(req.user, "username", None))
settings.CHIRON_SSO_STRIP_DOMAIN = ""
req = request({"OBLIX_UID": "Jane.Doe@Example.org"})
check("without it the whole value is the username, lower-cased",
      req.user.username == "jane.doe@example.org", getattr(req.user, "username", None))

# --- a blank value, and the switch off --------------------------------------------------
req = request({"OBLIX_UID": "   "})
check("a blank header logs nobody in", not req.user.is_authenticated)
settings.CHIRON_SSO_USER_HEADER = ""
n = User.objects.count()
req = request({"OBLIX_UID": "newperson"})
check("with the setting off the header is ignored and no account is made",
      not req.user.is_authenticated and User.objects.count() == n)
settings.CHIRON_SSO_USER_HEADER = "OBLIX_UID"

# --- default access without Chiron: nothing to grant, nothing breaks ------------------
check("without Chiron's models the default access step grants nothing and says so",
      H.grant_default_access(User.objects.get(username="abc1de")) == "")
settings.CHIRON_SSO_DEFAULT_ACCESS = "none"
check("CHIRON_SSO_DEFAULT_ACCESS=none grants nothing", H.grant_default_access(User.objects.get(username="abc1de")) == "")

settings.CHIRON_SSO_DEFAULT_ACCESS = "agg"


# --- the login page, and signing out ---------------------------------------------------
def visit(path: str, headers: dict | None = None, session_key: str | None = None, method: str = "GET",
          view=None, serving: str = "sync"):
    """One request through the middlewares in the deployment's order: session, Django's
    authentication, the header login, signing out by address, then `view` (what the page at
    that address does; nothing unless given). Returns the request and the response a
    middleware gave, if one did (None: the request went on to the view). `serving`: "sync"
    as gunicorn runs Django, or "async"."""
    meta = {f"HTTP_{k.upper().replace('-', '_')}": v for k, v in (headers or {}).items()}
    req = getattr(RequestFactory(), method.lower())(path, **meta)
    if session_key:
        req.COOKIES[settings.SESSION_COOKIE_NAME] = session_key
    noop = lambda r: None  # noqa: E731
    ran = view or noop
    SessionMiddleware(noop).process_request(req)
    AuthenticationMiddleware(noop).process_request(req)
    # called the way Django calls them (not process_request by hand: Django's remote-user
    # middleware drops what that returns unless the subclass says otherwise)
    if serving == "async":
        import asyncio

        from asgiref.sync import sync_to_async

        async def inner(r):
            return await sync_to_async(lambda: H.SignOutMiddleware(ran)(r), thread_sensitive=True)()

        async def whole():
            resp = await H.HeaderLoginMiddleware(inner)(req)
            await sync_to_async(save, thread_sensitive=True)()
            return resp

        def save():
            if req.session.modified and not req.session.is_empty():
                req.session.save()

        return req, asyncio.run(whole())
    resp = H.HeaderLoginMiddleware(lambda r: H.SignOutMiddleware(ran)(r))(req)
    if req.session.modified and not req.session.is_empty():   # as Django's session middleware saves
        req.session.save()
    return req, resp


def where(resp):
    return resp["Location"] if resp is not None and resp.status_code in (301, 302) else None


who = {"OBLIX_UID": "abc1de"}
req, resp = visit("/accounts/login/", who)
check("someone the gateway signed in who opens the login page is sent to the site's front page",
      where(resp) == "/app/chiron/" and req.user.is_authenticated, where(resp))
req, resp = visit("/accounts/login/?next=/app/chiron/backend/etl_logs", who)
check("or on to the page they were going to", where(resp) == "/app/chiron/backend/etl_logs", where(resp))
for bad in ("https://elsewhere.example/steal", "//elsewhere.example/x", "/app/chiron/accounts/login/", "/app/chiron/accounts/logout/"):
    req, resp = visit("/accounts/login/?next=" + bad, who)
    check(f"never to another site, nor back to the login or logout page ({bad})", where(resp) == "/app/chiron/", where(resp))
reached = []
req, resp = visit("/accounts/login/", who, method="POST", view=lambda r: reached.append(r.path))
check("a form sent to the login page by someone the gateway signed in is not run: no password is tried, they are sent on",
      where(resp) == "/app/chiron/" and not reached and req.user.username == "abc1de", (where(resp), reached))
req, resp = visit("/accounts/login/", method="POST", view=lambda r: reached.append(r.path))
check("from inside, with no header, the form still reaches the view (administrator, test accounts)",
      resp is None and reached == ["/accounts/login/"], reached)
req, resp = visit("/accounts/login/")
check("a request from inside, with no header, gets the login page as before", resp is None and not req.user.is_authenticated)
req, resp = visit("/api/v2/auth/", who)
check("every other page is untouched: signed in, no redirect", resp is None and req.user.username == "abc1de")

req, _ = visit("/api/v2/auth/", who)
key = req.session.session_key
req, resp = visit("/accounts/logout/", who, key, method="GET")
check("signing out by address ends the Chiron session and goes to the page that says so",
      where(resp) == "/app/chiron/accounts/login/?signed_out=1" and not req.user.is_authenticated, (where(resp), req.user.is_authenticated))
req, _ = visit("/api/v2/auth/", session_key=key)
check("the old session no longer signs anyone in", not req.user.is_authenticated)
req, resp = visit("/accounts/login/?signed_out=1", who)
check("the page that says so does not sign the person in again, and stays put",
      resp is None and not req.user.is_authenticated, (resp, req.user.is_authenticated))
req, resp = visit("/api/v2/auth/", who)
check("opening the site again does", req.user.is_authenticated and req.user.username == "abc1de")

req, _ = visit("/api/v2/auth/", who)
key = req.session.session_key
req, resp = visit("/accounts/logout/", {"Sec-Fetch-Site": "cross-site"}, key)
check("a page on another site cannot sign someone out", where(resp) is not None and req.user.is_authenticated)
req, resp = visit("/accounts/logout/", {"Sec-Fetch-Site": "same-site"}, key)
check("nor one on a neighbouring address", req.user.is_authenticated)
req, resp = visit("/accounts/logout", {"Sec-Fetch-Site": "same-origin"}, key)
check("the site's own page can, with or without the last slash", not req.user.is_authenticated and where(resp) is not None)
req, resp = visit("/accounts/logout/", who, method="POST")
check("a form's logout still reaches Django's own view", resp is None)

# --- a request that carries the header ends as that person too -----------------------------
from django.contrib.auth import SESSION_KEY, login as _login, logout as _logout  # noqa: E402
from django.contrib.sessions.models import Session  # noqa: E402

admin = User.objects.create_user("admin", password="x", is_staff=True, is_superuser=True)
pat = User.objects.get(username="abc1de")
MADE: list = []


def signs_in(account):
    """What any page that takes a password does when the password is right."""
    def view(r):
        _login(r, account, backend="django.contrib.auth.backends.ModelBackend")
        r.session.save()                     # as the session middleware would, were this the end
        MADE.append(r.session.session_key)
    return view


def holder(req):
    uid = req.session.get(SESSION_KEY)
    return User.objects.get(pk=uid).username if uid else None


def stored(key) -> str | None:
    """Who a session id in the store signs in, as any reader of the cookie would find."""
    row = Session.objects.filter(session_key=key).first()
    uid = row.get_decoded().get(SESSION_KEY) if row else None
    return User.objects.get(pk=uid).username if uid else None


for serving in ("sync", "async"):
    tag = f"[{serving}] "
    for path in ("/admin/login/", "/accounts/login/?signed_out=1", "/any/page/that/takes/a/password"):
        MADE.clear()
        req, _ = visit("/api/v2/auth/", who, serving=serving)
        before = req.session.session_key
        req, resp = visit(path, who, before, method="POST", view=signs_in(admin), serving=serving)
        after = req.session.session_key
        ok = holder(req) == "abc1de" and req.user.username == "abc1de" and stored(after) == "abc1de"
        if MADE:   # the page did sign the other account in: that session must be gone, not just unused
            ok = ok and stored(MADE[0]) is None and after != MADE[0]
        check(tag + f"a login as another account made on the way is undone before the session is saved ({path.split('?')[0]})",
              ok, (holder(req), stored(after), [stored(k) for k in MADE]))
    MADE.clear()
    req, resp = visit("/admin/login/", who, method="POST", view=signs_in(admin), serving=serving)
    check(tag + "the same on a first request, with no session yet",
          holder(req) == "abc1de" and stored(req.session.session_key) == "abc1de" and all(stored(k) is None for k in MADE),
          (holder(req), [stored(k) for k in MADE]))
    req, _ = visit("/api/v2/auth/", who, serving=serving)
    key = req.session.session_key
    req, resp = visit("/some/page", who, key, view=lambda r: _logout(r), serving=serving)
    check(tag + "a page that signs the person out leaves them signed out for that request",
          holder(req) is None and not req.user.is_authenticated and stored(key) is None, holder(req))
    req, _ = visit("/api/v2/auth/", who, serving=serving)
    key = req.session.session_key
    req, resp = visit("/some/page", who, key, view=signs_in(pat), serving=serving)
    check(tag + "a login as the same person is left as it is", holder(req) == "abc1de" and req.user.username == "abc1de", holder(req))
    MADE.clear()
    req, resp = visit("/admin/login/", method="POST", view=signs_in(admin), serving=serving)
    check(tag + "from inside, with no header, a login stands (the administrator, the deploy check)",
          holder(req) == "admin" and stored(req.session.session_key) == "admin", holder(req))
    inside_key = req.session.session_key
    req, _ = visit("/api/v2/auth/", who, inside_key, serving=serving)
    check(tag + "and that session, sent through the gateway, becomes the person the gateway names",
          holder(req) == "abc1de" and stored(inside_key) is None, (holder(req), stored(inside_key)))
    req, resp = visit("/accounts/login/?signed_out=1", who, method="POST", view=lambda r: reached.append("form"), serving=serving)
    check(tag + "the form on the page that says 'you are signed out' is not run either: it signs the person back in as themselves",
          where(resp) == "/app/chiron/" and "form" not in reached and holder(req) == "abc1de", (where(resp), holder(req)))
    # nothing to undo: the session is left exactly as it was (a new one on every request would
    # sign the person out of every other tab, and break every form's token)
    req, _ = visit("/api/v2/auth/", who, serving=serving)
    key = req.session.session_key
    kept = []
    for value in ("abc1de", "ABC1DE", "  Abc1De "):
        req, _ = visit("/some/page", {"OBLIX_UID": value}, key, serving=serving)
        kept.append(req.session.session_key == key and stored(key) == "abc1de")
    check(tag + "an ordinary request keeps its session, however the header spells the person", all(kept), kept)
    # the header spelled another way is still the same person; a blank one is nobody new
    for spelled in ("ABC1DE", "  abc1de  ", "Abc1De"):
        req, _ = visit("/api/v2/auth/", who, serving=serving)
        key = req.session.session_key
        req, resp = visit("/some/page", {"OBLIX_UID": spelled}, key, view=signs_in(admin), serving=serving)
        check(tag + f"whatever the case or spaces of the header's value ({spelled!r})", holder(req) == "abc1de", holder(req))

from chiron_mcp import gateway as G  # noqa: E402

backend = H.HeaderLoginBackend()
table = ["abc1de", " ABC1DE ", "Pat.Person@Example.org", "a@b@c", "", None, "  ", "x\ty", "ÅSA@example.org"]
for strip in ("", "1"):
    settings.CHIRON_SSO_STRIP_DOMAIN = strip
    same = [v for v in table if backend.clean_username(v) != G.username(v, bool(strip))]
    check(f"the sign-on backend and the Ask server read a header's value by one rule (strip domain {strip or 'off'})", not same, same)
settings.CHIRON_SSO_STRIP_DOMAIN = ""
check("and name the header by one rule", all(H.header_key(n) == G.meta_key(n) for n in ("OBLIX_UID", "Oblix-Uid", "X-Remote-User", "REMOTE_USER", "HTTP_EPPN", "", None)))

# A header's name reaches Django with - and _ made one (Oblix-Uid and Oblix_Uid are both
# HTTP_OBLIX_UID). A gateway overwrites the spelling it knows; a visitor could send the
# other. The server that runs Django must not hand that second spelling on.
entry = (ROOT / "deploy" / "entrypoint-chiron.sh").read_text()
check("the deployment does not tell its web server to pass look-alike header names on", "header-map" not in entry and "header_map" not in entry)
try:
    import gunicorn
    import gunicorn.config

    default = getattr(getattr(gunicorn.config, "HeaderMap", None), "default", None)
    check("the web server that runs Django drops a header whose name only differs by _ for -",
          gunicorn.version_info >= (22, 0) and default == "drop", (gunicorn.__version__, default))
except ImportError:
    print("NOTE  gunicorn is not installed here: how it treats look-alike header names is checked where it is (the server image)")

settings.CHIRON_SSO_USER_HEADER = ""
req, resp = visit("/accounts/login/", who)
check("with header sign-on off the login page is the login page", resp is None and not req.user.is_authenticated)
req, resp = visit("/accounts/login/", who, method="POST", view=signs_in(admin))
check("and its form signs in whoever's password it was: nothing is undone, the header means nothing",
      resp is None and holder(req) == "admin", (resp, holder(req)))

req, _ = visit("/")
req.user = admin
_login(req, admin, backend="django.contrib.auth.backends.ModelBackend")
req.session.save()
key = req.session.session_key
req, resp = visit("/accounts/logout/", session_key=key)
check("and signing out by address works there too (the demo's own accounts)",
      not req.user.is_authenticated and where(resp) == "/app/chiron/accounts/login/?signed_out=1", where(resp))
settings.CHIRON_SSO_USER_HEADER = "OBLIX_UID"

print()
print("ALL PASS" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
