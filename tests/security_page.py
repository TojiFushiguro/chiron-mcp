"""The Security tab and the checks' timer: Ask can only read what the checks found and leave
a request; the timer acts on a request's kind alone, keeps its own limits, never follows a
link, and keeps no check's output where Ask can read it.

    [read]     the results folder: runs, the run going now, the heartbeat; a link, a big file,
               broken JSON, an unknown suite and an odd name are left out or made plain
    [state]    each protection from its checks' latest complete results: held, failed or not
               checked; a stopped suite never hides an older complete result
    [alerts]   a failed protection, a timer that stopped, checks that are late (not in the
               first week, before the first Sunday)
    [request]  a request is one file, made exclusively, owner-only; one at a time; the limits
               (a full run at most every 6 hours, a quick one every 30 minutes); a stop with
               nothing going; a waiting request taken back
    [web]      admins only: the tab's data, Run and Stop refuse anyone else, and a form
    [timer]    deploy/security/checks.py: a request that is a link, a pipe, too big, a second
               name for another file or of an unknown kind is removed unread and never
               followed; the schedule; the limits equal Ask's; a suite's output is kept as
               names only; the commands carry their locks and no shell; a stop lets a suite
               clean up; a run cut off by a restart is recorded
    [page]     the tab is on the admin page, behind the admin flag, built from text only

Offline: no Docker, no database, no model.

    .venv/bin/python tests/security_page.py
"""

from __future__ import annotations

import importlib.util
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="security-page-"))
os.environ["CHIRON_MCP_SECURITY_DIR"] = str(TMP / "sec")
os.environ.setdefault("CHIRON_MCP_STATE_DIR", str(TMP / "state"))
os.environ["CHIRON_MCP_CALL_LOG"] = "0"

from chiron_mcp import security as S  # noqa: E402

fails: list[str] = []
passed = 0


def check(name: str, ok, detail="") -> None:
    global passed
    if ok:
        passed += 1
        print(f"PASS  {name}")
    else:
        fails.append(name)
        print(f"FAIL  {name}  {detail!r}"[:400])


def iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


NOW = datetime.now(timezone.utc)
SEC = TMP / "sec"
RES, REQ, RUNS = SEC / "results", SEC / "requests", SEC / "results" / "runs"


def run_file(rid: str, kind: str, started: datetime, suites: list, outcome="passed", by="schedule", **extra) -> Path:
    p = RUNS / f"{rid}.json"
    p.write_text(json.dumps(dict({"kind": kind, "by": by, "started": iso(started),
                                  "finished": iso(started + timedelta(minutes=10)), "outcome": outcome,
                                  "suites": suites}, **extra)))
    return p


def suite(name: str, ok: int, bad: int = 0, failed=None, complete=True) -> dict:
    return {"suite": name, "pass": ok, "fail": bad, "seconds": 3, "complete": complete,
            "failed": failed or ([] if not bad else ["a check"])}


def reset() -> None:
    import shutil
    shutil.rmtree(SEC, ignore_errors=True)
    for d in (RES, REQ, RUNS):
        d.mkdir(parents=True, exist_ok=True)


def beat(at: datetime | None = None) -> None:
    (RES / "heartbeat.json").write_text(json.dumps({"at": iso(at or NOW), "next_quick": iso(NOW + timedelta(hours=5)),
                                                    "next_full": iso(NOW + timedelta(days=3))}))


# ================================================================ [read]
print("# [read] the results folder")
import shutil  # noqa: E402

shutil.rmtree(SEC, ignore_errors=True)
check("[read] with no folder the tab says the checks are not set up", not S.enabled() and S.view()["enabled"] is False)
check("[read] and every protection is listed as not checked",
      [p["state"] for p in S.view()["protections"]] == ["unchecked"] * 14, len(S.view()["protections"]))
