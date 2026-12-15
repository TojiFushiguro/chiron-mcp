"""The deployment's login page and signing out, through Chiron's own project: its URLs, its
templates and the middleware list deploy/settings_custom.py builds, as the Docker image
runs them. Behind a sign-on gateway the login page must never be a dead end (it asks for
a password nobody there has), and the Chiron UI's Logout button and idle timer, which go
to an address, must end the session and say so.

Offline: Chiron's bundled project with the deployment's settings over a private, empty
metadata database (made here, in a temporary folder). No warehouse, no server, no model.

    .venv/bin/python tests/login_page.py

Exit code 0 means every check held.
"""

import os
import pathlib
import shutil
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
CHIRON = ROOT / "vendor" / "is4r-chiron"
work = pathlib.Path(tempfile.mkdtemp(prefix="login-page-"))

# The image copies deploy/settings_custom.py over the project's own; do the same in a copy.
shutil.copytree(CHIRON / "test_project" / "project", work / "project", ignore=shutil.ignore_patterns("__pycache__"))
shutil.copy(ROOT / "deploy" / "settings_custom.py", work / "project" / "settings_custom.py")
for p in (str(ROOT), str(CHIRON / "test_project"), str(CHIRON), str(work)):
    sys.path.insert(0, p)

MODE = sys.argv[1] if len(sys.argv) > 1 else "both"
if MODE == "both":
    import subprocess

    bad = 0
    for mode in ("sso", "demo"):
        bad |= subprocess.run([sys.executable, __file__, mode]).returncode
    shutil.rmtree(work, ignore_errors=True)
    raise SystemExit(bad)

os.environ.update({
    "DJANGO_SETTINGS_MODULE": "project.settings",
    "DJANGO_SECRET_KEY": "test-only",
    "CHIRON_MCP_METADATA_DB": "postgresql://unused:unused@localhost:1/unused",   # replaced below, before Django starts
    "CHIRON_MCP_WAREHOUSE_URL": "sqlite://",
    "CHIRON_PUBLIC_URL": "https://chiron.example.org/app/chiron",
    "CHIRON_BASE_PATH": "/app/chiron",
    "CHIRON_SSO_USER_HEADER": "X-Remote-User" if MODE == "sso" else "",
    "CHIRON_SSO_DEFAULT_ACCESS": "none",
})

import django  # noqa: E402
from django.conf import settings  # noqa: E402

settings.DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": str(work / "meta.sqlite3")}}
settings.ALLOWED_HOSTS = ["chiron.example.org", "testserver"]
settings.TEMPLATES[0]["DIRS"] = [str(ROOT / "deploy" / "templates")] + [d for d in settings.TEMPLATES[0]["DIRS"] if d != "/app/deploy/templates"]
django.setup()

from django.contrib.auth import get_user_model  # noqa: E402
from django.core.management import call_command  # noqa: E402
from django.test import Client  # noqa: E402

call_command("migrate", verbosity=0)
User = get_user_model()
fails: list[str] = []


def check(label: str, cond: bool, detail="") -> None:
    print(f"{'PASS' if cond else 'FAIL'}  [{MODE}] {label}  {str(detail)[:200]}")
    if not cond:
        fails.append(label)


def client(**extra):
    # the proxy strips the prefix before Django sees a request, and names the public host
    return Client(HTTP_HOST="chiron.example.org", HTTP_X_FORWARDED_PROTO="https", **extra)


LOGIN, LOGOUT, HOME = "/accounts/login/", "/accounts/logout/", "/app/chiron/"
mw = list(settings.MIDDLEWARE)
auth_at = mw.index("django.contrib.auth.middleware.AuthenticationMiddleware")
check("signing out by address runs after Django's authentication", "chiron_mcp.header_login.SignOutMiddleware" in mw
      and mw.index("chiron_mcp.header_login.SignOutMiddleware") > auth_at, mw[auth_at:auth_at + 3])
check("the pages people land on carry the site's prefix",
      (settings.LOGIN_URL, settings.LOGIN_REDIRECT_URL, settings.LOGOUT_REDIRECT_URL)
      == ("/app/chiron/accounts/login/", HOME, "/app/chiron/accounts/login/?signed_out=1"),
      (settings.LOGIN_URL, settings.LOGIN_REDIRECT_URL, settings.LOGOUT_REDIRECT_URL))

