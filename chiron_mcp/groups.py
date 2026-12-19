"""Group chats: one conversation on one dataset that several named people share.

THE RULE EVERYTHING HERE RESTS ON
---------------------------------
The model's memory of a conversation holds everything earlier answers showed, and it
cannot be trimmed for one person. So a group has its own access level, fixed when it is
made, and every answer in it is given at that level, whoever asks: each question runs as
the person asking (their Chiron account, their audit trail) with their level lowered to
the group's and names switched off unless the group shows names (identity.capped, and
CHIRON_MCP_MAX_ACCESS_LEVEL / CHIRON_MCP_NAMES_OFF for the question's tools). Only people
whose own access is at least the group's level may be in it. So every answer is at a level
every member may see, and the model never holds anything a member may not see.

Reading needs: the level, names if the group shows them, and permission groups that cover
the group's patients and variables. Asking needs all that and, on a dataset that uses
permission groups, exactly the group's patients and variables: someone who may see more
would get answers about patients the others may not see. Both are checked against Chiron
as it is now, every time someone opens the group and before every question.

This module is the plain logic: settings, roles, membership changes and who qualifies,
on the registry entry of a conversation (webapp._Threads keeps the entries). It touches
no database; the web server works out each person's access and passes it in.

A group entry in the registry, beside a conversation's usual fields:

    "kind": "group",
    "user": the owner's username (so the usual owner checks see the owner),
    "title": the group's name,
    "group": {"level": "deid", "names": False, "scope": {...} | None,
              "server_models": False, "made_by": username, "made": epoch,
              "orphaned": False},
    "members": {username: {"role": "owner" | "admin" | "member" | "viewer",
                           "since": epoch, "seen": epoch}}
"""

from __future__ import annotations

import os
import time

from chiron_mcp.config import ACCESS_ORDER

ROLES = ("owner", "admin", "member", "viewer")
ASKING_ROLES = ("owner", "admin", "member")
LEVEL_WORDS = {"agg": "aggregate", "deid": "de-identified", "phi": "full access"}


def enabled() -> bool:
    """CHIRON_MCP_GROUP_CHATS: off unless set, until the suites pass on a site."""
    return (os.environ.get("CHIRON_MCP_GROUP_CHATS") or "").strip().lower() in ("1", "true", "yes", "on")


def max_members() -> int:
    """CHIRON_MCP_GROUP_MAX_MEMBERS (50 by default), the owner included."""
    try:
        n = int((os.environ.get("CHIRON_MCP_GROUP_MAX_MEMBERS") or "50").strip())
    except ValueError:
        return 50
    return max(2, n)


class GroupError(Exception):
    """A refusal, in words for the person who asked for the change."""


def is_group(entry: dict | None) -> bool:
    return bool(entry) and entry.get("kind") == "group" and isinstance(entry.get("group"), dict)


def settings(entry: dict | None) -> dict | None:
    return entry["group"] if is_group(entry) else None


def members(entry: dict | None) -> dict:
    return dict((entry or {}).get("members") or {}) if is_group(entry) else {}


def role_of(entry: dict | None, username: str | None) -> str | None:
    m = members(entry).get(username or "")
    return m.get("role") if m else None


def words(level: str | None) -> str:
    return LEVEL_WORDS.get(level or "", "no access")


def _rank(level: str | None) -> int:
    return ACCESS_ORDER.index(level) if level in ACCESS_ORDER else -1


# -- who qualifies -----------------------------------------------------------------------


def standing(group: dict, level: str | None, details: bool, scope: dict | None, covers) -> dict:
    """Whether someone with this access now (their level and names right on the dataset,
    the deployment's ceiling applied, and their permission-group scope) may read the group
    and may ask in it. `covers(viewer_scope, group_scope, rule)` is webapp.scope_covers.

    {"read": bool, "ask": bool, "why": reason they may not read, or may read but not ask,
     "code": the same reason as a word the page words for itself: "none" (no access on the
     dataset), "level", "names", "scope" (their permission groups miss some of the group's
     patients or variables), "more" (they allow more, so reading only); None when they may ask}"""
    name_needed = bool(group.get("names"))
    if level is None:
        return {"read": False, "ask": False, "code": "none",
                "why": "they have no access on this dataset yet"}
    if _rank(level) < _rank(group.get("level")):
        return {"read": False, "ask": False, "code": "level",
                "why": f"their access is {words(level)}, and this group is {words(group.get('level'))}"}
    if name_needed and not details:
        return {"read": False, "ask": False, "code": "names",
                "why": "this group shows names, and they may not see names on this dataset"}
    gscope = group.get("scope")
    if not covers(scope, gscope, "at_least"):
        return {"read": False, "ask": False, "code": "scope",
                "why": "their permission groups do not include all of this group's patients and variables"}
    if not covers(scope, gscope, "identical"):
        # A question searches every patient and variable its asker's permission groups
        # allow, and everyone in the group reads the answer.
        return {"read": True, "ask": False, "code": "more",
                "why": "their permission groups let them see patients or variables the others here can't, "
                       "and their questions would include them"}
    return {"read": True, "ask": True, "code": None, "why": None}


