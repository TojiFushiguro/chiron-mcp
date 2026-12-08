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
    check("deid person reads and asks in a deid group", G.standing(g, "deid", False, ALL, cov) == {"read": True, "ask": True, "why": None})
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
          c["can_read"] and not c["can_ask"] and "more patients" in c["why"], c)
    SCOPES["sam"] = dict(ONE)
    c = H._group_check("priya", {"dataset": DS, "level": "agg", "who": "sam"})
    check("checking a person: fine at aggregate with the same patients", c["can_read"] and c["can_ask"], c)
    SCOPES["sam"] = ALL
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
    check("deleting asks first, and says how many lose it", "4 people lose" in (out.get("confirm") or ""), out)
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
    check("and no traces", W.group_trace(t2, "lee") is None)
    check("still in the group", "lee" in W.THREADS.entry(tid)["members"])
    s = W.group_summary(tid, W.THREADS.entry(tid), "lee")
    check("listed as no access now", not s["can_read"] and not s["can_ask"], s)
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

    def fake(question, dataset, username, allow_superuser, thread=None, model=None, source="live", group=None):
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


def main() -> int:
    rules()
    tid = making()
    changing(tid)
    reading(tid)
    asking(tid)
    ownership(tid)
    ledger(tid)
    deleting(tid)
    print()
    print("ALL PASS" if not fails else f"{len(fails)} FAILED: " + "; ".join(fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
