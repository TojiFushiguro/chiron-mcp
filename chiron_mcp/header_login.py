"""Sign-on by request header, for a Chiron behind a gateway that authenticates people.

A gateway such as an access manager or a Shibboleth service provider signs the person in
and forwards every request with headers that say who they are (OBLIX_UID, REMOTE_USER,
eppn, X-Remote-User and the like). With CHIRON_SSO_USER_HEADER naming that header, the
middleware here logs the person into Django on their first request: the account is
created if it is new, with first name, last name and email from the companion headers,
never staff and never a superuser, and a newcomer gets the access CHIRON_SSO_DEFAULT_ACCESS
says (agg by default) on the datasets CHIRON_SSO_DEFAULT_DATASETS lists (all of them by
default), so that everyone can ask and what they get out depends on their rows, which an
administrator raises in Chiron's admin. With the header unset nothing here runs and
Chiron's own login page is the only way in.

The header is believed as it arrives. So this may stand only behind a gateway that
strips or overwrites the same header in what the client sent, and nothing but that
gateway may reach the web server: /ask/whoami shows a staff account what arrives, and a
bogus header sent from the browser must not show up there. (The PCGC gateway, measured
2026-11-04, overwrites its own Oblix-* headers but passes a visitor's eppn and
X-Remote-User through: only Oblix-Uid may be trusted there.) A request with no header
at all is left as it is, logged in or not: the gateway adds the header to every request
it lets through, so such a request came from inside, where the deploy check and the test
suites make their sessions without any header.

A request that carries the header is that person from start to end. At the start, a session
for someone else is switched. At the end, a login as someone else that a view made on the
way (the password form, the Django admin's own login) is undone before the session is
saved, and the password form is not even run: behind a gateway nobody has a password, and
anyone who knows one (an account with a published demo password, a colleague's) must not
come away holding that account's session. The Ask server, which is reached beside Chiron
with the same cookie, holds to the same rule on its own (chiron_mcp.webapp, Handler._who): it
acts for the Django session, and only when that session is the person the header names.
The reading of the header that both share is in chiron_mcp.gateway.

Settings (read from the environment by deploy/settings_custom.py):

    CHIRON_SSO_USER_HEADER            the header with the username, e.g. OBLIX_UID,
                                      X-Remote-User, eppn; REMOTE_USER means the web
                                      server's own variable
    CHIRON_SSO_FIRST_NAME_HEADER      e.g. OBLIX_FNAME or givenName        (optional)
    CHIRON_SSO_LAST_NAME_HEADER       e.g. OBLIX_LNAME or sn               (optional)
    CHIRON_SSO_DISPLAY_NAME_HEADER    e.g. displayName, split when the two above are
                                      missing                              (optional)
    CHIRON_SSO_EMAIL_HEADER           e.g. OBLIX_EMAIL or mail             (optional)
    CHIRON_SSO_STRIP_DOMAIN           1: abc1de@example.org becomes abc1de
    CHIRON_SSO_DEFAULT_ACCESS         agg (default), deid, phi, or none
    CHIRON_SSO_DEFAULT_DATASETS       comma-separated unique_ids; unset: every dataset
    CHIRON_SSO_LOGOUT_URL             where Chiron's logout sends the browser, so the
                                      gateway's session ends too; unset: the login page

Two things keep the login page from being a dead end behind a gateway. Someone the
gateway has signed in who lands on the login page (a link to it, the UI's Login button
after a failed call, a page that needs a login) is sent on to where they were going: the
page asks for a password they do not have. And signing out works by address
(SignOutMiddleware): Chiron's UI signs a person out by going to an address, from its
Logout button and after an hour without activity, and Django's own logout view has taken
only a form's POST since Django 5.
"""

from __future__ import annotations

import sys

from urllib.parse import urlsplit

from asgiref.sync import sync_to_async
from django.conf import settings
from django.contrib import auth
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import RemoteUserBackend
from django.contrib.auth.middleware import RemoteUserMiddleware
from django.http import HttpResponseRedirect
from django.utils.http import url_has_allowed_host_and_scheme

from chiron_mcp import gateway

LEVELS = ("agg", "deid", "phi")
# Where the project serves Django's own login and logout (django.contrib.auth.urls under
# accounts/), as Django sees the path: the proxy has taken any prefix off by then.
LOGIN_PATH = "/accounts/login"
LOGOUT_PATH = "/accounts/logout"
# The Django admin's own login form (admin.site.urls under admin/). It takes a password too.
ADMIN_LOGIN_PATH = "/admin/login"


def header_key(name: str | None) -> str | None:
    """The request.META key for a header name as written in an HTTP request: X-Remote-User
    is HTTP_X_REMOTE_USER, OBLIX_UID is HTTP_OBLIX_UID. REMOTE_USER and anything already
    spelled HTTP_... are taken as they are."""
    return gateway.meta_key(name)