reset()
beat()
run_file("20261201T070000Z-quick", "quick", NOW - timedelta(hours=3), [suite("cli_walls", 95), suite("pins", 29)])
big = RUNS / "20261201T080000Z-quick.json"
big.write_text(json.dumps({"kind": "quick", "started": iso(NOW), "suites": [suite("pins", 1)], "pad": "x" * (S.MAX_FILE + 10)}))
(RUNS / "20261201T090000Z-quick.json").write_text("{not json")
outside = TMP / "outside.json"
outside.write_text(json.dumps({"kind": "full", "started": iso(NOW), "outcome": "passed", "suites": [suite("ask_e2e", 42)]}))
os.symlink(outside, RUNS / "20261201T100000Z-full.json")
run_file("20261201T110000Z-quick", "quick", NOW - timedelta(hours=2),
         [suite("made_up_suite", 3), suite("page_walls", 214, 1, failed=["x" * 500] + [f"n{i}" for i in range(40)])],
         by="rm -rf /; <script>")
(RUNS / "not-a-run-id.json").write_text(json.dumps({"kind": "quick", "started": iso(NOW), "suites": []}))
runs = S.runs()
ids = [r["id"] for r in runs]
check("[read] a run file that is a link is left out", "20261201T100000Z-full" not in ids, ids)
check("[read] a file over the size cap is left out", "20261201T080000Z-quick" not in ids, ids)
check("[read] broken JSON is left out", "20261201T090000Z-quick" not in ids, ids)
check("[read] a file not named like a run is left out", "not-a-run-id" not in ids, ids)
check("[read] the good runs are read, newest first", ids == ["20261201T110000Z-quick", "20261201T070000Z-quick"], ids)
r0 = runs[0]
check("[read] a suite the tab does not know is dropped", [s["suite"] for s in r0["suites"]] == ["page_walls"], r0["suites"])
check("[read] an odd name for who asked becomes 'someone'", r0["by"] == "someone", r0["by"])
names = r0["suites"][0]["failed"]
check("[read] at most 30 failed check names, each at most 200 characters",
      len(names) == 30 and max(len(n) for n in names) == 200, (len(names), max(len(n) for n in names)))
(RES / "current.json").write_text(json.dumps({"kind": "quick", "by": "boss", "started": iso(NOW), "updated": iso(NOW),
                                              "step": 3, "steps": 36, "suite": "cli_walls", "stopping": False}))
cur = S.current()
check("[read] the run going now is read", cur and cur["step"] == 3 and cur["suite"] == "cli_walls", cur)
(RES / "current.json").write_text(json.dumps({"kind": "quick", "suite": "../../etc/passwd", "step": "x"}))
cur = S.current()
check("[read] a suite name the tab does not know is not shown for the run going now", cur and cur["suite"] is None and cur["step"] == 0, cur)
os.unlink(RES / "current.json")

# ================================================================ [state]
print("\n# [state] each protection from its checks")
reset()
beat()
run_file("20261205T070000Z-quick", "quick", NOW - timedelta(hours=30), [suite("cli_walls", 95), suite("strict_tools", 40), suite("pins", 29),
                                                                     suite("page_walls", 214)])
run_file("20261206T070000Z-quick", "quick", NOW - timedelta(hours=6),
         [suite("cli_walls", 95), suite("pins", 28, 1, failed=["[floor] a package is older than its fix"])])
run_file("20261206T090000Z-quick", "quick", NOW - timedelta(hours=1),
         [suite("strict_tools", 3, 0, complete=False)], outcome="stopped", by="boss")
v = S.view()
P = {p["id"]: p for p in v["protections"]}
check("[state] a protection whose checks all ran and passed held", P["C3"]["state"] == "held", P["C3"]["state"])
check("[state] one whose checks that ran passed, while others have not run yet, is only partly checked",
      P["C4"]["state"] == "partly" and P["C4"]["not_run"] == 2, (P["C4"]["state"], P["C4"].get("not_run")))
check("[state] its count is from each check's latest complete result",
      P["C3"]["pass"] == 95 + 40, P["C3"]["pass"])
check("[state] a stopped suite does not hide the older complete result",
      next(s for s in P["C3"]["suites"] if s["suite"] == "strict_tools")["pass"] == 40, P["C3"]["suites"])
check("[state] a protection with a failed check failed", P["C14"]["state"] == "failed" and P["C14"]["fail"] == 1, P["C14"])
check("[state] the failed check's name is shown with it",
      any("[floor] a package is older than its fix" in s["failed"] for s in P["C14"]["suites"]), P["C14"]["suites"])
