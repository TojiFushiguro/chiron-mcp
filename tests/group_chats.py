"""Group chats (chiron_mcp/groups.py and the web server's use of it) keep every answer at
the group's level, and refuse what the plan refuses.

Offline: Chiron access is stood in for by a table (each person's level, names right and
permission-group scope), so it needs no Chiron, no database and no model. The live check
of the same rules against Chiron's own answers is the group layer of
tests/permissions_identity.py.

    .venv/bin/python tests/group_chats.py

Exit code 0 means every check held.
"""

import json
import os
import sys
import tempfile
import time
from pathlib import Path

STATE = tempfile.mkdtemp(prefix="group-chats-")
os.environ["CHIRON_MCP_STATE_DIR"] = STATE
os.environ["CHIRON_MCP_USAGE_DB"] = str(Path(STATE) / "usage.sqlite")
os.environ["CHIRON_MCP_GROUP_CHATS"] = "1"
os.environ["CHIRON_MCP_GROUP_MAX_MEMBERS"] = "6"
os.environ["CHIRON_MCP_MAX_ACCESS_LEVEL"] = "deid"
os.environ.setdefault("CHIRON_MCP_USERNAME", "tester")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from chiron_mcp import groups as G  # noqa: E402
from chiron_mcp import identity  # noqa: E402
from chiron_mcp import trace as T  # noqa: E402
from chiron_mcp import usage  # noqa: E402
from chiron_mcp import webapp as W  # noqa: E402

fails: list[str] = []


def check(label: str, cond: bool, detail="") -> None:
    print(f"{'PASS' if cond else 'FAIL'}  {label}  {str(detail)[:160]}")
    if not cond:
        fails.append(label)


DS = "demo-ds"
ALL = {"subjects": None, "variables": None}            # a dataset with no permission groups
ONE = {"subjects": ["s1"], "variables": ["category:1"]}  # a permission-group scope
WIDE = {"subjects": None, "variables": None}
NARROW = {"subjects": ["s1"], "variables": []}

# Each person's access on DS as Ask resolves it (the ceiling, deid, already applied).
ACCESS = {
    "priya": ("deid", True),   # full access in Chiron, capped to deid by the ceiling
    "dana": ("deid", False),
    "ana": ("deid", True),
    "lee": ("deid", True),
    "sam": ("agg", False),
    "nora": (None, False),     # never opened the dataset
    "olga": ("deid", True),
    "pat": ("deid", True),
    "quin": ("deid", True),
}
SCOPES = {u: ALL for u in ACCESS}
ACTIVE = set(ACCESS)
SUPER = {"root"}


class Account:
    def __init__(self, username):
        self.username = username


def access_of(dataset, user):
    if dataset != DS or not user:
        return None, False
    return ACCESS.get(user, (None, False))


def scope_of(dataset, user):
    lv, _ = access_of(dataset, user)
    return None if lv is None else SCOPES.get(user, ALL)


W.access_of = access_of
W.scope_of = scope_of
# the check every question passes first (its dataset is one the asker can open), on this suite's people
W.dataset_refusal = lambda dataset, user, allow_superuser=False: (
    None if not dataset or access_of(dataset, user)[0] else W.NO_DATASET)
W.display_name = lambda u: (u or "").title()
W.find_account = lambda text: Account(text.strip().lower()) if text.strip().lower() in ACCESS or text.strip().lower() in SUPER else None
W._account_active = lambda u: u in ACTIVE
W.user_info = lambda u, su=False: {"superuser": u in SUPER}

H = object.__new__(W.Handler)  # the request handler's group methods, called directly


def err(fn, *a, **k) -> str:
    try:
        out = fn(*a, **k)
    except G.GroupError as exc:
        return str(exc)
    return "" if not isinstance(out, dict) else (out.get("error") or "")


# -- 1. the plain rules ------------------------------------------------------------------------


def rules() -> None:
    cov = W.scope_covers
    g = {"level": "deid", "names": False, "scope": ALL}
    check("deid person reads and asks in a deid group", G.standing(g, "deid", False, ALL, cov) == {"read": True, "ask": True, "code": None, "why": None})
    check("phi person (capped) reads and asks in a deid group", G.standing(g, "phi", True, ALL, cov)["ask"])
    st = G.standing(g, "agg", False, ALL, cov)
    check("agg person cannot join a deid group, with the reason", not st["read"] and "aggregate" in st["why"], st["why"])
    check("no access: cannot join", not G.standing(g, None, False, None, cov)["read"])
    gn = dict(g, names=True)
    check("names group: a person without names cannot join", not G.standing(gn, "deid", False, ALL, cov)["read"])
    check("names group: a person with names can", G.standing(gn, "deid", True, ALL, cov)["ask"])
    gs = {"level": "deid", "names": False, "scope": ONE}
    st = G.standing(gs, "deid", False, WIDE, cov)
    check("wider permission groups: read, not ask", st["read"] and not st["ask"], st["why"])
    check("narrower permission groups: cannot join", not G.standing(gs, "deid", False, NARROW, cov)["read"])
    check("identical permission groups: ask", G.standing(gs, "deid", False, dict(ONE), cov)["ask"])
    codes = {"none": G.standing(g, None, False, None, cov), "level": G.standing(g, "agg", False, ALL, cov),
             "names": G.standing(gn, "deid", False, ALL, cov), "scope": G.standing(gs, "deid", False, NARROW, cov),
             "more": G.standing(gs, "deid", False, WIDE, cov)}
    check("each reason has its code", all(st.get("code") == c for c, st in codes.items()),
          {c: st.get("code") for c, st in codes.items()})
    check("may ask: no code", G.standing(gs, "deid", False, dict(ONE), cov)["code"] is None)
    more = G.you(codes["more"]["why"])
    check("the reason for reading only says why, to the person it is about",
          more.startswith("your permission groups let you see") and "your questions would include them" in more
          and "their" not in more, more)
    ga = {"level": "agg", "names": False, "scope": ALL}
    check("every level can be in an aggregate group", all(G.standing(ga, lv, False, ALL, cov)["ask"] for lv in ("agg", "deid", "phi")))

    e = G.new_entry("priya", DS, "  Heart   failure  ", "deid", False, ALL, now=100)
    check("a new group's name is tidied", e["title"] == "Heart failure", e["title"])
    check("the maker is its owner", G.role_of(e, "priya") == "owner" and e["user"] == "priya")
    check("an empty name is refused", "name" in err(G.new_entry, "p", DS, "  ", "deid", False, ALL))
    check("a level that is not one is refused", "level" in err(G.new_entry, "p", DS, "x", "high", False, ALL))
    G.add(e, "priya", "dana", "member", now=110)
    G.add(e, "priya", "ana", "admin", now=120)
    G.add(e, "priya", "lee", "viewer", now=130)
    check("a member cannot add people", "owner and admins" in err(G.add, e, "dana", "olga", "member"))
    check("an admin can add people", not err(G.add, e, "ana", "olga", "member"))
    check("nobody is added twice", "already" in err(G.add, e, "priya", "dana", "member"))
    check("nobody is added as owner", "admin, a member or a viewer" in err(G.add, e, "priya", "pat", "owner"))
    G.add(e, "priya", "pat", "member")
    check("the member limit holds (6 here)", "at most 6" in err(G.add, e, "priya", "quin", "member"))
    check("the owner cannot be removed", "owner cannot be removed" in err(G.remove, e, "ana", "priya"))
    check("an admin removes a member", not err(G.remove, e, "ana", "pat") and "pat" not in e["members"])
    check("a member cannot change roles", "owner and admins" in err(G.set_role, e, "dana", "lee", "member"))
    # Only the owner changes or removes an admin (user's decision, 17 Dec 2026).
    check("an admin may make a member an admin", not err(G.set_role, e, "ana", "dana", "admin") and G.role_of(e, "dana") == "admin")
    check("an admin cannot make another admin a member", "Only the owner can change an admin" in err(G.set_role, e, "ana", "dana", "member")
          and G.role_of(e, "dana") == "admin")
    check("an admin cannot remove another admin", "Only the owner can remove an admin" in err(G.remove, e, "ana", "dana")
          and "dana" in e["members"])
    check("an admin cannot change their own role", "Only the owner" in err(G.set_role, e, "ana", "ana", "member"))
    check("nor take themselves off: that is leaving", "Leave the group" in err(G.remove, e, "ana", "ana") and "ana" in e["members"])
    check("the owner changes an admin's role", not err(G.set_role, e, "priya", "dana", "member") and G.role_of(e, "dana") == "member")
    check("who may change whom", G.may_change(e, "priya", "ana") and G.may_change(e, "ana", "dana") and G.may_change(e, "ana", "lee")
          and not G.may_change(e, "ana", "priya") and not G.may_change(e, "ana", "ana") and not G.may_change(e, "dana", "lee")
          and not G.may_change(e, "priya", "priya") and not G.may_change(e, "priya", "nobody"))
    G.set_role(e, "priya", "lee", "admin")
    check("an admin may not change another admin", not G.may_change(e, "ana", "lee") and G.may_change(e, "priya", "lee"))
    G.set_role(e, "priya", "lee", "viewer")
    check("ownership is not a role to set", "hand over" in err(G.set_role, e, "priya", "dana", "owner"))
    check("only the owner hands over", "Only the owner" in err(G.hand_over, e, "ana", "dana"))
    check("not to a viewer", "viewer cannot own" in err(G.hand_over, e, "priya", "lee"))
    check("the owner cannot leave without handing over", "Hand over" in err(G.leave, e, "priya"))
    check("a member leaves", G.leave(e, "olga") == "left" and "olga" not in e["members"])
    G.hand_over(e, "priya", "dana")
    check("after a hand-over the new owner owns it and the old one is an admin",
          e["user"] == "dana" and G.role_of(e, "dana") == "owner" and G.role_of(e, "priya") == "admin")
    check("only the owner chooses models", "Only the owner" in err(G.set_server_models, e, "priya", True))
    check("only the owner or a superuser deletes", not G.may_delete(e, "priya") and G.may_delete(e, "dana")
          and G.may_delete(e, "priya", superuser=True))
    solo = G.new_entry("sam", DS, "Solo", "agg", False, ALL)
    check("the last person leaving means deleting", G.leave(solo, "sam") == "delete")

    # unread: someone else's answer since one last opened the group
    e["turns"], e["last"], e["last_by"] = 3, 200, "ana"
    e["members"]["lee"]["seen"] = 150
    check("unread after someone else's answer", G.unread(e, "lee"))
    check("not unread for its asker", not G.unread(e, "ana"))
    G.mark_seen(e, "lee", now=210)
    check("seen clears it", not G.unread(e, "lee"))

    # the owner deactivated
    e2 = G.new_entry("priya", DS, "Succession", "deid", False, ALL, now=1)
    G.add(e2, "priya", "dana", "member", now=2)
    G.add(e2, "priya", "ana", "admin", now=3)
    G.add(e2, "priya", "lee", "admin", now=4)
    new, changed = G.succession(e2, lambda u: u != "priya", lambda u: u != "ana")
    check("ownership passes to the longest-standing admin who may still ask", new == "lee" and changed and e2["user"] == "lee", new)
    e3 = G.new_entry("priya", DS, "Nobody", "deid", False, ALL)
    G.add(e3, "priya", "lee", "viewer")
    new, changed = G.succession(e3, lambda u: u != "priya", lambda u: True)
    check("nobody to take it: read-only", new is None and e3["group"]["orphaned"])
    ok, why = G.may_ask(e3, "lee", {"read": True, "ask": True})
    check("nobody asks in a read-only group", not ok and "read-only" in why, why)
    new, changed = G.succession(e3, lambda u: True, lambda u: True)
    check("the owner back: no longer read-only", not e3["group"]["orphaned"] and changed)


