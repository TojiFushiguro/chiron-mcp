"""Identity resolution and the permission gates Chiron only enforces at HTTP.

WHY THIS MODULE EXISTS
----------------------
This server calls Chiron's Python directly rather than going through its REST
API, because the API physically cannot execute a caller-supplied cohort_def:
`QueryToolsViewSet._get_cohort_def` (chiron/api/viewsets/query_tools.py:204-214)
discards it and returns the caller's active snapshot.

The cost of skipping HTTP is that three permission classes never run, because
they are DRF classes invoked by the viewsets and by nothing else:

  * SubjectLevelAccess          chiron/api/permissions.py:64-79
  * CanViewWorkspacePermission  chiron/api_v2/permissions.py:37-45
  * AnalysisViewOn              chiron/api/permissions.py:55-62

So they are re-implemented here and every tool calls `resolve()` first.

Note that `Concept.user_can_view_concept_stats` is NOT a substitute for
SubjectLevelAccess: it explicitly *allows* agg users for non-PHI concepts
(chiron/models/data_definition_models.py:1114-1120).  The agg block is the DRF
class, and only the DRF class.
"""

from __future__ import annotations

import contextlib
import threading
from dataclasses import dataclass

from chiron_mcp.config import ACCESS_ORDER, AGG, CONFIG, DEID, PHI


class AccessError(Exception):
    """Raised instead of returning data.  The message is shown to the model."""


@dataclass
class Identity:
    """One resolved (Django user, Dataset) pair and its Chiron access rights."""

    dataset: object  # chiron.models.Dataset
    # chiron.models.ChironUser, as handed to Chiron's own code. When the ceiling is below
    # the row's level this in-memory copy carries the ceiling (see _capped), so Chiron's
    # per-variable rules run at the level `access_level` states.
    chironuser: object
    access_level: str
    can_view_workspace: bool
    can_view_subject_details: bool
    row_access_level: str = ""  # what the row in Chiron says, before the ceiling

    @property
    def dataset_id(self) -> str:
        return self.dataset.unique_id


def bound_username() -> str:
    """Who a tool call acts as when nobody passes a username.

    Normally CHIRON_MCP_USERNAME.  On the HTTP endpoint with OAuth it is the Chiron user
    who logged in to obtain the request's access token, and there is no fallback: a call
    that somehow arrives without a token is refused rather than quietly served as a
    configured service account.
    """
    if not CONFIG.oauth:
        return CONFIG.username

    from mcp.server.auth.middleware.auth_context import get_access_token

    token = get_access_token()
    if token is None or not token.subject:
        raise AccessError(
            "This request carries no authenticated Chiron user. The HTTP endpoint "
            "requires an OAuth login; reconnect the MCP client and sign in."
        )
    return token.subject


def session_username(cookie_header: str | None) -> str | None:
    """The Django user behind a browser's Chiron session cookie, if any.

    Chiron, the Ask server and the MCP HTTP endpoint are reached on the same host, and
    cookies ignore the port, so the browser sends Chiron's `sessionid` to all of them.
    Resolving it lets a request act as the person who is logged in to Chiron.
    """
    if not cookie_header:
        return None
    from http.cookies import SimpleCookie

    jar = SimpleCookie()
    try:
        jar.load(cookie_header)
    except Exception:  # noqa: BLE001
        return None
    try:
        from chiron_mcp.bootstrap import ensure_django

        ensure_django()
        from importlib import import_module

        from django.conf import settings
        from django.contrib.auth import HASH_SESSION_KEY, SESSION_KEY, get_user_model
        from django.utils.crypto import constant_time_compare

        # The deployment's own cookie name and session backend (a Chiron may rename the
        # cookie, or keep sessions in a cache instead of the database).
        name = getattr(settings, "SESSION_COOKIE_NAME", "sessionid")
        if name not in jar:
            return None
        store = import_module(settings.SESSION_ENGINE).SessionStore(session_key=jar[name].value)
        data = store.load()  # {} for an unknown or expired session; never creates one
        uid = data.get(SESSION_KEY)
        if not uid:
            return None
        user = get_user_model().objects.filter(pk=uid, is_active=True).first()
        if user is None:
            return None
        # As Django's own get_user(): a session made before a password change is void.
        given = data.get(HASH_SESSION_KEY, "")
        if given and not constant_time_compare(given, user.get_session_auth_hash()):
            fallbacks = getattr(user, "get_session_auth_fallback_hash", lambda: ())()
            if not any(constant_time_compare(given, h) for h in fallbacks):
                return None
        return user.username
    except Exception:  # noqa: BLE001
        return None