check("[state] a protection none of whose checks ran is not checked", P["C12"]["state"] == "unchecked", P["C12"]["state"])
check("[state] every protection names where each of its checks runs",
      all(s.get("where") and s.get("name") for p in v["protections"] for s in p["suites"]))
check("[state] the history lists runs without their suites' details",
      all(isinstance(r["suites"], int) for r in v["runs"]) and v["runs"][0]["outcome"] == "stopped", v["runs"][:1])

# ================================================================ [alerts]
print("\n# [alerts] what the red banner says")
check("[alerts] a failed protection is an alert", any("failed" in a for a in v["alerts"]), v["alerts"])
check("[alerts] no alert about the full checks in the first week", not any("full checks" in a for a in v["alerts"]), v["alerts"])
beat(NOW - timedelta(minutes=25))
v = S.view()
check("[alerts] a timer that stopped is an alert", any("timer" in a for a in v["alerts"]) and v["timer"]["ok"] is False, v["alerts"])
reset()
beat()
run_file("20261101T070000Z-quick", "quick", NOW - timedelta(days=12), [suite("cli_walls", 95)])
v = S.view()
check("[alerts] checks that stopped finishing are an alert", any("No check has finished" in a for a in v["alerts"]), v["alerts"])
check("[alerts] and full checks that never finished, after the first week",
      any("full checks have not finished" in a for a in v["alerts"]), v["alerts"])
reset()
beat()
run_file("20261206T070000Z-quick", "quick", NOW - timedelta(hours=2), [], outcome="error", note="Ask's container is not running")
v = S.view()
check("[alerts] a run that could not finish is an alert, with why", any("Ask's container is not running" in a for a in v["alerts"]), v["alerts"])

# ================================================================ [request]
print("\n# [request] an admin's click")
reset()
beat()
out = S.request("quick", "boss")
req = REQ / "run.json"
check("[request] a run request is one file", out.get("ok") and req.exists(), out)
body = json.loads(req.read_text())
check("[request] it holds the kind, who asked and when, nothing else", set(body) == {"kind", "by", "at"} and body["kind"] == "quick", body)
check("[request] only its owner can read it", (req.stat().st_mode & 0o077) == 0, oct(req.stat().st_mode))
check("[request] no temporary file is left beside it", sorted(p.name for p in REQ.iterdir()) == ["run.json"], list(REQ.iterdir()))
out = S.request("full", "boss")
check("[request] a second request while one waits is refused", "error" in out and json.loads(req.read_text())["kind"] == "quick", out)
out = S.request("stop", "boss")
check("[request] Stop before the run starts takes the request back", out.get("cancelled") and not req.exists(), out)
S.request("quick", "boss")
_pending, _current = S.pending, S.current
calls_c = []
def _took_it():                       # the timer takes the request and starts as Stop is pressed
    calls_c.append(1)
    return None if len(calls_c) == 1 else {"kind": "quick", "by": "boss", "step": 1, "steps": 3}
S.current = _took_it
S.pending = lambda: (os.unlink(req) if req.exists() else None, {"kind": "quick", "by": "boss", "at": None})[1]
out = S.request("stop", "boss")
S.pending, S.current = _pending, _current
check("[request] Stop as the timer takes the request stops the run (never says it was taken back)",
      out.get("ok") and not out.get("cancelled") and (REQ / "stop.json").exists(), out)
os.unlink(REQ / "stop.json")
check("[request] Stop with nothing going or waiting is refused", "error" in S.request("stop", "boss"))
check("[request] an unknown kind is refused", "error" in S.request("everything; rm -rf /", "boss") and not req.exists())
run_file("20261206T070000Z-quick", "quick", NOW - timedelta(minutes=10), [suite("cli_walls", 95)])
ok, why = S.may_run("quick")
check("[request] a quick run within 30 minutes of the last is refused, saying when", not ok and "again in" in why, why)
check("[request] a full run is still allowed then", S.may_run("full")[0])
run_file("20261206T020000Z-full", "full", NOW - timedelta(hours=5), [suite("ask_e2e", 42)])
ok, why = S.may_run("full")
check("[request] a full run within 6 hours of the last is refused", not ok and "full" in why, why)
(RES / "current.json").write_text(json.dumps({"kind": "full", "by": "boss", "started": iso(NOW), "step": 1, "steps": 3}))
check("[request] nothing is asked for while a run is going", S.may_run("quick") == (False, "A run is going now."))
out = S.request("stop", "boss")
check("[request] Stop during a run leaves a stop request", out.get("ok") and (REQ / "stop.json").exists(), out)
check("[request] a second Stop is refused, not stacked", "error" in S.request("stop", "boss"))
check("[request] the name kept for who asked is plain text", json.loads((REQ / "stop.json").read_text())["by"] == "boss")
os.unlink(RES / "current.json")