# -- 2. making a group through the web server ----------------------------------------------------


def making() -> str:
    body = {"dataset": DS, "name": "Heart failure cohort", "level": "deid", "names": False,
            "people": [{"who": "dana", "role": "member"}, {"who": "ana", "role": "admin"}]}
    check("full access is above this server's limit", "above this Ask server's limit" in err(H._group_new, "priya", dict(body, level="phi")))
    check("an aggregate person cannot make a de-identified group", "at most your own access" in err(H._group_new, "sam", dict(body, people=[])))
    check("names on, by someone who may not see names: refused", "may not see names" in err(H._group_new, "dana", dict(body, names=True, people=[])))
    check("no access on the dataset: refused", "no access" in err(H._group_new, "nora", dict(body, people=[])))
    r = err(H._group_new, "priya", dict(body, people=[{"who": "dana"}, {"who": "sam"}]))
    check("someone below the level: the whole group is refused, with why", r.startswith("Not made") and "aggregate" in r, r)
    check("an unknown account: refused", "No Chiron account" in err(H._group_new, "priya", dict(body, people=[{"who": "zed"}])))
    check("too many people: refused", "at most 6" in err(H._group_new, "priya", dict(body, people=[{"who": u} for u in ("dana", "ana", "lee", "olga", "pat", "quin")])))

    SCOPES["lee"] = WIDE
    SCOPES["priya"] = SCOPES["dana"] = SCOPES["ana"] = SCOPES["olga"] = SCOPES["pat"] = dict(ONE)
    try:
        before = len(W.THREADS.all_groups())
        out = H._group_new("priya", dict(body, people=[{"who": "dana"}, {"who": "ana", "role": "admin"},
                                                       {"who": "lee", "role": "member"}]))
    finally:
        pass
    tid = out.get("thread")
    e = W.THREADS.entry(tid)
    check("made", bool(tid) and G.is_group(e) and len(W.THREADS.all_groups()) == before + 1, out)
    check("wider permission groups: added as a viewer, and told", G.role_of(e, "lee") == "viewer"
          and any("viewer" in n for n in out.get("notes") or []), out.get("notes"))
    check("the group keeps the maker's scope", e["group"]["scope"] == ONE)
    log = usage.group_events(tid)
    check("the membership record says who made it and who was added",
          [x["action"] for x in reversed(log)] == ["made", "added", "added", "added"], [x["action"] for x in log])

    c = H._group_check("priya", {"dataset": DS, "level": "deid", "who": "sam"})
    check("checking a person for the window: below the level", not c["can_read"] and "aggregate" in c["why"], c)
    c = H._group_check("priya", {"dataset": DS, "level": "agg", "who": "sam"})
    check("checking a person: at aggregate they may read, but their wider patients stop them asking",
          c["can_read"] and not c["can_ask"] and c.get("why_code") == "more" and "would include them" in c["why"], c)
    SCOPES["sam"] = dict(ONE)
    c = H._group_check("priya", {"dataset": DS, "level": "agg", "who": "sam"})
    check("checking a person: fine at aggregate with the same patients", c["can_read"] and c["can_ask"], c)
    SCOPES["sam"] = ALL
    c = H._group_check("priya", {"dataset": DS, "level": "deid", "who": "sam"})
    check("checking a person: the reason's code for the window", c.get("why_code") == "level", c)
    c = H._group_check("priya", {"dataset": DS, "level": "agg", "names": True, "who": "dana"})
    check("checking a person: names are not asked for at aggregate (no patient rows)", c["can_read"] and c["can_ask"], c)
    agg = H._group_new("priya", dict(body, level="agg", names=True, people=[{"who": "dana"}]))
    ae = W.THREADS.entry(agg.get("thread"))
    check("an aggregate group is made with names off, so nobody is kept out for names",
          G.is_group(ae) and ae["group"]["names"] is False and G.role_of(ae, "dana") == "member", agg)
    W.THREADS.group_delete(agg.get("thread"))
    check("checking yourself is refused", "That is you" in err(H._group_check, "priya", {"dataset": DS, "level": "deid", "who": "priya"}))
    check("nobody checks people for a group above their own access", "could make" in err(H._group_check, "sam", {"dataset": DS, "level": "deid", "who": "dana"}))
    check("nor on a dataset they may not open", "could make" in err(H._group_check, "nora", {"dataset": DS, "level": "agg", "who": "dana"}))
    return tid


# -- 3. changing it ---------------------------------------------------------------------------------