def _django_user(username: str | None = None, allow_superuser: bool = False):
    """The Django user this server acts as.

    `username` overrides the bound identity.  It is never exposed to the model: the
    callers that pass it are the Ask web server, which acts as the person whose browser
    session it received (see chiron_mcp.webapp), and the OAuth login page.
    """
    from django.contrib.auth import get_user_model

    if username is None and CONFIG.oauth:
        # The name comes from a real login by that person, the same situation the Ask
        # server relaxes the superuser refusal for: the refusal exists to stop a
        # *service* being configured as a superuser, and a person who is one already
        # has that access in Chiron's own UI.  The access ceiling still applies.
        allow_superuser = True
    name = username or bound_username()
    User = get_user_model()
    user = User.objects.filter(username=name).first()
    if not user:
        raise AccessError(f"No Django user named {name!r} exists in the metadata database.")
    if not user.is_active:
        raise AccessError(f"Django user {name!r} is inactive.")
    # A superuser bypasses nothing in Chiron itself, but running the server as one
    # makes the blast radius of any mistake the whole instance.
    if user.is_superuser and not (CONFIG.operator or CONFIG.allow_superuser or allow_superuser):
        raise AccessError(
            f"Django user {name!r} is a superuser. Refusing to start in "
            "analyst mode. Point CHIRON_MCP_USERNAME at a dedicated service user, or "
            "set CHIRON_MCP_OPERATOR=1 if this is deliberate."
        )
    return user


def _ceiling(actual: str) -> str:
    """Clamp an access level to CHIRON_MCP_MAX_ACCESS_LEVEL.

    A ChironUser provisioned at phi on a dataset whose auto_access_level is phi
    (true of synthea-small and synthea-10k on the live instance) is treated as
    deid unless the operator has raised the ceiling explicitly. `resolve` applies it to
    the ChironUser Chiron's code receives as well (see _capped).
    """
    ceiling = CONFIG.max_access_level
    if ACCESS_ORDER.index(actual) <= ACCESS_ORDER.index(ceiling):
        return actual
    return ceiling


# A cap on everything resolved by this thread for a while: (level or None, names allowed).
# The Ask web server sets it around a question in a group chat (see `capped`), so every
# check it runs in-process while that answer streams (the figures it verifies, the Query
# button's patients) is worked out at the group's level, as the question's own tools are.
_LOCAL = threading.local()


def _lower(a: str | None, b: str | None) -> str | None:
    """The lower of two access levels; either may be None (no cap)."""
    if a is None:
        return b
    if b is None:
        return a
    return a if ACCESS_ORDER.index(a) <= ACCESS_ORDER.index(b) else b


@contextlib.contextmanager
def capped(level: str | None, names: bool = True, owner: str | None = None):
    """Lower every identity this thread resolves to `level` (when given), and switch
    names off unless `names`, until the block ends. Nested caps only ever lower further.
    It never raises anyone's access. `owner` is whose access it is, when the cap is a
    colleague continuing someone's shared conversation rather than a group chat: the
    words a refusal uses (cap_owner)."""
    if level is not None and level not in ACCESS_ORDER:
        raise ValueError(f"not an access level: {level!r}")
    prev = getattr(_LOCAL, "cap", None)
    prev_owner = getattr(_LOCAL, "owner", None)
    lv, nm = prev if prev else (None, True)
    _LOCAL.cap = (_lower(lv, level), bool(nm and names))
    _LOCAL.owner = owner if owner is not None else prev_owner
    try:
        yield
    finally:
        _LOCAL.cap = prev
        _LOCAL.owner = prev_owner


def cap_owner() -> str:
    """Whose access a capped question runs at when it is a colleague continuing that
    person's shared conversation (their name); "" in a group chat or with no cap."""
    return getattr(_LOCAL, "owner", None) or CONFIG.cap_owner