def you(why: str | None) -> str:
    """A reason from `standing`, said to the person it is about."""
    out = str(why or "")
    for a, b in (("they have no access", "you have no access"), ("their access is", "your access is"),
                 ("they may not see names", "you may not see names"),
                 ("their permission groups let them see", "your permission groups let you see"),
                 ("their questions would include them", "your questions would include them"),
                 ("their permission groups", "your permission groups"),
                 ("so they can read it", "so you can read it")):
        out = out.replace(a, b)
    return out


def may_ask(entry: dict, username: str, stand: dict) -> tuple[bool, str | None]:
    """Whether this member may ask now: their role, their standing, and the group's state."""
    g = settings(entry)
    if g is None:
        return False, "This is not a group chat."
    r = role_of(entry, username)
    if r is None:
        return False, "You are not in this group chat."
    if g.get("orphaned"):
        return False, ("This group chat has no owner who can still ask in it, so it is read-only. "
                       "A superuser can delete it.")
    if r == "viewer":
        return False, "You can read this group chat but not ask in it: your role in it is viewer."
    if not stand.get("read"):
        return False, f"You cannot open this group chat right now: {you(stand.get('why'))}."
    if not stand.get("ask"):
        return False, f"You can read this group chat but not ask in it: {you(stand.get('why'))}."
    return True, None


# -- making and changing a group ---------------------------------------------------------


def new_entry(owner: str, dataset: str, name: str, level: str, names: bool, scope: dict | None,
              now: float | None = None) -> dict:
    now = now or time.time()
    name = clean_name(name)
    if level not in ACCESS_ORDER:
        raise GroupError("Pick the level every answer will be given at: aggregate, de-identified or full access.")
    return {"user": owner, "dataset": dataset, "kind": "group", "title": name,
            "last": now, "first": now, "turns": 0, "cohort": None, "shared": [], "writers": [],
            "last_by": owner,
            "group": {"level": level, "names": bool(names), "scope": scope, "server_models": False,
                      "made_by": owner, "made": now, "orphaned": False},
            "members": {owner: {"role": "owner", "since": now, "seen": now}}}


def from_conversation(entry: dict, owner: str, name: str, level: str, names: bool, scope: dict | None,
                      now: float | None = None) -> dict:
    """A conversation of `owner`'s made a group chat in place, its owner the group's owner.
    It stays the same conversation: its answers and the model's memory of them stay, so the
    caller has checked that every answer in it so far is one the group's level, names setting
    and scope allow (webapp.convert_refusal). Its share list goes; the people on it join as
    the caller adds them. Changes `entry` (a copy) and returns it."""
    now = now or time.time()
    name = clean_name(name)
    if level not in ACCESS_ORDER:
        raise GroupError("Pick the level every answer will be given at: aggregate, de-identified or full access.")
    if entry.get("user") != owner or entry.get("kind"):
        raise GroupError("Only a conversation of your own can become a group chat.")
    entry["kind"] = "group"
    entry["title"] = name
    entry["shared"], entry["writers"] = [], []
    entry.pop("shared_by", None)
    entry.pop("saved", None)   # a group chat is never removed by the chats limit anyway
    entry["last_by"] = entry.get("last_by") or owner
    entry["group"] = {"level": level, "names": bool(names), "scope": scope, "server_models": False,
                      "made_by": owner, "made": now, "orphaned": False,
                      # its answers from before are read as the group's (webapp.group_trace)
                      "from_conversation": True}
    entry["members"] = {owner: {"role": "owner", "since": now, "seen": now}}
    return entry


def clean_name(name) -> str:
    name = " ".join(str(name or "").split())[:120]
    if not name:
        raise GroupError("Give the group chat a name.")
    return name


def _manager(entry: dict, actor: str) -> str:
    r = role_of(entry, actor)
    if r not in ("owner", "admin"):
        raise GroupError("Only the group's owner and admins can do that.")
    return r


def may_change(entry: dict, actor: str, username: str) -> bool:
    """Whether `actor` may change `username`'s role or take them off: the owner anyone but
    themselves, an admin the members and viewers (an admin is the owner's to change, so two
    admins never take each other off)."""
    mine, theirs = role_of(entry, actor), role_of(entry, username)
    if theirs is None or theirs == "owner" or username == actor:
        return False
    return mine == "owner" or (mine == "admin" and theirs in ("member", "viewer"))