def changing(tid: str) -> None:
    e = lambda: W.THREADS.entry(tid)  # noqa: E731
    ch = lambda action, actor, **body: H._group_change(action, tid, e(), actor, dict(body, thread=tid), actor in SUPER)  # noqa: E731
    check("a member cannot add", "owner and admins" in err(ch, "add", "dana", who="olga"))
    check("a member trying to add someone learns nothing of their access", "aggregate" not in err(ch, "add", "dana", who="sam"))
    out = ch("add", "ana", who="olga", role="member")
    check("an admin adds someone", G.role_of(e(), "olga") == "member", out)
    check("someone below the level cannot be added", "cannot be in this group" in err(ch, "add", "priya", who="sam"))
    check("making a wider-scope viewer a member is refused", "only read" in err(ch, "role", "priya", username="lee", role="member"))
    check("handing over to someone who cannot ask is refused", "cannot own" in err(ch, "handover", "priya", username="lee"))
    check("an admin cannot remove the owner", "cannot be removed" in err(ch, "remove", "ana", username="priya"))
    out = ch("role", "ana", username="olga", role="admin")
    check("an admin makes a member an admin", G.role_of(e(), "olga") == "admin", out)
    check("then cannot take that admin off", "Only the owner can remove an admin" in err(ch, "remove", "ana", username="olga")
          and "olga" in e()["members"])
    check("nor make them a member again", "Only the owner can change an admin" in err(ch, "role", "ana", username="olga", role="member")
          and G.role_of(e(), "olga") == "admin")
    ppl = {p["username"]: p for p in H._group_view(tid, "ana")["people"]}
    check("an admin's panel lets them change members and viewers only",
          ppl["dana"]["can_change"] and ppl["lee"]["can_change"] and not ppl["olga"]["can_change"]
          and not ppl["priya"]["can_change"] and not ppl["ana"]["can_change"], {u: p["can_change"] for u, p in ppl.items()})
    check("and says why someone can only read, as a code", ppl["lee"].get("why_code") == "more", ppl["lee"])
    ppl = {p["username"]: p for p in H._group_view(tid, "priya")["people"]}
    check("the owner's panel lets them change everyone but themselves",
          all(p["can_change"] == (u != "priya") for u, p in ppl.items()), {u: p["can_change"] for u, p in ppl.items()})
    ppl = {p["username"]: p for p in H._group_view(tid, "dana")["people"]}
    check("a member's panel changes nobody, and holds no one else's reasons",
          not any(p["can_change"] for p in ppl.values()) and all("why_code" not in p for u, p in ppl.items() if u != "dana"), ppl)
    out = ch("role", "priya", username="olga", role="member")
    check("the owner makes the admin a member again", G.role_of(e(), "olga") == "member", out)
    out = ch("rename", "ana", name="HF cohort")
    check("an admin renames it", e()["title"] == "HF cohort", out)
    check("a member cannot rename it", "owner and admins" in err(ch, "rename", "dana", name="x"))
    check("only the owner allows second-server models", "Only the owner" in err(ch, "models", "ana", allowed=True))
    ch("models", "priya", allowed=True)
    check("the owner allows them", e()["group"]["server_models"] is True)
    ch("models", "priya", allowed=False)
    check("the owner cannot leave", "Hand over" in err(ch, "leave", "priya"))
    out = ch("leave", "olga")
    check("a member leaves", out.get("left") and "olga" not in e()["members"], out)
    check("an admin cannot delete it", "Only the group's owner" in err(ch, "delete", "ana"))
    out = ch("delete", "priya")
    check("deleting asks first, and says how many lose it", "All 4 people lose it" in (out.get("confirm") or ""), out)
    check("nothing deleted yet", G.is_group(e()))
    check("a group cannot be shared as a conversation", W.THREADS.share(tid, "priya", "sam") is None)
    check("nor deleted as one", W.THREADS.forget(tid, "priya") is False and G.is_group(e()))
    actions = [x["action"] for x in usage.group_events(tid)]
    check("every change is in the record", {"added", "renamed", "models", "left"} <= set(actions), actions)


# -- 4. reading, asking, traces ----------------------------------------------------------------------


def write_trace(tid: str, user: str, q: str, level: str, at: float, group: bool = True) -> str:
    import uuid

    i = uuid.uuid4().hex
    d = Path(STATE) / "traces" / tid
    d.mkdir(parents=True, exist_ok=True)
    data = {"id": i, "user": user, "thread": tid, "dataset": DS, "question": q, "answer": f"answer to {q}",
            "access_level": level, "details": False, "scope": ONE, "started": at, "done": True}
    if group:
        data["group"] = tid
    (d / f"{i}.json").write_text(json.dumps(data))
    return i


def reading(tid: str) -> None:
    W.THREADS.touch(tid, "dana", DS, None, question="How many have heart failure?")
    e = W.THREADS.entry(tid)
    check("an answer keeps the group's settings and members", G.is_group(e) and e["user"] == "priya"
          and "lee" in e["members"] and e["last_by"] == "dana" and e["turns"] == 1, e.get("user"))
    check("a group is not among its owner's own conversations", all(t["thread"] != tid for t in W.THREADS.mine("priya", DS)))
    check("nor among anyone's shared ones", all(t["thread"] != tid for t in W.THREADS.shared_with("lee", DS)))
    t1 = write_trace(tid, "dana", "How many have heart failure?", "deid", time.time() - 60)
    t2 = write_trace(tid, "olga", "And over 65?", "deid", time.time() - 30)  # olga has left since

    v = H._group_view(tid, "lee")
    qs = [t.get("q") for t in v.get("turns") or []]
    check("a viewer reads every answer, a former member's included", qs == ["How many have heart failure?", "And over 65?"], qs)
    check("each labelled with its asker", [t.get("by_name") for t in v["turns"]] == ["Dana", "Olga"])
    check("members see each other's traces", all((t.get("trace") or {}).get("id") for t in v["turns"]))
    check("a viewer reads but cannot ask", v["read_only"] and not v["can_write"] and v["group"]["role"] == "viewer")
    lee = next(p for p in v["people"] if p["username"] == "lee")
    other = next(p for p in v["people"] if p["username"] == "dana")
    check("a viewer sees names and roles, not others' access", "level" not in other and lee.get("level") == "deid")
    vo = H._group_view(tid, "priya")
    check("the owner sees everyone's access and standing", all("can_read" in p for p in vo["people"]))
    check("opening it marks it seen", not G.unread(W.THREADS.entry(tid), "lee"))

    check("a member reads another member's trace", (W.group_trace(t1, "lee") or {}).get("id") == t1)
    check("a stranger does not", W.group_trace(t1, "sam") is None and W.group_trace(t1, "nora") is None)
    W.THREADS.touch(tid, "ana", DS, None, question="By gender?")
    check("someone else's answer makes it unread", G.unread(W.THREADS.entry(tid), "lee"))

    # access lowered in Chiron: a notice instead of the chat, and no traces
    ACCESS["lee"] = ("agg", False)
    v = H._group_view(tid, "lee")
    check("access below the level: a notice, no answers", v.get("blocked") and not v["turns"]
          and "aggregate" in v["blocked"], v.get("blocked"))
    check("with the reason's code and their level, for the page's words",
          v.get("blocked_code") == "level" and v.get("my_level") == "agg", v)
    check("and no traces", W.group_trace(t2, "lee") is None)
    check("still in the group", "lee" in W.THREADS.entry(tid)["members"])
    s = W.group_summary(tid, W.THREADS.entry(tid), "lee")
    check("listed as no access now", not s["can_read"] and not s["can_ask"] and s.get("why_code") == "level", s)
    ACCESS["lee"] = ("deid", True)
    check("access back: it opens again", H._group_view(tid, "lee")["turns"])

    # a trace that is not a group's, or above the reader, stays its asker's
    lone = write_trace("someone-else", "dana", "private", "deid", time.time(), group=False)
    check("a conversation's own trace is not a group trace", W.group_trace(lone, "lee") is None)
    high = write_trace(tid, "priya", "should not happen", "phi", time.time())
    check("an answer above a member's access is withheld from them", W.group_trace(high, "lee") is None)
    v = H._group_view(tid, "lee")
    check("and its turn is held back in the conversation", any(t.get("withheld") for t in v["turns"]))
    (Path(STATE) / "traces" / tid / f"{high}.json").unlink()


