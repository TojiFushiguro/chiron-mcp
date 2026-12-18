"""Who a sign-on gateway says is asking: the one reading of its header that both sides use.

Behind a gateway that authenticates people and names them in a request header, two programs
answer requests. Chiron (Django, with chiron_mcp.header_login) makes the account and the
session from the header. The Ask server (chiron_mcp.webapp) is reached beside it with the
same session cookie, and holds every request that carries the header to the person it names:
a session for anyone else is not taken, however it came about (a password someone knew, a
browser two people share). Both must read the header the same way, so the reading is here,
with nothing imported but the standard library.
"""

from __future__ import annotations

YES = ("1", "true", "yes")


def meta_key(name: str | None) -> str | None:
    """The request.META key for a header name as written in an HTTP request: X-Remote-User
    is HTTP_X_REMOTE_USER, OBLIX_UID is HTTP_OBLIX_UID. REMOTE_USER and anything already
    spelled HTTP_... are taken as they are."""
    name = (name or "").strip()
    if not name:
        return None
    key = name.upper().replace("-", "_")
    if key == "REMOTE_USER" or key.startswith("HTTP_"):
        return key
    return "HTTP_" + key


def username(value: str | None, strip_domain: bool = False) -> str:
    """The account a header value stands for: trimmed and lower-cased, and with
    CHIRON_SSO_STRIP_DOMAIN without what follows the first @ (abc1de@example.org is abc1de)."""
    name = (value or "").strip().lower()
    if strip_domain and "@" in name:
        name = name.split("@", 1)[0]
    return name


def named(headers, header: str | None, strip_domain: bool = False) -> set[str]:
    """The accounts a request's headers name, for the sign-on header `header`.

    `headers` is the request's (name, value) pairs as they arrived. A header's name is read
    as Django reads it (case does not count, and - and _ are one), so Oblix-Uid and
    OBLIX_UID are the same header here as they are there. Blank values name nobody, as in
    header_login. An empty set: sign-on is off, the header is the web server's own variable
    (REMOTE_USER, which is not a header), or the request carries none, which is how a
    request from inside looks. More than one member: the request names more than one
    person, and may be taken for none of them."""
    key = meta_key(header)
    if not key or not key.startswith("HTTP_"):
        return set()
    out = set()
    for name, value in headers:
        if "HTTP_" + str(name).strip().upper().replace("-", "_") == key:
            who = username(value, strip_domain)
            if who:
                out.add(who)
    return out
