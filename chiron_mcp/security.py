"""The Security tab of the admin page: what the server's own checks found, and a way for an
admin to ask for a run.

The checks never run inside Ask. A timer on the server (deploy/security/checks.py, started
every minute by systemd) runs them in short-lived containers of their own and writes what
they found into a results folder that Ask can only read (mounted read-only). Ask's part:

  read      the results folder: the runs (one file each), the run going now, the timer's
            heartbeat. Every file is size-capped and read without following links; what the
            page gets is counts, suite names and check names, never a check's output.
  request   an admin's "Run quick checks", "Run full checks" or "Stop" becomes one small file
            in the requests folder: {"kind": "quick" | "full" | "stop", "by": username, "at"}.
            The timer acts on the kind only (the name is kept for the history, as text) and
            keeps its own limits: one run at a time, a full run at most every FULL_EVERY, a
            quick one at most every QUICK_EVERY. Ask applies the same limits first, so a
            refused click says why.

Nothing here starts a process, reaches the network or the database, or writes anywhere but
the requests folder.

    CHIRON_MCP_SECURITY_DIR   the folder holding results/ and requests/ (in the container:
                              /security). Unset: the tab says the checks are not set up.
"""

from __future__ import annotations

import json
import os
import re
import stat
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

# The same limits as deploy/security/checks.py (tests/security_page.py holds them equal).
FULL_EVERY = timedelta(hours=6)
QUICK_EVERY = timedelta(minutes=30)
# The timer ticks every minute; a heartbeat older than this means it is not running.
TIMER_LATE = timedelta(minutes=10)
# A protection not checked for this long is called out, even if it held.
QUICK_LATE, FULL_LATE = timedelta(hours=36), timedelta(days=8)

MAX_FILE = 256 * 1024
MAX_RUNS = 60
KINDS = ("quick", "full")
_ID = re.compile(r"^\d{8}T\d{6}Z(-[a-z]+)?$")

CHECKS = json.loads((Path(__file__).with_name("security_checks.json")).read_text())


def folder() -> Path | None:
    raw = os.environ.get("CHIRON_MCP_SECURITY_DIR") or ""
    return Path(raw) if raw.strip() else None


def enabled() -> bool:
    """The timer has run here at least once (an empty folder Docker made for the mount, on a
    server where the checks were never set up, does not count)."""
    f = folder()
    return bool(f and ((f / "results" / "heartbeat.json").is_file() or (f / "results" / "runs").is_dir()))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _when(text) -> datetime | None:
    """A time the timer wrote (ISO 8601, UTC), or None."""
    if not isinstance(text, str) or len(text) > 40:
        return None
    try:
        t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _iso(t: datetime | None) -> str | None:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if t else None