def asking(tid: str) -> None:
    def first(gen):
        return next(iter(gen), None)

    calls = []

    def fake(question, dataset, username, allow_superuser, thread=None, model=None, source="live", group=None,
             shared=None):
        calls.append({"cap": identity.current_cap(), "group": group, "user": username})
        yield "answer", "ok"

    real = W._ask_stream
    W._ask_stream = fake
    try:
        r = first(W.ask_stream("q", DS, "lee", False, tid))
        check("a viewer cannot ask", r and r[0] == "error" and "viewer" in r[1], r)
        r = first(W.ask_stream("q", DS, "sam", False, tid))
        check("a stranger cannot ask", r and r[0] == "error" and "not in this group" in r[1], r)
        r = first(W.ask_stream("q", "other-ds", "dana", False, tid))
        check("not on another dataset", r and r[0] == "error" and "another dataset" in r[1], r)
        ACCESS["dana"] = ("agg", False)
        r = first(W.ask_stream("q", DS, "dana", False, tid))
        check("access dropped below the level: refused before anything runs", r and r[0] == "error" and "aggregate" in r[1], r)
        ACCESS["dana"] = ("deid", False)
        r = list(W.ask_stream("q", DS, "dana", False, tid))
        check("a member asks", r == [("answer", "ok")], r)
        check("under the group's cap, names off", calls and calls[-1]["cap"] == ("deid", False), calls[-1:])
        check("the cap ends with the question", identity.current_cap() == (None, True))
        real_on, real_pick = W.on_server, W.pick_model
        W.on_server, W.pick_model = (lambda m: m == "far"), (lambda m: m)
        try:
            r = first(W.ask_stream("q", DS, "dana", False, tid, model="far"))
            check("second-server models refused unless the owner allows them", r and "second model server" in r[1], r)
        finally:
            W.on_server, W.pick_model = real_on, real_pick
        os.environ["CHIRON_MCP_GROUP_CHATS"] = "0"
        r = first(W.ask_stream("q", DS, "dana", False, tid))
        check("switched off: refused", r and "switched off" in r[1], r)
        check("switched off: nobody's role in it", W.THREADS.role(tid, "dana") is None)
        os.environ["CHIRON_MCP_GROUP_CHATS"] = "1"
        r = list(W.ask_stream("q", DS, "dana", False, None))
        check("a question outside a group runs uncapped", calls[-1]["cap"] == (None, True) and calls[-1]["group"] is None)
    finally:
        W._ask_stream = real

    with identity.capped("deid", False):
        with identity.capped("phi", True):
            inner = identity.current_cap()
        mid = identity.current_cap()
    check("a nested cap only lowers", inner == ("deid", False) and mid == ("deid", False), inner)
    check("_lower picks the lower level", identity._lower("deid", "agg") == "agg" and identity._lower(None, "phi") == "phi")

    cfg = W._mcp_config("dana", False, thread=tid, cap="agg", names_off=True)
    env = json.loads(Path(cfg).read_text())["mcpServers"]["chiron"]["env"]
    check("the question's tools get the group's level", env["CHIRON_MCP_MAX_ACCESS_LEVEL"] == "agg", env.get("CHIRON_MCP_MAX_ACCESS_LEVEL"))
    check("and know it is a group's, for how a refusal is worded", env.get("CHIRON_MCP_GROUP_LEVEL") == "agg")
    check("and names off", env.get("CHIRON_MCP_NAMES_OFF") == "1")
    Path(cfg).unlink()
    cfg = W._mcp_config("dana", False, thread=tid, cap="phi")
    env = json.loads(Path(cfg).read_text())["mcpServers"]["chiron"]["env"]
    check("never above the server's ceiling", env["CHIRON_MCP_MAX_ACCESS_LEVEL"] == "deid", env.get("CHIRON_MCP_MAX_ACCESS_LEVEL"))
    check("names left alone when the group shows them", "CHIRON_MCP_NAMES_OFF" not in env)
    Path(cfg).unlink()
    check("the aggregate tools come from the group's level", W._tools_for("agg") == ["chiron_breakdown"])


def ownership(tid: str) -> None:
    ACTIVE.discard("priya")
    W.group_owner_check(tid)
    e = W.THREADS.entry(tid)
    check("the owner deactivated: the longest-standing admin who may ask owns it", e["user"] == "ana"
          and G.role_of(e, "ana") == "owner", e["user"])
    check("and the record says so", any(x["action"] == "ownership passed" for x in usage.group_events(tid)))
    ACTIVE.add("priya")


def ledger(tid: str) -> None:
    tr = T.Trace(question="How many?", dataset=DS, user="dana", thread=tid, followup=False)
    tr.data["group"] = tid
    tr.data["answer"] = "**12** patients."
    tr.finish(0, "")
    tot = usage.group_totals().get(tid) or {}
    check("the usage ledger carries the group on its answer", tot.get("answers") == 1, tot)


def deleting(tid: str) -> None:
    e = W.THREADS.entry(tid)
    out = H._group_change("delete", tid, e, "root", {"thread": tid, "confirm": True}, True)
    check("a superuser can delete a group (the Admin page)", out.get("deleted"), out)
    check("gone from the registry", W.THREADS.entry(tid) is None)
    check("its traces are gone", not (Path(STATE) / "traces" / tid).exists())
    solo = H._group_new("sam", {"dataset": DS, "name": "Solo", "level": "agg", "people": []})["thread"]
    se = W.THREADS.entry(solo)
    out = H._group_change("leave", solo, se, "sam", {"thread": solo}, False)
    check("the last person leaving is asked to confirm", "deletes it for good" in (out.get("confirm") or ""), out)
    out = H._group_change("leave", solo, se, "sam", {"thread": solo, "confirm": True}, False)
    check("and then it is deleted", out.get("deleted") and W.THREADS.entry(solo) is None, out)


def continuing() -> None:
    """Someone's shared conversation (not a group chat) continued by colleagues: one with
    more access than the owner may continue it and asks at the owner's access; one with
    less may not, and the owner's share box says why."""
    calls = []

    def fake(question, dataset, username, allow_superuser, thread=None, model=None, source="live", group=None,
             shared=None):
        calls.append({"cap": identity.current_cap(), "owner": identity.cap_owner(), "shared": shared,
                      "group": group, "user": username})
        yield "answer", "ok"

    saved_scopes = dict(SCOPES)
    ACCESS["dora"] = ("deid", False)   # the owner's own access
    for u in ("dana", "ana", "priya", "sam", "dora"):
        SCOPES[u] = ALL                # the same permission groups, unless a check says otherwise
    tid = f"share-{int(time.time() * 1000)}"
    W.THREADS._data[tid] = {"user": "dana", "dataset": DS, "title": "t", "turns": 1, "last": time.time(),
                            "shared": ["ana", "priya", "sam", "dora"], "writers": ["ana", "sam", "dora"]}
    real = W._ask_stream
    W._ask_stream = fake
    try:
        check("[continue] more access (names) may continue the owner's conversation",
              W.continue_access(DS, "dana", "ana") == (True, ""))
        ok, why = W.continue_access(DS, "ana", "dana")
        check("[continue] without the owner's right to names, not", not ok and "identifying columns" in why, why)
        ok, why = W.continue_access(DS, "dana", "sam")
        check("[continue] aggregate, below de-identified, not", not ok and "aggregate" in why and "de-identified" in why, why)
        ok, why = W.continue_access(DS, "dana", "nora")
        check("[continue] no access, not", not ok and "no access" in why, why)
        SCOPES["ana"] = ONE
        ok, why = W.continue_access(DS, "dana", "ana")
        check("[continue] other permission groups, not (a question cannot be held to another's patients)",
              not ok and "permission groups" in why, why)
        check("[continue] fewer patients than the owner: code less", W.continue_check(DS, "dana", "ana")[2] == "less")
        SCOPES["ana"], SCOPES["dana"] = ALL, ONE
        ok, why, code = W.continue_check(DS, "dana", "ana")
        check("[continue] more patients than the owner: code more, and why", not ok and code == "more"
              and "would include them" in why, (why, code))
        SCOPES["ana"] = {"subjects": ["s2"], "variables": ["category:1"]}
        check("[continue] some more, some fewer: code different", W.continue_check(DS, "dana", "ana")[2] == "different")
        SCOPES["dana"] = ALL
        check("[continue] codes for level, names and no access",
              [W.continue_check(DS, *x)[2] for x in (("dana", "sam"), ("ana", "dana"), ("dana", "nora"), ("nora", "dana"))]
              == ["level", "names", "none", "owner_none"])
        SCOPES["ana"] = ALL
        check("[continue] may: no code", W.continue_check(DS, "dana", "ana") == (True, "", None))
        check("[continue] a colleague with more access is a writer", W.THREADS.role(tid, "ana") == "writer")
        check("[continue] one ticked but with less access is a reader", W.THREADS.role(tid, "sam") == "reader")
        people = {x["username"]: x for x in W.THREADS._people(W.THREADS.entry(tid))}
        check("[continue] the owner's share box says who can continue, and why not",
              people["ana"]["can_continue"] and people["priya"]["can_continue"] and people["dora"]["can_continue"]
              and not people["sam"]["can_continue"] and "aggregate" in people["sam"]["why"]
              and people["sam"]["why_code"] == "level" and people["ana"]["why_code"] is None, people)
        mine = {x["thread"]: x for x in W.THREADS.shared_with("ana")}
        check("[continue] the colleague's list says their questions there use the owner's access",
              mine[tid]["can_write"] and mine[tid]["capped_to"] == "de-identified, no names", mine.get(tid))

        r = list(W.ask_stream("q", DS, "ana", False, tid))
        check("[continue] a colleague with more access asks", r == [("answer", "ok")], r)
        check("[continue] at the owner's access: names off, as the owner's are", calls[-1]["cap"] == ("deid", False), calls[-1])
        check("[continue] in the owner's name, for the words of a refusal",
              calls[-1]["owner"] == "Dana" and (calls[-1]["shared"] or {}).get("owner") == "dana", calls[-1])
        check("[continue] the cap ends with the question", identity.current_cap() == (None, True) and identity.cap_owner() == "")
        list(W.ask_stream("q", DS, "dana", False, tid))
        check("[continue] the owner's own question is not capped", calls[-1]["cap"] == (None, True) and calls[-1]["shared"] is None, calls[-1])
        list(W.ask_stream("q", DS, "dora", False, tid))
        check("[continue] a colleague with the owner's own access is not capped: nothing to lower",
              calls[-1]["cap"] == (None, True) and calls[-1]["shared"] is None, calls[-1])
        list(W.ask_stream("q", "other-ds", "ana", False, tid))
        check("[continue] a question for another dataset is not capped by this conversation", calls[-1]["shared"] is None)

        # The owner's access was lowered since: an answer in it is above what they may read now.
        real_gated = W.gated_turns
        W.gated_turns = lambda entry, t, viewer: ([], 1 if viewer == "dana" else 0)
        try:
            check("[continue] while it holds an answer above the owner's access now, more access no longer continues it",
                  W.THREADS.role(tid, "ana") == "reader")
            people = {x["username"]: x for x in W.THREADS._people(W.THREADS.entry(tid), tid)}
            check("[continue] and the owner's share box says why",
                  not people["ana"]["can_continue"] and "higher access level" in people["ana"]["why"]
                  and people["ana"]["why_code"] == "held", people.get("ana"))
            mine = {x["thread"]: x for x in W.THREADS.shared_with("ana")}
            check("[continue] nor does the colleague's own list offer it", not mine[tid]["can_write"], mine.get(tid))
            list(W.ask_stream("q", DS, "ana", False, tid))
            check("[continue] their question is not capped to the owner's: it is not asked in the owner's conversation",
                  calls[-1]["shared"] is None and calls[-1]["cap"] == (None, True), calls[-1])
            check("[continue] someone with the owner's own access is left to the check before every question",
                  W.THREADS.role(tid, "dora") == "writer")
        finally:
            W.gated_turns = real_gated
    finally:
        W._ask_stream = real
        W.THREADS._data.pop(tid, None)
        ACCESS.pop("dora", None)
        SCOPES.clear()
        SCOPES.update(saved_scopes)

    cfg = W._mcp_config("ana", False, thread=tid, cap="deid", names_off=True, cap_owner="Dana")
    env = json.loads(Path(cfg).read_text())["mcpServers"]["chiron"]["env"]
    check("[continue] the question's tools get the owner's level, names off, and whose access it is",
          env.get("CHIRON_MCP_MAX_ACCESS_LEVEL") == "deid" and env.get("CHIRON_MCP_NAMES_OFF") == "1"
          and env.get("CHIRON_MCP_CAP_OWNER") == "Dana", env)
    Path(cfg).unlink()
    from chiron_mcp import server as S

    with identity.capped("deid", False, owner="Dana"):
        msg, how = S._names_off(object()), S._names_how_to_say()
    check("[continue] a refusal for names says it is Dana's conversation, not a group chat",
          "Dana's" in msg and "group chat" not in msg and "Dana's" in how, msg)
    with identity.capped("deid", False):
        msg = S._names_off(object())
    check("[continue] a group chat's refusal still says group chat", "group chat" in msg, msg)