def current_cap() -> tuple[str | None, bool]:
    """The cap `capped` has set on this thread: (level or None, names allowed)."""
    return getattr(_LOCAL, "cap", None) or (None, True)


def _capped(oChironUser, level: str):
    """This ChironUser with its level lowered to the ceiling, in memory only.

    The ceiling used to stop at this server's own gates: a row at phi under a deid ceiling
    was *reported* as deid and refused what an aggregate account is refused, but Chiron's
    engine was still handed the row as it is, and Chiron decides per variable from
    `chironuser.access_level` (data_definition_models.py, user_can_view_concept_stats and
    user_can_use_concept_in_table_def; the de-identified processors; the aggregate masking).
    So a variable flagged PHI came back in full under a deid ceiling. Every tool passes the
    ChironUser from here on to Chiron, so lowering it here puts the ceiling in force
    everywhere at once.

    The database row is not touched, and this copy refuses to be saved: saving it would
    write the ceiling into the person's real access."""
    oChironUser.access_level = level

    def _refuse(*_args, **_kwargs):
        raise RuntimeError(
            "This ChironUser carries CHIRON_MCP_MAX_ACCESS_LEVEL (or a group chat's cap) "
            "and must not be saved."
        )

    oChironUser.save = _refuse
    return oChironUser


def resolve(
    dataset_id: str, username: str | None = None, allow_superuser: bool = False,
    cap: str | None = None, names: bool = True,
) -> Identity:
    """Resolve the bound identity against one dataset, or raise AccessError.

    `username` resolves someone other than CHIRON_MCP_USERNAME.  Only the Ask web
    server passes it, to act as the browser's logged-in Chiron user; no MCP tool does.

    The level is the account's own, lowered to CHIRON_MCP_MAX_ACCESS_LEVEL, to `cap` when
    given and to the thread's cap (see `capped`). Names (Chiron's can_view_subject_details,
    which every name gate in this package reads) are the account's own switch, turned off
    by `names=False`, by CHIRON_MCP_NAMES_OFF or by the thread's cap. A group chat's
    questions use these; nothing here ever raises what the account has.

    Deliberately does NOT reproduce the autocreate branch of
    `get_request_chironuser` (chiron/authorization.py:61-72).  That branch writes
    a ChironUser row as a side effect of a read, provisioning access at
    `Dataset.auto_access_level` -- which is 'phi' on two of the live datasets.
    A read through this server never grants anyone anything.
    """
    from chiron import models

    if CONFIG.dataset_allowlist and dataset_id not in CONFIG.dataset_allowlist:
        raise AccessError(
            f"Dataset {dataset_id!r} is not in CHIRON_MCP_DATASETS "
            f"({', '.join(CONFIG.dataset_allowlist)})."
        )

    oDataset = models.Dataset.objects.filter(unique_id=dataset_id).first()
    if not oDataset:
        raise AccessError(f"No dataset with unique_id {dataset_id!r}.")

    user = _django_user(username, allow_superuser=allow_superuser)

    # The exact lookup Chiron performs at chiron/authorization.py:59 -- minus the
    # autocreate fallback that follows it.
    oChironUser = models.ChironUser.objects.filter(user=user, dataset=oDataset).first()
    if not oChironUser:
        hint = ""
        if oDataset.autocreate_chiron_user:
            hint = (
                " This dataset has autocreate_chiron_user set, so Chiron's own UI would "
                "have provisioned access on first contact at access level "
                f"'{oDataset.auto_access_level}'. This server does not do that: create the "
                "ChironUser deliberately if access is intended."
            )
        raise AccessError(
            f"User {user.username!r} has no ChironUser on dataset {dataset_id!r}.{hint}"
        )

    if oChironUser.access_level is None:
        raise AccessError(f"ChironUser {oChironUser.pk} has no access_level set.")

    row_level = oChironUser.access_level
    thread_level, thread_names = current_cap()
    level = _lower(_lower(_ceiling(row_level), cap), thread_level)
    details = bool(oChironUser.can_view_subject_details)
    names_off = details and (not names or CONFIG.names_off or not thread_names)
    if level != row_level or names_off:
        oChironUser = _capped(oChironUser, level)
        if names_off:
            oChironUser.can_view_subject_details = False
            details = False
    return Identity(
        dataset=oDataset,
        chironuser=oChironUser,
        access_level=level,
        can_view_workspace=bool(oChironUser.can_view_workspace),
        can_view_subject_details=details,
        row_access_level=row_level,
    )