def setting(name: str, default: str = "") -> str:
    return str(getattr(settings, name, default) or default).strip()


def meta(request, name: str) -> str:
    key = header_key(setting(name))
    return (request.META.get(key) or "").strip() if key else ""


def _path(request) -> str:
    return (request.path_info or "/").rstrip("/") or "/"


def signed_out_landing(request) -> bool:
    """The page a person lands on right after signing out: the login page, told so."""
    return _path(request) == LOGIN_PATH and request.GET.get("signed_out") == "1"


def after_login(request) -> str:
    """Where someone already signed in goes from the login page: the page they were on
    their way to (`next`, when it is on this site and is not the login or logout page
    itself), else the site's front page."""
    home = str(getattr(settings, "LOGIN_REDIRECT_URL", "") or "/")
    target = request.GET.get("next") or ""
    if not target:
        return home
    try:
        host = request.get_host()
    except Exception:  # noqa: BLE001  (a Host this site does not answer to)
        return home
    if not url_has_allowed_host_and_scheme(target, allowed_hosts={host}, require_https=request.is_secure()):
        return home
    path = urlsplit(target).path.rstrip("/")
    return home if path.endswith((LOGIN_PATH, LOGOUT_PATH)) else target


class HeaderLoginMiddleware(RemoteUserMiddleware):
    """Logs in the person the sign-on header names. A request that carries the header
    is always that person: a session logged in as someone else is switched. A request
    without the header is left alone: the gateway sends it on every request it lets
    through, so a request without one came from inside (the deploy check, the test
    suites, a script), whose sessions are made without any header and must keep
    working. Inert when CHIRON_SSO_USER_HEADER is unset."""

    # Keep a session alive when the header is absent (see above).
    force_logout_if_no_header = False

    @property
    def header(self):  # type: ignore[override]
        return header_key(setting("CHIRON_SSO_USER_HEADER")) or "REMOTE_USER"

    def __call__(self, request):
        # Django's own __call__ drops what process_request returns (the redirects away from
        # the login page, below, are such returns) and has nothing at the end of a request.
        # Both ways of serving, one after the other and async, go through the same steps here.
        if self.is_async:
            return self.__acall__(request)
        response = self.process_request(request)
        if response is None:
            response = self.get_response(request)
        self.keep(request)
        return response

    async def __acall__(self, request):
        response = await sync_to_async(self.process_request, thread_sensitive=True)(request)
        if response is None:
            response = await self.get_response(request)
        await sync_to_async(self.keep, thread_sensitive=True)(request)
        return response

    def person(self, request) -> str:
        """The header's value on this request, trimmed; "" when it carries none."""
        return (request.META.get(self.header) or "").strip() if setting("CHIRON_SSO_USER_HEADER") else ""

    def keep(self, request) -> None:
        """The end of a request that carries the header: its session is still the person the
        header names, or nobody's. A view may have signed someone else in on the way (any
        view that takes a password does); that login is undone here, before the session is
        saved and its cookie sent, and the person is put back. Signing out is left alone:
        a session that is nobody's stays nobody's until the next request."""
        value = self.person(request)
        session = getattr(request, "session", None)
        if not value or session is None:
            return
        held = session.get(auth.SESSION_KEY)
        if held is None:
            return
        # read as the sign-on backend reads it, whatever backend the session was made by
        wanted = gateway.username(value, setting("CHIRON_SSO_STRIP_DOMAIN").lower() in gateway.YES)
        try:
            holder = get_user_model()._default_manager.filter(pk=held).first()
        except (ValueError, TypeError):
            holder = None
        if holder is not None and holder.get_username() == wanted:
            return
        auth.logout(request)   # ends the session the view made, in the store too
        user = auth.authenticate(request, remote_user=value)
        if user:
            request.user = user
            auth.login(request, user)
        print(f"sso: {wanted!r} ended a request signed in as "
              f"{holder.get_username() if holder is not None else 'an unknown account'!r}; undone",
              file=sys.stderr, flush=True)

    def process_request(self, request):
        if not setting("CHIRON_SSO_USER_HEADER"):
            return None
        # A blank value is no identity: treat it as a missing header.
        key = self.header
        value = (request.META.get(key) or "").strip()
        if value:
            request.META[key] = value
        else:
            request.META.pop(key, None)
        path = _path(request)
        # Signing out, and the page that says so, are left alone: signing the person in
        # again on those two requests would undo it before they had read the page. Only the
        # page: a form sent to it is a sign-in like any other (below).
        if path == LOGOUT_PATH or (signed_out_landing(request) and request.method in ("GET", "HEAD")):
            return None
        out = super().process_request(request)
        # The login page is no use to someone the gateway has signed in: it asks for a
        # password they do not have. Send them on to where they were going. That goes for
        # the form as well as the page: a password sent with the header is not tried at all,
        # so it signs nobody in and tells nobody whether it was right.
        if value and path == LOGIN_PATH and request.user.is_authenticated:
            return HttpResponseRedirect(after_login(request))
        # The Django admin has a password form of its own. Its page is left alone (it is
        # where the admin sends someone who is not staff, and sending them on from it would
        # go round in a circle); a form sent to it is not run, as above.
        if value and path == ADMIN_LOGIN_PATH and request.method == "POST" and request.user.is_authenticated:
            return HttpResponseRedirect(str(getattr(settings, "LOGIN_REDIRECT_URL", "") or "/"))
        return out