if MODE == "sso":
    check("the header login comes between the two", mw.index("chiron_mcp.header_login.HeaderLoginMiddleware") == auth_at + 1
          and mw.index("chiron_mcp.header_login.SignOutMiddleware") == auth_at + 2, mw[auth_at:auth_at + 3])
    who = {"HTTP_X_REMOTE_USER": "pat.person@example.org"}

    # someone the gateway signed in
    c = client(**who)
    r = c.get(LOGIN)
    check("signed in by the gateway, the login page sends the person to the site", r.status_code == 302 and r["Location"] == HOME, (r.status_code, r.get("Location")))
    r = c.get(LOGIN, {"next": "/app/chiron/backend/etl_logs"})
    check("or on to the page they were going to", r.status_code == 302 and r["Location"] == "/app/chiron/backend/etl_logs", r.get("Location"))
    r = c.get(LOGIN, {"next": "https://elsewhere.example/"})
    check("never to another site", r["Location"] == HOME, r.get("Location"))
    check("their account was made, with no rights", User.objects.filter(username="pat.person@example.org", is_staff=False, is_superuser=False).count() == 1)

    # signing out: the UI's Logout button and its idle timer go to this address
    r = c.get(LOGOUT, HTTP_SEC_FETCH_SITE="same-origin")
    check("signing out by address goes to the page that says so", r.status_code == 302 and r["Location"] == "/app/chiron/accounts/login/?signed_out=1", (r.status_code, r.get("Location")))
    r = c.get(LOGIN, {"signed_out": "1"})
    page = r.content.decode()
    check("which says the person is signed out, and why", r.status_code == 200 and "You are signed out of Chiron" in page and "an hour without activity" in page)
    check("offers the way back in, with the site's prefix", f'href="{HOME}"' in page and "Open Chiron" in page)
    check("keeps the password form out of the way, for the administrator and test accounts",
          '<details class="mt-5">' in page and 'name="password"' in page)
    check("shows no one-click demo logins", "demo1234" not in page and "Login as" not in page)
    check("and did not sign the person in again on the way", "_auth_user_id" not in c.session)
    r = c.get("/api/v2/auth/")
    check("opening the site again signs them in", "_auth_user_id" in c.session, r.status_code)

    # from inside: no header
    inside = client()
    r = inside.get(LOGIN)
    page = r.content.decode()
    check("a request from inside gets the page, which says how this site signs people in",
          r.status_code == 200 and "There is no password" in page and "Open Chiron" in page, r.status_code)
    r = inside.post(LOGIN, {"username": "nobody", "password": "wrong"})
    page = r.content.decode()
    check("a wrong password says so, with the form open", r.status_code == 200 and "did not match" in page and "<details" in page and " open>" in page)
    User.objects.create_superuser("admin", password="a-real-password")
    r = inside.post(LOGIN, {"username": "admin", "password": "a-real-password"})
    check("the administrator's password still signs in from inside", r.status_code == 302 and r["Location"] == HOME, (r.status_code, r.get("Location")))
    r = inside.get(LOGOUT)
    check("and signs out by address too", r.status_code == 302 and "_auth_user_id" not in inside.session)

    # a page on another site cannot sign someone out
    c2 = client(**who)
    c2.get("/api/v2/auth/")
    key = c2.session.session_key
    c2.get(LOGOUT, HTTP_SEC_FETCH_SITE="cross-site")
    from django.contrib.sessions.models import Session

    check("a page on another site cannot sign someone out", Session.objects.filter(session_key=key).exists())
else:
    check("without header sign-on there is no header login", "chiron_mcp.header_login.HeaderLoginMiddleware" not in mw)
    c = client(HTTP_X_REMOTE_USER="pat.person@example.org")
    r = c.get(LOGIN)
    page = r.content.decode()
    check("the login page is the demo's: its two limited one-click accounts and the password form",
          r.status_code == 200 and "Login as standard user with deidentified data access" in page and 'name="password"' in page
          and "Login as Administrator" not in page, r.status_code)
    check("a sign-on header is ignored", not User.objects.filter(username="pat.person@example.org").exists())
    User.objects.create_user("demouser", password="demo1234")
    r = c.post(LOGIN, {"username": "demouser", "password": "demo1234"})
    check("a demo account signs in and lands on the site", r.status_code == 302 and r["Location"] == HOME, (r.status_code, r.get("Location")))
    r = c.get(LOGOUT)
    check("the UI's Logout address signs out", r.status_code == 302 and r["Location"] == "/app/chiron/accounts/login/?signed_out=1"
          and "_auth_user_id" not in c.session, (r.status_code, r.get("Location")))
    r = c.get(LOGIN, {"signed_out": "1"})
    check("and the login page says so", r.status_code == 200 and "You are signed out." in r.content.decode())

print()
print(f"[{MODE}] ALL PASS" if not fails else f"[{MODE}] {len(fails)} FAILED: {fails}")
raise SystemExit(1 if fails else 0)