# -- 3b. each group's newest question in the sidebar (15 Dec 2026) ----------------------------


def as_user(user, fn, *a, **k):
    real = W.request_identity
    W.request_identity = lambda cookie: (user, False)
    try:
        return fn(*a, **k)
    finally:
        W.request_identity = real


H.headers = {}
H._json = lambda obj: obj
H._same_site = lambda: True
H._origin_ok = lambda: True
BODY: list = [{}]
H._body = lambda: BODY[0]


def listed(user, tid):
    out = as_user(user, H._threads, {"dataset": [DS]})
    return next((g for g in out.get("groups") or [] if g["thread"] == tid), None)


def previews(tid: str) -> None:
    calls = []
    real_gated = W.gated_turns

    def counted(*a, **k):
        calls.append(1)
        return real_gated(*a, **k)

    W.gated_turns = counted
    saved = dict(SCOPES)
    try:
        SCOPES["lee"] = WIDE
        e = W.THREADS.entry(tid)
        pv = W.group_preview(tid, e, "lee")
        check("[preview] the newest question, with its asker's name", pv and pv.get("q") == "And over 65?"
              and pv.get("by_name") == "Olga" and not pv.get("you"), pv)
        n = len(calls)
        again = W.group_preview(tid, e, "lee")
        check("[preview] read again from memory while nothing changed", again == pv and len(calls) == n, len(calls) - n)
        g = listed("lee", tid)
        check("[preview] in the sidebar list", g and g.get("preview", {}).get("q") == "And over 65?", g and g.get("preview"))
        long_q = "Break   them\n down " + "by race and ethnicity " * 12
        mine = write_trace(tid, "lee", long_q, "deid", time.time() - 10)
        pv = W.group_preview(tid, W.THREADS.entry(tid), "lee")
        check("[preview] a new question is read at once (the traces changed)", pv and pv.get("you") and pv.get("by_name") is None, pv)
        check("[preview] spaces and lines folded, long questions cut with an ellipsis",
              pv and pv["q"].startswith("Break them down by race") and len(pv["q"]) <= W.PREVIEW_CHARS
              and pv["q"].endswith("\u2026"), pv and pv["q"])
        pd = W.group_preview(tid, W.THREADS.entry(tid), "dana")
        check("[preview] another member sees the asker's name", pd and pd.get("by_name") == "Lee" and not pd.get("you"), pd)
        live = write_trace(tid, "dana", "Top 5 medications among them", "deid", time.time() - 5)
        d = Path(STATE) / "traces" / tid / f"{live}.json"
        data = json.loads(d.read_text())
        data.update(done=False, answer=None)
        d.write_text(json.dumps(data))
        pv = W.group_preview(tid, W.THREADS.entry(tid), "lee")
        check("[preview] a question still being answered shows at once", pv and pv.get("q") == "Top 5 medications among them"
              and pv.get("by_name") == "Dana", pv)
        high = write_trace(tid, "priya", "Names of the patients over 90", "phi", time.time())
        pv = W.group_preview(tid, W.THREADS.entry(tid), "lee")
        check("[preview] a question above the member's access: held back, with no name and no words",
              pv == {"withheld": True, "at": pv.get("at")} if pv else False, pv)
        g = listed("lee", tid)
        check("[preview] the list holds it back too", g and g.get("preview", {}).get("withheld")
              and "q" not in g["preview"] and "by_name" not in g["preview"], g and g.get("preview"))
        (Path(STATE) / "traces" / tid / f"{high}.json").unlink()
        pv = W.group_preview(tid, W.THREADS.entry(tid), "lee")
        check("[preview] gone again when that answer is", pv and pv.get("q") == "Top 5 medications among them", pv)
        SCOPES["lee"] = NARROW
        pv = W.group_preview(tid, W.THREADS.entry(tid), "lee")
        check("[preview] permission groups that no longer cover the answers: held back",
              pv and pv.get("withheld"), pv)
        SCOPES["lee"] = WIDE
        ACCESS["lee"] = ("agg", False)
        g = listed("lee", tid)
        check("[preview] a member who may not read the group now gets no line at all",
              g is not None and not g["can_read"] and "preview" not in g, g)
        ACCESS["lee"] = ("deid", True)
        g = listed("lee", tid)
        check("[preview] and gets it back with their access", g and (g.get("preview") or {}).get("q") == "Top 5 medications among them",
              g and g.get("preview"))
        fresh = as_user("dana", H._group_new, "dana", {"dataset": DS, "name": "Empty group", "level": "deid",
                                                       "names": False, "people": []})
        gid = (fresh or {}).get("thread") or ((fresh or {}).get("group") or {}).get("thread")
        if gid:
            check("[preview] a group with no question yet has none", W.group_preview(gid, W.THREADS.entry(gid), "dana") is None)
            W.THREADS._data.pop(gid, None)
        else:
            check("[preview] a group with no question yet has none (made)", False, fresh)
        for x in (mine, live):
            (Path(STATE) / "traces" / tid / f"{x}.json").unlink()
    finally:
        W.gated_turns = real_gated
        SCOPES.clear()
        SCOPES.update(saved)
        ACCESS["lee"] = ("deid", True)


# -- 4b. sharing a conversation on (15 Dec 2026) ----------------------------------------------