class SignOutMiddleware:
    """Signing out by address: a GET of the logout address ends the Chiron session and
    goes to LOGOUT_REDIRECT_URL. Chiron's UI signs a person out by going to an address
    (its Logout button, and after an hour without activity); Django's own logout view
    answers "method not allowed" to that since Django 5. Only from this site's own pages
    or an address typed in: the browser says where a request came from, and a page on
    another site cannot sign someone out this way. Runs with or without header sign-on."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method in ("GET", "HEAD") and _path(request) == LOGOUT_PATH:
            came_from = (request.META.get("HTTP_SEC_FETCH_SITE") or "").strip().lower()
            if came_from in ("", "same-origin", "none"):
                auth.logout(request)
            return HttpResponseRedirect(str(getattr(settings, "LOGOUT_REDIRECT_URL", "") or "/"))
        return self.get_response(request)


class HeaderLoginBackend(RemoteUserBackend):
    """Creates the account on first sight, fills its names, and grants the default access."""

    create_unknown_user = True

    def authenticate(self, request, remote_user=None):
        if not remote_user or not self.clean_username(remote_user):
            return None  # never an account with an empty name
        return super().authenticate(request, remote_user=remote_user)

    def clean_username(self, username):
        return gateway.username(username, setting("CHIRON_SSO_STRIP_DOMAIN").lower() in gateway.YES)

    def configure_user(self, request, user, created=True):
        changed = False
        if created:
            user.is_staff = False
            user.is_superuser = False
            user.set_unusable_password()
            changed = True
        first = meta(request, "CHIRON_SSO_FIRST_NAME_HEADER")
        last = meta(request, "CHIRON_SSO_LAST_NAME_HEADER")
        if not (first or last):
            display = meta(request, "CHIRON_SSO_DISPLAY_NAME_HEADER")
            if display:
                first, _, last = display.partition(" ")
        email = meta(request, "CHIRON_SSO_EMAIL_HEADER")
        # Fill what is empty; never overwrite a name or address someone set by hand.
        if first and not user.first_name:
            user.first_name, changed = first[:150], True
        if last and not user.last_name:
            user.last_name, changed = last[:150], True
        if email and not user.email:
            user.email, changed = email[:254], True
        if changed:
            user.save()
        if created:
            granted = grant_default_access(user)
            print(f"sso: created {user.username!r}" + (f", {granted}" if granted else ", no dataset access"),
                  file=sys.stderr, flush=True)
        return user


def grant_default_access(user) -> str:
    """The rows CHIRON_SSO_DEFAULT_ACCESS and CHIRON_SSO_DEFAULT_DATASETS ask for, made
    deliberately here and nowhere else; what was granted, in words."""
    level = setting("CHIRON_SSO_DEFAULT_ACCESS", "agg").lower()
    if level in ("", "none", "off", "0"):
        return ""
    if level not in LEVELS:
        print(f"sso: CHIRON_SSO_DEFAULT_ACCESS={level!r} is not one of {LEVELS}; granting nothing",
              file=sys.stderr, flush=True)
        return ""
    try:
        from chiron import models
    except Exception:  # noqa: BLE001  (no Chiron in this Django: nothing to grant)
        return ""
    wanted = [x.strip() for x in setting("CHIRON_SSO_DEFAULT_DATASETS").split(",") if x.strip()]
    datasets = models.Dataset.objects.all().order_by("unique_id")
    if wanted:
        datasets = datasets.filter(unique_id__in=wanted)
    made = []
    for ds in datasets:
        if models.ChironUser.objects.filter(user=user, dataset=ds).exists():
            continue
        cu = models.ChironUser(user=user, dataset=ds, access_level=level,
                               can_view_workspace=True, can_view_subject_details=False)
        cu.save()
        for default in models.DefaultPermissionGroup.objects.filter(dataset=ds):
            cu.permission_groups.add(default.permission_group)
        made.append(ds.unique_id)
    return f"{level} on {', '.join(made)}" if made else ""
