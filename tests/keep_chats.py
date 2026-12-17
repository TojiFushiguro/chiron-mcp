"""Each person keeps their latest chats on each dataset (CHIRON_MCP_KEEP_CHATS, 50 on the Docker
stack): a new chat beyond the limit removes the oldest by its last question, as if the person
had deleted it (the conversation, its answers' traces and files, its patient groups). A chat
they saved, one shared with anyone, a group chat, a team-question check and one being answered
are never removed; chats on another dataset don't count. Only the owner saves or unsaves. The
page is warned which chat goes next (going_next) and learns what went (removed_for).

In-process, a throwaway state folder, no model, no database:

    .venv/bin/python tests/keep_chats.py

Exit code 0 means every check held.
"""

import os
import sys
import tempfile
import time
from pathlib import Path

STATE = Path(tempfile.mkdtemp(prefix="keep-chats-"))
os.environ["CHIRON_MCP_STATE_DIR"] = str(STATE)
os.environ["CHIRON_MCP_KEEP_CHATS"] = "5"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from chiron_mcp import webapp as W  # noqa: E402

fails: list[str] = []


def check(name: str, ok: bool, detail="") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {str(detail)[:200]}", flush=True)
    if not ok:
        fails.append(name)


T = W.THREADS
root = W._trace_root()
check("the limit is read from the setting", W.KEEP_CHATS == 5, W.KEEP_CHATS)


def chat(tid: str, user: str, last: float, dataset: str = "synthea-10k", **extra) -> None:
    """A conversation as an answer leaves it, with a trace folder and a code file."""
    T.touch(tid, user, dataset, question=f"question {tid}")
    with T._guard:
        T._data[tid]["last"] = last
        T._data[tid].update(extra)
        T._save()
    d = root / W.tracing._safe(tid) / ("code-" + "a" * 32)
    d.mkdir(parents=True, exist_ok=True)
    (d / "r1-chart.html").write_text("x")


DS = "synthea-10k"


def ids(gone: list) -> list:
    return [g["thread"] for g in gone]


now = time.time()
# ann: 8 ordinary chats (oldest first), plus one saved, one shared, one a colleague may write in,
# a group chat and a check, all older than every ordinary one
for i in range(8):
    chat(f"ann-{i}", "ann", now - 1000 + i)
chat("ann-saved", "ann", now - 5000, saved=True)
chat("ann-shared", "ann", now - 5000, shared=["bob"])
chat("ann-writer", "ann", now - 5000, writers=["bob"])
chat("ann-group", "ann", now - 5000, kind="group", group={"level": "deid"})
chat("ann-check", "ann", now - 5000, kind="check")
# bob: 3 chats, under the limit
for i in range(3):
    chat(f"bob-{i}", "bob", now - 3000 + i)

# another dataset: ann's 2 chats there never count toward this one's limit
chat("ann-other-0", "ann", now - 9000, dataset="synthea-100k")
chat("ann-other-1", "ann", now - 9000, dataset="synthea-100k")
check("the page is warned which chats a new chat would remove", T.going_next("ann", DS) == {"ann-0", "ann-1", "ann-2", "ann-3"},
      sorted(T.going_next("ann", DS)))
check("the list marks them", {t["thread"] for t in T.mine("ann", DS) if t.get("goes_next")} == {"ann-0", "ann-1", "ann-2", "ann-3"})
full = T.trim("ann", DS)
gone = ids(full)
check("the oldest chats beyond the limit go, oldest first", gone == ["ann-0", "ann-1", "ann-2"], gone)
check("what went comes with its title, for the page's notice", full[0].get("title") == "question ann-0", full[:1])
check("chats on another dataset are not touched", "ann-other-0" in T._data and "ann-other-1" in T._data)
check("at the limit, the oldest is the one a new chat would remove", T.going_next("ann", DS) == {"ann-3"}, sorted(T.going_next("ann", DS)))
left = sorted(tid for tid, t in T._data.items() if t.get("user") == "ann")
check("the 5 latest ordinary chats stay", all(f"ann-{i}" in left for i in range(3, 8)), left)
check("a saved chat stays, however old", "ann-saved" in left)
check("a chat shared with anyone stays (it is a colleague's too)", "ann-shared" in left and "ann-writer" in left)
check("a group chat and a check are never counted", "ann-group" in left and "ann-check" in left)
check("a removed chat's traces and files are deleted",
      not (root / "ann-0").exists() and (root / "ann-3").exists(), sorted(p.name for p in root.iterdir())[:6])
check("the page learns which went", T.removed_for("ann") == ["ann-0", "ann-1", "ann-2"], T.removed_for("ann"))
check("nobody else's chats are touched", ids(T.trim("bob", DS)) == [] and all(f"bob-{i}" in T._data for i in range(3)))
check("nothing more goes while at the limit", ids(T.trim("ann", DS)) == [])

# saving
check("only the owner saves a chat", T.set_saved("ann-3", "bob", True) is False and not T._data["ann-3"].get("saved"))
check("the owner saves one", T.set_saved("ann-3", "ann", True) is True and T._data["ann-3"].get("saved") is True)
check("a group chat is not saved this way", T.set_saved("ann-group", "ann", True) is False)
chat("ann-new", "ann", now)
gone = ids(T.trim("ann", DS))
check("a saved chat does not count: one more fits without removing any", gone == [], gone)
chat("ann-new2", "ann", now + 0.5)
gone = ids(T.trim("ann", DS))
check("the next one beyond the limit removes the oldest unsaved chat, not the saved one", gone == ["ann-4"], gone)
check("unsaving makes it count again", T.set_saved("ann-3", "ann", False) is True and "saved" not in T._data["ann-3"])
gone = ids(T.trim("ann", DS))
check("then the oldest goes", gone == ["ann-3"], gone)
check("the list says which are saved", any(t.get("saved") for t in T.mine("ann") if t["thread"] == "ann-saved")
      and not any(t.get("saved") for t in T.mine("ann") if t["thread"] == "ann-6"))

# a chat being answered is never removed
chat("ann-x", "ann", now + 1)
counted = sorted((t["last"], tid) for tid, t in T._data.items() if t.get("user") == "ann" and t.get("dataset") == DS
                 and not t.get("kind") and not t.get("saved") and not t.get("shared") and not t.get("writers"))
oldest, following = counted[0][1], counted[1][1]
with T._guard:
    T._running[oldest] = (None, {}, "ann", now)
gone = ids(T.trim("ann", DS))
check("a chat being answered is never removed: the next oldest goes instead", gone == [following], (oldest, gone))
with T._guard:
    T._running.pop(oldest, None)

# the record of removed chats survives a restart
T2 = W._Threads()
check("the removed list survives a restart", T2.removed_for("ann")[:3] == ["ann-0", "ann-1", "ann-2"], T2.removed_for("ann"))

# switched off: nothing goes
W.KEEP_CHATS = 0
for i in range(10):
    chat(f"carl-{i}", "carl", now + i)
check("with the limit off, every chat stays", ids(T.trim("carl", DS)) == [])

print(f"\n{'ALL PASS' if not fails else str(len(fails)) + ' FAILED: ' + ', '.join(fails)}")
raise SystemExit(1 if fails else 0)