def add(entry: dict, actor: str, username: str, role: str, now: float | None = None) -> None:
    """Add a person; the caller has checked they qualify (and may ask, for a role that asks)."""
    _manager(entry, actor)
    if role not in ("admin", "member", "viewer"):
        raise GroupError("A new person is an admin, a member or a viewer.")
    m = entry.setdefault("members", {})
    if username in m:
        raise GroupError("They are already in this group chat.")
    if len(m) >= max_members():
        raise GroupError(f"A group chat holds at most {max_members()} people.")
    now = now or time.time()
    m[username] = {"role": role, "since": now, "seen": 0}


def remove(entry: dict, actor: str, username: str) -> None:
    mine = _manager(entry, actor)
    r = role_of(entry, username)
    if r is None:
        raise GroupError("They are not in this group chat.")
    if r == "owner":
        raise GroupError("The owner cannot be removed. They can hand over ownership first.")
    if username == actor:
        raise GroupError("To leave the group, use Leave the group.")
    if r == "admin" and mine != "owner":
        raise GroupError("Only the owner can remove an admin.")
    entry["members"].pop(username, None)


def set_role(entry: dict, actor: str, username: str, role: str) -> None:
    """Change a member's role; the caller has checked a role that asks is allowed for them."""
    _manager(entry, actor)
    if role not in ("admin", "member", "viewer"):
        raise GroupError("A role is admin, member or viewer. To make someone the owner, hand over ownership.")
    mine = role_of(entry, actor)
    r = role_of(entry, username)
    if r is None:
        raise GroupError("They are not in this group chat.")
    if r == "owner":
        raise GroupError("The owner's role does not change. They can hand over ownership.")
    if r == "admin" and mine != "owner":
        raise GroupError("Only the owner can change an admin's role.")
    entry["members"][username]["role"] = role


def hand_over(entry: dict, actor: str, username: str) -> None:
    """The owner makes another member the owner, and becomes an admin; the caller has
    checked the new owner may ask."""
    if role_of(entry, actor) != "owner":
        raise GroupError("Only the owner can hand over ownership.")
    r = role_of(entry, username)
    if r is None:
        raise GroupError("They are not in this group chat.")
    if r == "owner":
        raise GroupError("That is you.")
    if r == "viewer":
        raise GroupError("A viewer cannot own the group. Make them a member first.")
    entry["members"][actor]["role"] = "admin"
    entry["members"][username]["role"] = "owner"
    entry["user"] = username
    entry["group"]["orphaned"] = False


def leave(entry: dict, username: str) -> str:
    """"left", or "delete" when the last person leaves (the caller deletes the group, after
    the page asked them to confirm)."""
    r = role_of(entry, username)
    if r is None:
        raise GroupError("You are not in this group chat.")
    if len(entry["members"]) == 1:
        return "delete"
    if r == "owner":
        raise GroupError("Hand over ownership before you leave: the group needs an owner.")
    entry["members"].pop(username, None)
    return "left"


def rename(entry: dict, actor: str, name: str) -> None:
    _manager(entry, actor)
    entry["title"] = clean_name(name)


def set_server_models(entry: dict, actor: str, allowed: bool) -> None:
    if role_of(entry, actor) != "owner":
        raise GroupError("Only the owner can choose which models the group may use.")
    entry["group"]["server_models"] = bool(allowed)


def may_delete(entry: dict, actor: str, superuser: bool = False) -> bool:
    return role_of(entry, actor) == "owner" or bool(superuser)


def mark_seen(entry: dict, username: str, now: float | None = None) -> bool:
    m = members(entry).get(username)
    if not m:
        return False
    entry["members"][username]["seen"] = now or time.time()
    return True


def unread(entry: dict, username: str) -> bool:
    """Whether someone else's answer arrived since this member last opened the group."""
    m = members(entry).get(username)
    if not m or not int(entry.get("turns") or 0):
        return False
    return (entry.get("last_by") not in (None, username)
            and float(entry.get("last") or 0) > float(m.get("seen") or 0))


def succession(entry: dict, active, can_ask) -> tuple[str | None, bool]:
    """When the owner's account is no longer active: the longest-standing admin who may
    still ask becomes the owner, else the longest-standing member who may. Nobody: the
    group turns read-only ("orphaned") for whoever may read it. `active(username)` and
    `can_ask(username)` are the web server's checks.

    Returns (the new owner or None, whether the entry changed)."""
    owner = entry.get("user")
    if owner and active(owner):
        if entry["group"].get("orphaned"):
            entry["group"]["orphaned"] = False
            return None, True
        return None, False
    m = members(entry)
    for wanted in ("admin", "member"):
        for u, info in sorted(m.items(), key=lambda kv: kv[1].get("since") or 0):
            if info.get("role") == wanted and u != owner and active(u) and can_ask(u):
                if owner in entry["members"]:
                    entry["members"][owner]["role"] = "admin"
                entry["members"][u]["role"] = "owner"
                entry["user"] = u
                entry["group"]["orphaned"] = False
                return u, True
    changed = not entry["group"].get("orphaned")
    entry["group"]["orphaned"] = True
    return None, changed