def _read(path: Path) -> dict | None:
    """A JSON object from a file the timer wrote: a regular file, not a link, at most
    MAX_FILE bytes. Anything else is treated as absent."""
    try:
        fd = os.open(str(path), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_FILE:
            return None
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            data = json.loads(fh.read(MAX_FILE + 1).decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    finally:
        if fd >= 0:
            os.close(fd)
    return data if isinstance(data, dict) else None


def _text(v, cap: int = 200) -> str:
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(v if v is not None else ""))[:cap]


def _int(v) -> int:
    try:
        return max(0, int(v))
    except (TypeError, ValueError):
        return 0


def _who(v) -> str:
    """The name the timer kept for who asked: "schedule" or a username, as plain text."""
    v = _text(v, 80)
    return v if re.fullmatch(r"[A-Za-z0-9@._+-]{1,80}", v) else "someone"


def _suite(raw) -> dict | None:
    if not isinstance(raw, dict) or raw.get("suite") not in CHECKS["suites"]:
        return None
    failed = raw.get("failed") if isinstance(raw.get("failed"), list) else []
    return {"suite": raw["suite"], "pass": _int(raw.get("pass")), "fail": _int(raw.get("fail")),
            "seconds": _int(raw.get("seconds")), "complete": raw.get("complete") is True,
            "failed": [_text(x) for x in failed[:30]], "note": _text(raw.get("note"), 160) or None}


def runs(limit: int = MAX_RUNS) -> list[dict]:
    """The runs the timer recorded, newest first."""
    f = folder()
    if not f:
        return []
    try:
        names = sorted((p.name for p in (f / "results" / "runs").iterdir()
                        if p.suffix == ".json" and _ID.match(p.stem)), reverse=True)
    except OSError:
        return []
    out = []
    for name in names[:limit]:
        r = _read(f / "results" / "runs" / name)
        if not r or r.get("kind") not in KINDS:
            continue
        suites = [s for s in map(_suite, r.get("suites") or []) if s]
        out.append({
            "id": Path(name).stem, "kind": r["kind"], "by": _who(r.get("by")),
            "started": _iso(_when(r.get("started"))), "finished": _iso(_when(r.get("finished"))),
            "outcome": r.get("outcome") if r.get("outcome") in ("passed", "failed", "stopped", "error") else "error",
            "code": _text(r.get("code"), 12) or None, "note": _text(r.get("note"), 200) or None,
            "pass": sum(s["pass"] for s in suites), "fail": sum(s["fail"] for s in suites),
            "suites": suites,
        })
    return out


def heartbeat() -> dict:
    f = folder()
    hb = _read(f / "results" / "heartbeat.json") if f else None
    hb = hb or {}
    return {"at": _iso(_when(hb.get("at"))), "next_quick": _iso(_when(hb.get("next_quick"))),
            "next_full": _iso(_when(hb.get("next_full"))), "schedule": _text(hb.get("schedule"), 120) or None}


def current() -> dict | None:
    """The run going now, as the timer last described it."""
    f = folder()
    c = _read(f / "results" / "current.json") if f else None
    if not c or c.get("kind") not in KINDS:
        return None
    return {"kind": c["kind"], "by": _who(c.get("by")), "started": _iso(_when(c.get("started"))),
            "updated": _iso(_when(c.get("updated"))), "step": _int(c.get("step")),
            "steps": _int(c.get("steps")), "suite": c.get("suite") if c.get("suite") in CHECKS["suites"] else None,
            "stopping": c.get("stopping") is True}


def pending() -> dict | None:
    """A request the timer has not picked up yet."""
    f = folder()
    if not f:
        return None
    for name in ("run.json", "stop.json"):
        r = _read(f / "requests" / name)
        if r and r.get("kind") in KINDS + ("stop",):
            return {"kind": r["kind"], "by": _who(r.get("by")), "at": _iso(_when(r.get("at")))}
    return None


def _last_started(all_runs: list[dict], kind: str) -> datetime | None:
    times = [_when(r["started"]) for r in all_runs if r["kind"] == kind and r["started"]]
    return max([t for t in times if t], default=None)


def may_run(kind: str, all_runs: list[dict] | None = None, now: datetime | None = None) -> tuple[bool, str]:
    """Whether an admin's request for `kind` would be taken now, and if not, why."""
    if kind not in KINDS:
        return False, "Unknown kind of check."
    if not enabled():
        return False, "The checks are not set up on this server."
    now = now or _now()
    if current():
        return False, "A run is going now."
    p = pending()
    if p and p["kind"] in KINDS:
        return False, "A run is about to start."
    all_runs = runs() if all_runs is None else all_runs
    gap = FULL_EVERY if kind == "full" else QUICK_EVERY
    last = _last_started(all_runs, kind)
    if last and now - last < gap:
        wait = gap - (now - last)
        mins = int(wait.total_seconds() // 60) + 1
        later = f"{mins // 60} h {mins % 60} min" if mins >= 60 else f"{mins} min"
        return False, f"The last {kind} run started less than {_span(gap)} ago: again in {later}."
    return True, ""


def _span(d: timedelta) -> str:
    h = d.total_seconds() / 3600
    return f"{int(h)} hours" if h >= 1 else f"{int(d.total_seconds() // 60)} minutes"


def request(kind: str, username: str) -> dict:
    """Leave a request for the timer: a run of `kind`, or "stop" for the run going now.
    One file, made exclusively (a request already waiting is never replaced)."""
    if kind not in KINDS + ("stop",):
        return {"error": "Unknown kind of check."}
    if not enabled():
        return {"error": "The checks are not set up on this server."}
    req = folder() / "requests"
    if kind == "stop":
        if not current():
            p = pending()
            if p and p["kind"] in KINDS:   # not started yet: take the request back
                try:
                    os.unlink(str(req / "run.json"))
                    return {"ok": True, "cancelled": True}
                except FileNotFoundError:
                    pass                    # the timer took it this moment: stop the run instead
                except OSError:
                    return {"error": "The request could not be taken back."}
            if not current():
                return {"error": "No run is going."}
    else:
        ok, why = may_run(kind)
        if not ok:
            return {"error": why}
    name = "stop.json" if kind == "stop" else "run.json"
    body = json.dumps({"kind": kind, "by": _who(username), "at": _iso(_now())}).encode()
    tmp = req / f".{name}.{os.getpid()}.{time.monotonic_ns()}"
    try:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(body)
        try:
            os.link(str(tmp), str(req / name))   # fails if one is already waiting
        except FileExistsError:
            return {"error": "A request is already waiting." if kind != "stop" else "Stopping already."}
        finally:
            os.unlink(str(tmp))
    except OSError:
        return {"error": "The request could not be left for the checks."}
    return {"ok": True}


def _ago(t: datetime | None, now: datetime) -> str:
    if not t:
        return "never"
    s = (now - t).total_seconds()
    if s < 90:
        return "just now"
    if s < 5400:
        return f"{int(s // 60)} minutes ago"
    if s < 129600:
        return f"{int(s // 3600)} hours ago"
    return f"{int(s // 86400)} days ago"


def view() -> dict:
    """Everything the Security tab shows."""
    now = _now()
    out: dict = {"enabled": enabled(), "checks": {"where": CHECKS["where"], "suites": CHECKS["suites"]},
                 "limits": {"full_hours": FULL_EVERY.total_seconds() / 3600,
                            "quick_minutes": QUICK_EVERY.total_seconds() / 60}}
    if not out["enabled"]:
        out.update({"protections": [dict(p, state="unchecked", suites_seen=[]) for p in CHECKS["protections"]],
                    "runs": [], "alerts": [], "timer": {"ok": False}})
        return out
    all_runs = runs()
    hb = heartbeat()
    beat = _when(hb["at"])
    timer_ok = bool(beat and now - beat <= TIMER_LATE)
    cur, pend = current(), pending()

    # each suite's latest complete result, from the newest run that has one
    latest: dict = {}
    for r in all_runs:
        for s in r["suites"]:
            if s["suite"] not in latest and s["complete"]:
                latest[s["suite"]] = dict(s, at=r["finished"] or r["started"], run=r["id"], kind=r["kind"])
    prots = []
    for p in CHECKS["protections"]:
        seen = [latest[s] for s in p["suites"] if s in latest]
        failed = [s for s in seen if s["fail"]]
        times = [_when(s["at"]) for s in seen if s.get("at")]
        prots.append({
            "id": p["id"], "title": p["title"], "means": p["means"],
            # held: every check behind it ran and passed; partly: those that ran passed, others
            # have not run yet (the full checks' own, before the first Sunday)
            "state": "failed" if failed else ("held" if len(seen) == len(p["suites"]) else "partly" if seen else "unchecked"),
            "not_run": len(p["suites"]) - len(seen),
            "pass": sum(s["pass"] for s in seen), "fail": sum(s["fail"] for s in seen),
            "checked": _iso(max([t for t in times if t], default=None)),
            "suites": [dict(latest.get(s) or {"suite": s, "pass": 0, "fail": 0, "failed": [], "at": None},
                            name=CHECKS["suites"][s]["name"], where=CHECKS["suites"][s]["where"],
                            **{"in": CHECKS["suites"][s]["in"]}) for s in p["suites"]],
        })

    alerts = []
    bad = [p for p in prots if p["state"] == "failed"]
    if bad:
        alerts.append("1 protection failed at its last check. Open it below to see which checks failed."
                      if len(bad) == 1 else f"{len(bad)} protections failed at their last check. Open them "
                      "below to see which checks failed.")
    if not timer_ok:
        alerts.append("The checks' timer has not run since " + (_ago(beat, now) if beat else "it was set up")
                      + ": no checks run until it is started again on the server.")
    done = [(r["kind"], _when(r["finished"])) for r in all_runs if r["outcome"] in ("passed", "failed")]
    last_any = max([t for _k, t in done if t], default=None)
    last_full = max([t for k, t in done if t and k == "full"], default=None)
    # late: the last one is old, or none has finished in all the time the checks have been here
    first = min([t for t in (_when(r["started"]) for r in all_runs) if t], default=None)
    if all_runs and (now - (last_any or first or now)) > QUICK_LATE:
        alerts.append("No check has finished " + (f"for {_ago(last_any, now)[:-4]}" if last_any else "since they were set up") + ".")
    if all_runs and (now - (last_full or first or now)) > FULL_LATE:
        alerts.append("The full checks have not finished " + (f"for {_ago(last_full, now)[:-4]}" if last_full
                                                               else "since the checks were set up") + ".")
    if all_runs and all_runs[0]["outcome"] == "error" and not cur:
        alerts.append("The last run could not finish: " + (all_runs[0]["note"] or "see the server's log") + ".")

    out.update({
        "timer": {"ok": timer_ok, "at": hb["at"], "next_quick": hb["next_quick"], "next_full": hb["next_full"],
                  "schedule": hb["schedule"]},
        "current": cur, "pending": pend,
        "protections": prots,
        "runs": [{k: v for k, v in r.items() if k != "suites"} | {"suites": len(r["suites"])} for r in all_runs[:40]],
        "last": {k: next(({"id": r["id"], "finished": r["finished"], "outcome": r["outcome"], "pass": r["pass"],
                           "fail": r["fail"]} for r in all_runs if r["kind"] == k and r["finished"]), None)
                 for k in KINDS},
        "can_run": {k: dict(zip(("ok", "why"), may_run(k, all_runs, now))) for k in KINDS},
        "alerts": alerts,
    })
    return out