def sharing_on() -> None:
    tid = "share-on-test"
    W.THREADS._data[tid] = {"user": "dana", "dataset": DS, "title": "Asthma by race", "turns": 1, "last": time.time(),
                            "first": time.time(), "shared": [], "writers": []}
    saved = dict(ACCESS)
    try:
        ACCESS["olga"] = ("deid", False)
        ACCESS["pat"] = ("deid", False)
        sh = W.THREADS.share
        ppl = lambda lst: {x["username"]: x for x in lst}  # noqa: E731
        r = ppl(sh(tid, "dana", "lee"))
        check("[share on] the owner shares as before", "lee" in r and r["lee"]["added_by"] == "dana"
              and r["lee"]["can_remove"] and "why" in r["lee"], r)
        r = sh(tid, "lee", "olga")
        check("[share on] someone it is shared with shares it on", isinstance(r, list) and "olga" in ppl(r), r)
        r = ppl(r)
        check("[share on] and is named as who added them", r["olga"]["added_by"] == "lee" and r["olga"]["added_by_name"] == "you")
        check("[share on] they may take off whom they added, not themselves or the owner's", r["olga"]["can_remove"]
              and not r["lee"]["can_remove"])
        check("[share on] the owner's reasons stay the owner's", all("why" not in x and "why_code" not in x for x in r.values()), r)
        check("[share on] the shared person is a reader", W.THREADS.role(tid, "olga") == "reader")
        e = W.THREADS.entry(tid)
        check("[share on] the owner sees who added whom", ppl(W.THREADS._people(e, tid))["olga"]["added_by_name"] == "Lee")
        r = sh(tid, "lee", "olga", write=True)
        check("[share on] only the owner lets someone continue it", isinstance(r, str) and "Only Dana" in r, r)
        r = sh(tid, "lee", "pat", write=True)
        check("[share on] nor adds them as able to continue", isinstance(r, str) and "pat" not in W.THREADS.entry(tid)["shared"], r)
        sh(tid, "dana", "ana")
        r = sh(tid, "lee", "ana", remove=True)
        check("[share on] a reader cannot take off whom the owner added", isinstance(r, str) and "whoever added" in r
              and "ana" in W.THREADS.entry(tid)["shared"], r)
        r = sh(tid, "lee", "dana")
        check("[share on] sharing with the owner says who owns it", isinstance(r, str) and "owns this conversation" in r, r)
        r = sh(tid, "lee", "quin", remove=True)
        check("[share on] taking off someone not on the list says so", isinstance(r, str) and "not on" in r, r)
        r = sh(tid, "lee", "olga")
        check("[share on] sharing twice changes nothing", ppl(r)["olga"]["added_by"] == "lee"
              and W.THREADS.entry(tid)["shared"].count("olga") == 1)
        check("[share on] someone it is not shared with cannot", sh(tid, "quin", "pat") is None
              and "pat" not in W.THREADS.entry(tid)["shared"])
        r = sh(tid, "olga", "pat")
        check("[share on] and on again", isinstance(r, list) and ppl(r)["pat"]["added_by"] == "olga", r)
        r = sh(tid, "lee", "olga", remove=True)
        check("[share on] the one who added them takes them off", isinstance(r, list) and "olga" not in ppl(r), r)
        check("[share on] whom they added stays", "pat" in W.THREADS.entry(tid)["shared"])
        sh(tid, "lee", "olga")
        r = sh(tid, "dana", "lee", remove=True)
        check("[share on] the owner takes off anyone; whom they added stay, listed by who added them",
              isinstance(r, list) and "lee" not in ppl(r) and ppl(r)["olga"]["added_by"] == "lee", r)
        check("[share on] someone taken off cannot share any more", sh(tid, "lee", "quin") is None)
        r = sh(tid, "dana", "olga", remove=True)
        check("[share on] the owner takes off whom another added", isinstance(r, list) and "olga" not in ppl(r))
        e = W.THREADS.entry(tid)
        check("[share on] who added whom is forgotten with them", "olga" not in (e.get("shared_by") or {})
              and "lee" not in (e.get("shared_by") or {}), e.get("shared_by"))
        r = ppl(sh(tid, "dana", "pat", write=True))
        check("[share on] the owner lets someone a reader added continue", r["pat"]["write"])
        r = sh(tid, "olga", "pat", write=False)
        check("[share on] someone off the list cannot change it", r is None)
        sh(tid, "dana", "lee")
        r = sh(tid, "lee", "pat", write=False)
        check("[share on] nor can a reader make someone read-only again", isinstance(r, str) and "Only Dana" in r
              and "pat" in W.THREADS.entry(tid)["writers"], r)
        r = sh(tid, "lee", "pat", remove=True)
        check("[share on] nor take off whom another reader added", isinstance(r, str), r)

        # the web layer: the same rules, and the list for everyone it is shared with
        BODY[0] = {"thread": tid, "with": "olga"}
        out = as_user("lee", H._share)
        check("[share on] /share as a reader", "olga" in ppl(out.get("shared_with") or []), out)
        BODY[0] = {"thread": tid, "with": "quin", "write": True}
        out = as_user("lee", H._share)
        check("[share on] /share as a reader cannot let them continue", "Only Dana" in (out.get("error") or ""), out)
        BODY[0] = {"thread": tid, "with": "lee"}
        out = as_user("lee", H._share)
        check("[share on] /share with yourself", out.get("error") == "That is you.", out)
        W.THREADS.share(tid, "dana", "nora")
        BODY[0] = {"thread": tid, "with": "quin"}
        out = as_user("nora", H._share)
        check("[share on] /share by someone with no access to the dataset now: refused",
              out.get("error") == "No such conversation of yours.", out)
        out = as_user("quin", H._share)
        check("[share on] /share by someone it is not shared with: refused", out.get("error") == "No such conversation of yours.", out)
        v = as_user("lee", H._threads, {"thread": [tid]})
        check("[share on] a reader's view lists who has it and may share", v.get("can_share") and
              "olga" in ppl(v.get("shared_with") or []) and all("why" not in x and "why_code" not in x for x in v["shared_with"]), v)
        s = next((x for x in as_user("olga", H._threads, {"dataset": [DS]}).get("shared") or [] if x["thread"] == tid), None)
        check("[share on] the sidebar says a shared conversation can be shared on", s and s.get("can_share"), s)
        gv = as_user("dana", H._threads, {"thread": [tid]})
        check("[share on] the owner's view keeps the reasons", "why" in (gv.get("shared_with") or [{}])[0], gv.get("shared_with"))
    finally:
        W.THREADS._data.pop(tid, None)
        ACCESS.clear()
        ACCESS.update(saved)