# --- the gates ---------------------------------------------------------------


def require_subject_level(ident: Identity) -> None:
    """Mirror of SubjectLevelAccess (chiron/api/permissions.py:64-79).

    Chiron's API 403s an agg identity on concepts, query_tools, report_tools,
    reports, cohort_def and table_def.  Refusing here rather than masking is what
    Chiron's own UI does; the masking path
    (`_analysis_view_aggregate_pivottable`, chiron/query_engine/abstract_querytool.py:198)
    exists only for the analysis view and has no equivalent in get_report_preview
    or get_full_report.
    """
    if ident.access_level not in (PHI, DEID):
        if CONFIG.group_level or current_cap()[0]:
            owner = cap_owner()
            if owner:
                raise AccessError(
                    f"This question is in {owner}'s conversation, whose answers are all at {owner}'s aggregate "
                    "access, whoever asks, so it cannot see subject-level data: no patient counts or lists. Use "
                    "chiron_breakdown, the aggregate-safe path (small counts masked), for a breakdown, and say the "
                    "conversation is at its owner's aggregate access, not that the person's account is."
                )
            raise AccessError(
                "This question is in a group chat whose answers are all aggregate, whoever asks, so it "
                "cannot see subject-level data: no patient counts or lists. Use chiron_breakdown, the "
                "aggregate-safe path (small counts masked), for a breakdown, and say the group chat is "
                "aggregate, not that the person's account is."
            )
        raise AccessError(
            f"Access level '{ident.access_level}' cannot see subject-level data. "
            "Chiron's own API returns 403 for this identity on this kind of request. "
            "Use chiron_breakdown, the aggregate-safe path (small counts masked), for a "
            "breakdown; a count or a list of patients is not available to this account."
        )


def require_workspace(ident: Identity) -> None:
    """Mirror of CanViewWorkspacePermission (chiron/api_v2/permissions.py:37-45)."""
    if not ident.can_view_workspace:
        raise AccessError(
            f"ChironUser on dataset {ident.dataset_id!r} does not have "
            "can_view_workspace, so concept and query functionality is not available."
        )


def require_analysis_view() -> None:
    """Mirror of AnalysisViewOn (chiron/api/permissions.py:55-62).

    Gates the whole analysis/pivot surface on a deployment setting that defaults
    to False (chiron/chiron_settings.py:67).
    """
    from chiron import chiron_settings

    if not chiron_settings.CHIRON_SHOW_ANALYSIS_VIEW:
        raise AccessError(
            "CHIRON_SHOW_ANALYSIS_VIEW is off for this deployment, so the analysis "
            "view is disabled. Chiron's own API returns 403 here."
        )


def require_operator() -> None:
    """Gate for the operations tool group."""
    if not CONFIG.operator:
        raise AccessError(
            "Operations tools are disabled. Set CHIRON_MCP_OPERATOR=1 to enable them."
        )
    user = _django_user()
    if not user.is_staff:
        raise AccessError(
            f"Django user {user.username!r} is not staff; operations tools require it."
        )


def checked_chironuser(ident: Identity):
    """Return the ChironUser, refusing to ever hand a processor None.

    `CohortDefProcessor.__init__` does
    `self.chironuser = chironuser if chironuser else SystemChironUser(oDataset)`
    (chiron/processors/abstract/cohort_def_processor.py:42).  SystemChironUser has
    hardcoded PHI access, returns every PermissionGroup with no dataset filter, and
    its own docstring warns it grants access to everything.  A None reaching a
    processor is therefore a silent privilege escalation, so it is a hard error here.
    """
    if ident.chironuser is None:
        raise AccessError(
            "Internal error: no ChironUser resolved. Refusing to continue, because "
            "Chiron would silently substitute SystemChironUser (full PHI, all datasets)."
        )
    return ident.chironuser