# ================================================================ [web]
print("\n# [web] admins only")
from chiron_mcp import webapp as W  # noqa: E402

reset()
beat()
SUPER = {"boss"}
W.user_info = lambda u, su=False: {"username": u, "superuser": u in SUPER, "datasets": []}
W.Handler._who = lambda self: (self.headers.get("X-Test-User") or None, False)
srv = ThreadingHTTPServer(("127.0.0.1", 0), W.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_address[1]}"


def call(method: str, path: str, user: str | None = None, body: bytes | None = None, headers: dict | None = None):
    h = dict(headers or {})
    if user:
        h["X-Test-User"] = user
    req = urllib.request.Request(BASE + path, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, {}


st, d = call("GET", "/usage/security.json", "boss")
check("[web] an admin gets the tab's data", st == 200 and len(d.get("protections") or []) == 14, (st, list(d)[:5]))
st, d = call("GET", "/usage/security.json", "pat")
check("[web] anyone else gets a refusal and no data", "error" in d and "protections" not in d, d)
st, d = call("GET", "/usage/security.json", None)
check("[web] with no session, nothing", "error" in d and "protections" not in d, d)
JS = {"Content-Type": "application/json"}
st, d = call("POST", "/usage/security/run", "pat", b'{"kind": "quick"}', JS)
check("[web] Run refuses anyone but an admin", "error" in d and not (REQ / "run.json").exists(), d)
st, d = call("POST", "/usage/security/run", "boss", b'{"kind": "quick"}', {"Content-Type": "text/plain"})
check("[web] Run refuses a body a form could send", "error" in d and not (REQ / "run.json").exists(), d)
st, d = call("POST", "/usage/security/run", "boss", b'{"kind": "quick"}', dict(JS, Origin="https://evil.example"))
check("[web] Run refuses another site", "error" in d and not (REQ / "run.json").exists(), d)
st, d = call("POST", "/usage/security/run", "boss", b'{"kind": "quick"}', JS)
check("[web] an admin's Run leaves the request and gets the new view",
      d.get("ok") and (REQ / "run.json").exists() and (d.get("view") or {}).get("pending", {}).get("kind") == "quick", d.get("error"))
st, d = call("POST", "/usage/security/stop", "pat", b"{}", JS)
check("[web] Stop refuses anyone but an admin", "error" in d and (REQ / "run.json").exists(), d)
st, d = call("POST", "/usage/security/stop", "boss", b"{}", JS)
check("[web] an admin's Stop takes a waiting request back", d.get("cancelled") and not (REQ / "run.json").exists(), d)
st, d = call("GET", "/usage.json", "boss")
check("[web] the usage data tells the page to show the tab to an admin", d.get("security") is True, d.get("security"))
st, d = call("GET", "/usage.json", "pat")
check("[web] and not to anyone else", d.get("security") is False, d.get("security"))
srv.shutdown()

# ================================================================ [timer]
print("\n# [timer] deploy/security/checks.py")
os.environ["ASK_CHECKS_STATE"] = str(TMP / "timer")
spec = importlib.util.spec_from_file_location("checks", ROOT / "deploy" / "security" / "checks.py")
C = importlib.util.module_from_spec(spec)
spec.loader.exec_module(C)
C.folders()
TREQ = C.REQUESTS

check("[timer] the limits are Ask's own", C.FULL_EVERY == S.FULL_EVERY and C.QUICK_EVERY == S.QUICK_EVERY,
      (C.FULL_EVERY, C.QUICK_EVERY))
import re as _re  # noqa: E402
_go = (ROOT / "deploy" / "security" / "checks.py").read_text()
runs_these = set(_re.findall(r'\("(live_[a-z_]+)", lambda', _go)) | set(C.IMAGE_SUITES) | {"code_tool_box"} \
    | {q[0] for q in C.QUESTION_SUITES}
known = set(S.CHECKS["suites"])
check("[timer] every suite the timer runs is one the tab knows, and the other way round (none dropped, none missing)",
      runs_these == known, (sorted(runs_these - known), sorted(known - runs_these)))
check("[timer] every one of them is behind at least one protection",
      known == {x for p in S.CHECKS["protections"] for x in p["suites"]},
      sorted(known - {x for p in S.CHECKS["protections"] for x in p["suites"]}))
check("[timer] and the quick ones are those that cost nothing",
      {k for k, v in S.CHECKS["suites"].items() if v["in"] == "full"} == {q[0] for q in C.QUESTION_SUITES})
check("[timer] the requests folder is for its owner only", (TREQ.stat().st_mode & 0o077) == 0, oct(TREQ.stat().st_mode))
check("[timer] the logs folder (answers' text) is for its owner only", (C.LOGS.stat().st_mode & 0o077) == 0)
(TREQ / "run.json").write_text(json.dumps({"kind": "full", "by": "boss"}))
got = C.take_request("run.json")
check("[timer] a good request is taken, and removed", got == {"kind": "full", "by": "boss"} and not (TREQ / "run.json").exists(), got)
secret = TMP / "secret.txt"
secret.write_text('{"kind": "full", "by": "boss"}')
os.symlink(secret, TREQ / "run.json")
got = C.take_request("run.json")
check("[timer] a request that is a link is never followed, and the link is removed",
      got is None and not os.path.lexists(TREQ / "run.json") and secret.exists(), got)
os.link(secret, TREQ / "run.json")
os.utime(secret, (time.time() - 120, time.time() - 120))
got = C.take_request("run.json")
check("[timer] a second name for another file is not read, and is removed",
      got is None and secret.exists() and not os.path.lexists(TREQ / "run.json"), got)
(TREQ / ".run.json.1").write_text(json.dumps({"kind": "quick", "by": "boss"}))
os.link(TREQ / ".run.json.1", TREQ / "run.json")    # Ask between linking and tidying up
got = C.take_request("run.json")
check("[timer] a request caught between Ask's two steps waits for the next tick", got is None and (TREQ / "run.json").exists(), got)
os.unlink(TREQ / ".run.json.1")
got = C.take_request("run.json")
check("[timer] and is taken then", got == {"kind": "quick", "by": "boss"} and not (TREQ / "run.json").exists(), got)
_ = [os.unlink(TREQ / "run.json") if os.path.lexists(TREQ / "run.json") else None]
os.mkfifo(TREQ / "run.json")
t0 = time.monotonic()
got = C.take_request("run.json")
check("[timer] a pipe in its place does not hold the timer up, and is removed",
      got is None and time.monotonic() - t0 < 2 and not os.path.lexists(TREQ / "run.json"), got)
(TREQ / "run.json").write_text(json.dumps({"kind": "full", "by": "boss", "pad": "x" * 5000}))
check("[timer] a request over 4 KB is not read", C.take_request("run.json") is None and not (TREQ / "run.json").exists())
for bad in ({"kind": "everything"}, {"kind": "stop"}, ["full"], {"kind": "full; reboot"}):
    (TREQ / "run.json").write_text(json.dumps(bad))
    if C.take_request("run.json") is not None:
        check("[timer] a request of an unknown kind is not acted on", False, bad)
        break
else:
    check("[timer] a request of an unknown kind is not acted on", True)
(TREQ / "run.json").write_text(json.dumps({"kind": "quick", "by": "$(reboot)"}))
check("[timer] an odd name for who asked is kept as 'someone'", C.take_request("run.json") == {"kind": "quick", "by": "someone"})

# what else Ask leaves in its requests folder does not pile up
old_t = time.time() - 120
(TREQ / "junk.bin").write_bytes(b"x" * 1000)
(TREQ / "a-dir").mkdir()
(TREQ / "a-dir" / "inside").write_text("x")
keep = TMP / "keep-me.txt"
keep.write_text("not Ask's")
os.symlink(keep, TREQ / "a-link")
for n in ("junk.bin", "a-dir", "a-link"):
    os.utime(TREQ / n, (old_t, old_t), follow_symlinks=False)
(TREQ / ".run.fresh.tmp").write_text("{}")   # being written right now
C.sweep_requests()
left = sorted(p.name for p in TREQ.iterdir())
check("[timer] anything else in the requests folder is removed after a minute, a link without following it",
      left == [".run.fresh.tmp"] and keep.read_text() == "not Ask's", left)
os.unlink(TREQ / ".run.fresh.tmp")

SUN = datetime(2026, 12, 20, 7, 30, tzinfo=timezone.utc)   # a Sunday
MON = datetime(2026, 12, 21, 7, 30, tzinfo=timezone.utc)
check("[timer] on Sunday night the full checks are due", C.due(SUN, []) == "full")
check("[timer] on the other nights the quick ones", C.due(MON, []) == "quick")
check("[timer] a night the server missed is not made up later in the day", C.due(MON.replace(hour=13), []) is None)
check("[timer] nothing is due before 07:00", C.due(MON.replace(hour=6, minute=59), []) is None)
ran = [{"kind": "quick", "started": iso(MON.replace(minute=1))}]
check("[timer] a night's run is not started twice", C.due(MON, ran) is None)
check("[timer] a quick run on Sunday does not stand in for the full ones",
      C.due(SUN, [{"kind": "quick", "started": iso(SUN.replace(minute=1))}]) == "full")
check("[timer] the next runs are on the right days",
      C.next_of("full", MON).weekday() == 6 and C.next_of("quick", SUN).weekday() == 0)
check("[timer] a full run within 6 hours is refused, a quick one after 30 minutes is not",
      C.allowed("full", MON, [{"kind": "full", "started": iso(MON - timedelta(hours=5))}]) != ""
      and C.allowed("quick", MON, [{"kind": "quick", "started": iso(MON - timedelta(minutes=31))}]) == "")

out = "PASS  [a] one  (12)\nFAIL  [b] two  said 4,512 patients named Ann\nFAIL\tthree\tdetail\nFAIL  " + "y" * 300 + "\nNOTE  x\n"
n_pass, failed = C.parse_output(out)
check("[timer] a suite's output is kept as counts and names only (no detail, no figure)",
      n_pass == 1 and failed[:2] == ["[b] two", "three"] and all("4,512" not in f and "Ann" not in f for f in failed), failed)
check("[timer] a name is at most 200 characters", len(failed[2]) == 200, len(failed[2]))

src = (ROOT / "deploy" / "security" / "checks.py").read_text()
check("[timer] no command goes through a shell", "shell=True" not in src and "os.system" not in src and "os.popen" not in src)
cmd = C.image_suite("cli_walls", "sha256:abc")("n")
check("[timer] an image suite runs with no network, no Linux powers and no way to gain any",
      all(x in cmd for x in ("--network", "none", "--cap-drop", "ALL", "no-new-privileges:true", "--rm")) and cmd[0] == "docker", cmd)
check("[timer] nothing of the server's is laid over an image suite", "-v" not in cmd)
keys = [x for x in cmd + C.image_suite("cli_walls", "sha256:abc")("n") if x.startswith("DJANGO_SECRET_KEY=")]
check("[timer] an image suite gets a key of its own, made for it and thrown away (never the server's)",
      len(keys) == 2 and keys[0] != keys[1] and all(len(k) > 40 for k in keys), len(keys))
check("[timer] and databases at an address that leads nowhere", all(
    ("CHIRON_MCP_METADATA_DB=" + C.NOWHERE_DB) in c and ("CHIRON_MCP_WAREHOUSE_URL=" + C.NOWHERE_DB) in c
    for c in (cmd,)) and "127.0.0.1:1/" in C.NOWHERE_DB)
env_reads = [line for line in src.splitlines() if '".env"' in line]
check("[timer] of the server's settings file it keeps one line, the web path (BASE_PATH), and passes nothing on",
      len(env_reads) == 1 and 'if line.startswith("BASE_PATH="):' in src, env_reads)
pins = C.image_suite("pins", "sha256:abc")("n")
check("[timer] the pins suite gets only the image recipes, read-only",
      all(pins[i + 1].endswith(":ro") and any(r in pins[i + 1] for r in C.RECIPES) for i, x in enumerate(pins) if x == "-v"), pins)
q = C.question_suite("ask_e2e.py", [], {"ASK_E2E_WORKERS": "1"})("n")
check("[timer] the real questions run in a short-lived copy of Ask, removed after, the live one untouched",
      q[:6] == ["docker", "compose", "run", "--rm", "--no-deps", "-T"] and "ask" in q and "exec" not in q, q[:12])
check("[timer] and as the test dataset", "TEST_DATASET=" + C.DATASET in q)

# the wrapper a question suite runs in: a stop ends it like Ctrl-C, so its clean-up runs
probe = TMP / "probe.py"
mark = TMP / "cleaned"
probe.write_text("import time, pathlib\ntry:\n    time.sleep(30)\nfinally:\n    pathlib.Path(%r).write_text('yes')\n" % str(mark))
p = subprocess.Popen([sys.executable, "-c", C.STOPPABLE, str(probe)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(1.5)
p.send_signal(signal.SIGTERM)
p.wait(timeout=10)
check("[timer] a stop lets a suite run its own clean-up", mark.exists())

# a run cut off by a restart, and a request picked up by the next tick (no Docker: stand-ins)
calls = []
C.docker = lambda *a, **k: (calls.append(a), subprocess.CompletedProcess(a, 0, "", ""))[1]
started = []
C.Run.go = lambda self: (started.append((self.kind, self.by)), {"outcome": "passed", "suites": [], "note": ""})[1]
(C.RESULTS / "current.json").write_text(json.dumps({"kind": "full", "by": "schedule", "started": iso(NOW - timedelta(hours=1)),
                                                    "updated": iso(NOW - timedelta(minutes=50)), "step": 4, "steps": 36}))
(TREQ / "run.json").write_text(json.dumps({"kind": "quick", "by": "boss"}))
C.tick()
cut = [json.loads(p.read_text()) for p in C.RUNS.glob("*.json")]
check("[timer] a run cut off by a restart is recorded as one that could not finish",
      len(cut) == 1 and cut[0]["outcome"] == "error" and not (C.RESULTS / "current.json").exists(), cut)
check("[timer] its leftover containers are looked for", any(a[:2] == ("ps", "-aq") for a in calls), calls[:3])
check("[timer] the next tick takes an admin's request", started == [("quick", "boss")], started)
hb = json.loads((C.RESULTS / "heartbeat.json").read_text())
check("[timer] the heartbeat says when it ran and what comes next", hb.get("at") and hb.get("next_full") and hb.get("next_quick"), hb)
check("[timer] results are readable by Ask, written whole", oct((C.RESULTS / "heartbeat.json").stat().st_mode & 0o777) == "0o644"
      and not list(C.RESULTS.glob(".*.tmp")))

# ================================================================ [page]
print("\n# [page] the admin page")
page = (ROOT / "chiron_mcp" / "webui" / "usage.html").read_text()
check("[page] the Security tab is on the admin page, hidden until the server says the viewer is an admin",
      'id="tab-security"' in page and "toggle('hide', !(d && d.security))" in page)
script = page[page.index("// ---- security"):page.index("// ---- loading")]
check("[page] the tab builds everything from text (no HTML from the data)",
      "innerHTML" not in script and "insertAdjacentHTML" not in script and "outerHTML" not in script)
check("[page] Run and Stop are sent as JSON (which no form can send)",
      "'Content-Type': 'application/json'" in script and "usage/security/' + action" in script)
check("[page] a full run asks first: it costs money", "SEC_CONFIRM" in script and "about 60 cents" in script)

shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{passed} passed" + (f", {len(fails)} FAILED: " + "; ".join(fails) if fails else ", ALL PASS"))
sys.exit(1 if fails else 0)