def typing_line() -> None:
    """Who is typing in a group chat ("Sam is typing"): members who may ask are marked, members
    who may read see the names, nobody else sees anything; a mark goes after a few seconds
    without word, when its person stops, sends, or loses the right to ask, or leaves."""
    SCOPES["priya"] = SCOPES["dana"] = SCOPES["ana"] = dict(ONE)
    SCOPES["lee"] = WIDE
    ACCESS.update(priya=("deid", True), dana=("deid", False), ana=("deid", True), lee=("deid", True))
    out = H._group_new("priya", {"dataset": DS, "name": "Typing check", "level": "deid", "names": False,
                                 "people": [{"who": "dana"}, {"who": "ana", "role": "admin"}, {"who": "lee"}]})
    gid = out.get("thread")
    check("typing: a group to try it in", bool(gid), out)
    e = lambda: W.THREADS.entry(gid)  # noqa: E731

    def tell(user, on=True):
        BODY[0] = {"thread": gid, "on": on}
        return as_user(user, H._group_post, "typing")

    def seen(user, thread=None):
        W._TYPING_READ.clear()   # the 30-second read check, worked out afresh each time here
        return as_user(user, H._typing, {"thread": [thread or gid]}).get("typing")

    check("typing: lee joins as a viewer (wider permission groups)", G.role_of(e(), "lee") == "viewer", G.role_of(e(), "lee"))
    r = tell("dana")
    check("typing: a member who may ask is marked as typing", r == {"ok": True}, r)
    check("typing: the others see her name", seen("priya") == ["Dana"] and seen("ana") == ["Dana"], (seen("priya"), seen("ana")))
    check("typing: a viewer may read the group, so sees it too", seen("lee") == ["Dana"], seen("lee"))
    check("typing: never one's own name", seen("dana") == [], seen("dana"))
    r = tell("lee")
    check("typing: a viewer is never shown as typing", r == {"ok": False} and seen("priya") == ["Dana"], (r, seen("priya")))
    r = tell("olga")
    check("typing: someone outside the group: refused, as any group change", r.get("error") == "No such group chat.", r)
    check("typing: people outside the group see nobody typing", seen("olga") == [] and seen("sam") == [], (seen("olga"), seen("sam")))
    check("typing: no thread, or a thread that is no group: nothing",
          seen("priya", thread="nope") == [] and as_user("priya", H._typing, {}).get("typing") == [])
    def busy(user):
        W._TYPING_READ.clear()
        return as_user(user, H._typing, {"thread": [gid]}).get("busy")

    W.THREADS.claim(gid, "dana")
    try:
        check("typing: members are told an answer is being worked out", busy("priya") is True and busy("lee") is True,
              (busy("priya"), busy("lee")))
        check("typing: people outside the group are not", busy("olga") is None and busy("sam") is None)
    finally:
        W.THREADS.claim(gid, None)
    check("typing: and when it ends", busy("priya") is False)
    tell("ana")
    check("typing: two at once, by name", seen("priya") == ["Ana", "Dana"], seen("priya"))
    tell("ana", on=False)
    check("typing: stopping takes the name away at once", seen("priya") == ["Dana"], seen("priya"))

    def fake(question, dataset, username, allow_superuser, thread=None, model=None, source="live", group=None,
             shared=None):
        yield "answer", "ok"

    real_ask = W._ask_stream
    W._ask_stream = fake
    try:
        r = list(W.ask_stream("q", DS, "dana", False, gid))
    finally:
        W._ask_stream = real_ask
    check("typing: sending the question ends it", r == [("answer", "ok")] and seen("priya") == [], (r, seen("priya")))

    real_secs = W.TYPING_SECONDS
    W.TYPING_SECONDS = 0.2
    try:
        tell("dana")
        before = seen("priya")
        time.sleep(0.35)
        after = seen("priya")
    finally:
        W.TYPING_SECONDS = real_secs
    check("typing: gone after a few seconds without word", before == ["Dana"] and after == [], (before, after))

    tell("dana")
    was = ACCESS["priya"]
    ACCESS["priya"] = (None, False)
    try:
        check("typing: a member with no access now sees nobody typing", seen("priya") == [], seen("priya"))
    finally:
        ACCESS["priya"] = was
    ACCESS["dana"] = ("agg", False)
    try:
        r = tell("dana")
    finally:
        ACCESS["dana"] = ("deid", False)
    check("typing: a member whose access fell below the group's level: not marked, and the mark goes",
          r == {"ok": False} and seen("priya") == [], (r, seen("priya")))
    tell("dana")
    H._group_change("remove", gid, e(), "priya", {"thread": gid, "username": "dana"}, False)
    check("typing: someone removed from the group drops out at once", seen("priya") == [], seen("priya"))
    H._origin_ok = lambda: False
    try:
        r = tell("ana")
    finally:
        H._origin_ok = lambda: True
    check("typing: a request from another site: refused", "untrusted origin" in (r.get("error") or ""), r)
    check("typing: nothing written down", not any("typing" in p.name.lower() for p in Path(STATE).rglob("*")))
    # no copies of a group chat: its answers stay in the group, for every role
    before = len([t for t in W.THREADS.all_groups()]), sum(1 for _ in W.THREADS._data)
    BODY[0] = {"thread": gid}
    for user in ("priya", "ana", "lee"):
        r = as_user(user, H._clone)
        check(f"no Clone of a group chat ({user})", "cannot be copied" in (r.get("error") or ""), r)
    check("and nothing was copied", sum(1 for _ in W.THREADS._data) == before[1])
    H._group_change("delete", gid, e(), "priya", {"thread": gid, "confirm": True}, False)
    check("typing: a deleted group: nobody typing", seen("ana", thread=gid) == [])


# -- 4c. a shared conversation made a group chat (19 Dec 2026) -----------------------------------


def conv_trace(tid: str, user: str, q: str, level: str, at: float, details: bool = False, scope=None,
               group: str | None = None) -> str:
    import uuid

    i = uuid.uuid4().hex
    d = Path(STATE) / "traces" / tid
    d.mkdir(parents=True, exist_ok=True)
    data = {"id": i, "user": user, "thread": tid, "dataset": DS, "question": q, "answer": f"answer to {q}",
            "access_level": level, "details": details, "scope": scope if scope is not None else ALL,
            "started": at, "done": True}
    if group:
        data["group"] = group
    (d / f"{i}.json").write_text(json.dumps(data))
    return i


def converting() -> None:
    """A conversation shared with colleagues, made a group chat by its owner: the same
    conversation (its answers, the model's memory of them), so the group must cover every
    answer in it so far; the people on its share list join as the owner picks, or lose it."""
    conv = H._group_convert
    saved, saved_scopes = dict(ACCESS), dict(SCOPES)
    for u in ACCESS:
        SCOPES[u] = ALL
    t0 = time.time() - 600
    tid = f"conv-{int(time.time() * 1000)}"
    shared = ["ana", "olga", "sam"]

    def fresh():
        W.THREADS._data[tid] = {"user": "lee", "dataset": DS, "title": "Heart failure by age", "turns": 2,
                                "last": t0 + 60, "first": t0, "shared": list(shared), "writers": ["ana"],
                                "shared_by": {"ana": "lee", "olga": "lee", "sam": "olga"}, "saved": True}

    fresh()
    lee_q = conv_trace(tid, "lee", "How many have heart failure?", "deid", t0, details=True)
    ana_q = conv_trace(tid, "ana", "And by age?", "deid", t0 + 60, details=True)
    try:
        # who may, and when
        for who, label in (("ana", "someone who may continue it"), ("olga", "a reader"), ("pat", "a stranger")):
            check(f"[convert] only its owner, not {label}",
                  "Only a conversation of your own" in err(conv, who, {"thread": tid, "dry": True}))
        check("[convert] no such conversation: the same words",
              "Only a conversation of your own" in err(conv, "lee", {"thread": "nope", "dry": True}))
        W.THREADS._data["check-1"] = {"user": "lee", "dataset": DS, "kind": "check", "turns": 1, "last": t0}
        check("[convert] never a check", "Only a conversation of your own" in err(conv, "lee", {"thread": "check-1", "dry": True}))
        W.THREADS._data.pop("check-1", None)
        W.THREADS._data["nods"] = {"user": "lee", "dataset": None, "turns": 1, "last": t0}
        check("[convert] never one on no dataset", "on no dataset" in err(conv, "lee", {"thread": "nods", "dry": True}))
        W.THREADS._data.pop("nods", None)

        # what the window gets
        d = conv("lee", {"thread": tid, "dry": True})
        check("[convert] the window: the least level the answers allow, names needed", d["floor"] == {"level": "deid", "names": True}, d)
        check("[convert] the window: the most the owner may pick", d["max_level"] == "deid" and d["my_names"] is True, d)
        check("[convert] the window: who it is shared with, and who may continue it",
              [(p["username"], p["write"]) for p in d["people"]] == [("ana", True), ("olga", False), ("sam", False)], d)
        check("[convert] the window: every answer counted", d["turns"] == 2, d)

        good = {"thread": tid, "name": "Heart failure group", "level": "deid", "names": True, "seen": shared,
                "people": [{"who": "ana", "role": "member"}, {"who": "olga", "role": "viewer"}]}

        def unchanged(label):
            e = W.THREADS.entry(tid)
            check(f"[convert] {label}: nothing changed", not G.is_group(e) and e["shared"] == shared
                  and e["writers"] == ["ana"] and e.get("saved") is True, e)

        r = err(conv, "lee", dict(good, level="agg", names=False))
        check("[convert] not below the answers' level", "given at de-identified" in r and "cannot be lower" in r, r)
        unchanged("below the level")
        r = err(conv, "lee", dict(good, names=False))
        check("[convert] names on when an answer was given with names allowed", "has to show names" in r, r)
        unchanged("names off")
        r = err(conv, "lee", dict(good, level="phi"))
        check("[convert] never above the server's limit", "above this Ask server's limit" in r, r)
        r = err(conv, "lee", dict(good, seen=["ana", "olga"]))
        check("[convert] refused when the share list changed since the window opened", "changed while this window" in r, r)
        unchanged("share list changed")
        r = err(conv, "lee", dict(good, people=good["people"] + [{"who": "sam", "role": "member"}]))
        check("[convert] refused whole when someone listed may not be in it", r.startswith("Not changed.")
              and "Sam" in r and "aggregate" in r, r)
        unchanged("someone may not join")
        r = err(conv, "lee", dict(good, people=[{"who": "ana", "role": "owner"}]))
        check("[convert] nobody joins as a second owner", "admin, a member or a viewer" in r, r)
        unchanged("a second owner")

        # an answer being worked out in it, or one started meanwhile
        W.THREADS._claims[tid] = ("ana", time.time())
        r = err(conv, "lee", good)
        check("[convert] not while an answer is being worked out", "being worked out" in r, r)
        W.THREADS._claims.pop(tid, None)
        lock = W.THREADS.lock(tid)
        lock.acquire()
        try:
            r = err(conv, "lee", good)
            check("[convert] not while a question holds the conversation", "being worked out" in r, r)
        finally:
            lock.release()
        unchanged("a question holds it")
        real_build = G.from_conversation
        try:
            def late(e, *a, **k):
                raise AssertionError("must not be reached")
            G.from_conversation = late
            W.THREADS._data[tid]["turns"] = 3   # an answer came in after the answers were read
            r = err(W.THREADS.group_from, tid, "lee", {"turns": 2, "last": t0 + 60, "shared": shared}, lambda e: e)
            check("[convert] a new answer since the check: refused", "new answer came in" in r, r)
        finally:
            G.from_conversation = real_build
            W.THREADS._data[tid]["turns"] = 2

        # the owner's own access now limits it
        ACCESS["lee"] = ("agg", True)
        r = err(conv, "lee", {"thread": tid, "dry": True})
        check("[convert] the owner's access lowered below an answer: never", "above the most you can pick" in r, r)
        ACCESS["lee"] = ("deid", False)
        r = err(conv, "lee", {"thread": tid, "dry": True})
        check("[convert] the owner may no longer see names that answers were given with: never",
              "cannot show names" in r, r)
        ACCESS["lee"] = saved["lee"]
        SCOPES["lee"] = ONE
        r = err(conv, "lee", {"thread": tid, "dry": True})
        check("[convert] the owner's permission groups narrowed: never", "outside your permission groups" in r, r)
        SCOPES["lee"] = ALL

        # an answer by a colleague whose part in it ended since still counts: the model holds it
        quin_q = conv_trace(tid, "quin", "Any on dialysis?", "deid", t0 + 30, details=True, scope=ONE)
        check("[convert] a colleague's answer from before they were taken off still counts",
              len(W.answers_so_far(W.THREADS.entry(tid), tid)) == 3)
        # the turns copied into it (a Clone) count too
        W.THREADS._data[tid]["seed"] = [{"id": "s1", "q": "copied", "answer": "a", "at": 1, "by": "olga",
                                         "access_level": "deid", "details": True, "scope": ALL,
                                         "trace": {"id": "x"}}]
        check("[convert] the copied turns count", len(W.answers_so_far(W.THREADS.entry(tid), tid)) == 4)
        W.THREADS._data[tid]["seed"][0]["access_level"] = "phi"
        r = err(conv, "lee", {"thread": tid, "dry": True})
        check("[convert] a copied turn above what the owner may pick: never", "full access" in r, r)
        W.THREADS._data[tid]["seed"][0]["access_level"] = "deid"

        # made
        busy_before = W.THREADS.busy(tid)
        r = conv("lee", good)
        e = W.THREADS.entry(tid)
        check("[convert] made: the same conversation", r["thread"] == tid and G.is_group(e) and not busy_before, r)
        check("[convert] made: its owner owns the group", e["user"] == "lee" and G.role_of(e, "lee") == "owner"
              and r["group"]["role"] == "owner")
        check("[convert] made: the people as picked", G.members(e).keys() == {"lee", "ana", "olga"}
              and G.role_of(e, "ana") == "member" and G.role_of(e, "olga") == "viewer", e.get("members"))
        check("[convert] made: who was left off is no longer in it", "sam" not in G.members(e)
              and r["dropped"] == ["Sam"], r)
        check("[convert] made: no share list left", e["shared"] == [] and e["writers"] == []
              and "shared_by" not in e and "saved" not in e, e)
        g = e["group"]
        check("[convert] made: at the level and names picked, the owner's scope",
              (g["level"], g["names"], g["scope"]) == ("deid", True, ALL) and g["from_conversation"], g)
        check("[convert] made: its name, its answers kept", e["title"] == "Heart failure group" and e["turns"] == 2
              and e["last"] == t0 + 60, e)
        check("[convert] made: the others see it as new", G.unread(e, "ana") and not G.unread(e, "lee"))
        log = usage.group_events(tid)
        acts = sorted((x["action"], x["username"]) for x in log)
        check("[convert] the membership record says so", acts == [("added", "ana"), ("added", "olga"),
                                                                    ("made", None), ("removed", "sam")], acts)
        check("[convert] and where it came from", any(x["action"] == "made" and "from a conversation" in (x["detail"] or "")
                                                     for x in log), log)

        # it is a group chat now, everywhere
        check("[convert] no longer among its owner's own chats", all(t["thread"] != tid for t in W.THREADS.mine("lee", DS)))
        check("[convert] no longer under Shared", all(t["thread"] != tid for u in shared for t in W.THREADS.shared_with(u, DS)))
        check("[convert] among the group chats of each member", all(any(x == tid for x, _ in W.THREADS.groups_of(u, DS))
                                                                    for u in ("lee", "ana", "olga")))
        check("[convert] the share box refuses it", W.THREADS.share(tid, "lee", "pat") is None)
        check("[convert] roles", W.THREADS.role(tid, "ana") == "group-member" and W.THREADS.role(tid, "olga") == "group-viewer"
              and W.THREADS.role(tid, "sam") is None)
        check("[convert] never again", "Only a conversation of your own" in err(conv, "lee", {"thread": tid, "dry": True}))

        # the answers so far, for its members
        v = H._group_view(tid, "olga")
        ids = [t.get("id") for t in v["turns"] if not t.get("withheld")]
        check("[convert] a member reads the answers from before", {lee_q, ana_q, quin_q} <= set(ids) and v["withheld"] == 0, v.get("turns"))
        copied = next((t for t in v["turns"] if t.get("copied")), {})
        check("[convert] a copied turn's trace stays with the conversation it came from", copied and "trace" not in copied, copied)
        check("[convert] someone left off cannot open it", "No such conversation" in (H._group_view(tid, "sam").get("error") or ""))
        check("[convert] a member opens the owner's trace from before", W.group_trace(lee_q, "ana") is not None)
        check("[convert] and the taken-off colleague's", W.group_trace(quin_q, "olga") is not None)
        check("[convert] someone left off may not", W.group_trace(lee_q, "sam") is None)
        late_q = conv_trace(tid, "lee", "unmarked, after", "deid", time.time() + 5)
        check("[convert] an unmarked answer from after it was made is not the group's", W.group_trace(late_q, "ana") is None)
        marked = conv_trace(tid, "ana", "asked in the group", "deid", time.time() + 5, group=tid)
        check("[convert] an answer asked in the group is", W.group_trace(marked, "olga") is not None)
        ACCESS["olga"] = ("deid", False)
        check("[convert] a trace from before still needs what it was given at", W.group_trace(lee_q, "olga") is None)
        ACCESS["olga"] = saved["olga"]

        # asking in it: the group's rules now
        calls = []

        def fake(question, dataset, username, allow_superuser, thread=None, model=None, source="live", group=None,
                 shared=None):
            calls.append({"cap": identity.current_cap(), "group": group, "shared": shared, "user": username})
            yield "answer", "ok"

        real = W._ask_stream
        W._ask_stream = fake
        try:
            r = list(W.ask_stream("q", DS, "ana", False, tid))
            check("[convert] who could continue it asks as a member, at the group's level",
                  r == [("answer", "ok")] and calls[-1]["group"] and calls[-1]["shared"] is None
                  and calls[-1]["cap"] == ("deid", True), calls[-1:])
            r = next(iter(W.ask_stream("q", DS, "olga", False, tid)), None)
            check("[convert] a reader before is a viewer now: reads, does not ask", r and "viewer" in r[1], r)
        finally:
            W._ask_stream = real

        # a question let in as one in a shared conversation just before it was made a group chat
        bindir = Path(STATE) / "bin"
        bindir.mkdir(exist_ok=True)
        fake_cli = bindir / "claude"
        fake_cli.write_text("#!/bin/sh\nexit 3\n")
        fake_cli.chmod(0o755)
        real_path, real_valid = os.environ.get("PATH", ""), W.THREADS.valid
        os.environ["PATH"] = f"{bindir}:{real_path}"
        W.THREADS.valid = lambda *a, **k: True   # what was decided before the conversion
        try:
            r = list(W._ask_stream("q", DS, "ana", False, tid))
        finally:
            W.THREADS.valid = real_valid
            os.environ["PATH"] = real_path
        check("[convert] a question let in before it became a group chat is turned back",
              r == [("error", "This conversation just became a group chat. Ask your question again.")], r)
        check("[convert] and leaves it free", W.THREADS.busy(tid) is None and W.THREADS.lock(tid).acquire(blocking=False))
        W.THREADS.lock(tid).release()
    finally:
        ACCESS.clear()
        ACCESS.update(saved)
        SCOPES.clear()
        SCOPES.update(saved_scopes)
        W.THREADS._data.pop(tid, None)


def main() -> int:
    rules()
    tid = making()
    changing(tid)
    reading(tid)
    previews(tid)
    asking(tid)
    continuing()
    sharing_on()
    converting()
    ownership(tid)
    ledger(tid)
    deleting(tid)
    typing_line()
    print()
    print("ALL PASS" if not fails else f"{len(fails)} FAILED: " + "; ".join(fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
