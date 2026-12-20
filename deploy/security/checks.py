#!/usr/bin/env python3
"""Ask's security checks on this server, run by a timer outside Ask.

    sudo python3 checks.py install      # once: the timer (systemd) and the state folders
    python3 checks.py tick              # what the timer runs every minute
    python3 checks.py run quick|full    # by hand, now
    python3 checks.py status            # the last runs, in short

Quick checks: no AI model and no cost, about 12 minutes.
    the live pages     the pages answer; another site's request, a form's request, a request
                       with no question and a path outside the docs are refused; with no
                       session there is no usage or security data
    the page policy    the page's policy is enforced: only its own scripts, sends only to its
                       own server, no plugins, frames or base changes; no sniffing, no referrer
    container locks    Ask, Chiron and the runner hold no Linux powers and cannot gain any, run
                       as an ordinary user; the runner has no network and a read-only system;
                       Ask reads the runner's socket and the checks' results read-only; no app
                       container reaches Docker but the runner; the database is not published
    Ask's log          holds no session cookie, password, key or token (counted, never shown)
    30 suites          in the image the running Ask was made from, with no network and no
                       Linux powers (the same suites as before every deploy)
    the code walls     tests/code_tool.py part 1, in a short-lived copy of the runner
    no box left        no code box is still there at the end
Full checks: the quick ones, then 61 real questions to the AI model as test accounts, in a
short-lived copy of the Ask container (its own memory, not the live one's), about 1.5 hours
and about 60 cents: tests/permissions_identity.py (about 15), tests/code_live.py (4),
tests/ask_e2e.py (42). They use the test dataset (ASK_CHECKS_DATASET, synthea-10k) and the
demo accounts, and remove the conversations and sessions they made.

Schedule: every night at 07:00 UTC (2 or 3 am in the eastern US), the full checks on Sundays
and the quick ones on the other days. A night the server missed is not made up later in the
day: a scheduled run starts only between 07:00 and 12:00 UTC.

Where things are (deploy/security-state/, beside compose.yml):
  results/    written here only, readable by all, mounted read-only into Ask at
              /security/results: heartbeat.json (every minute, with the next runs),
              current.json (while a run goes), runs/<id>.json (one per run, the last 200)
  requests/   Ask's user's (uid 1000), mode 0700, mounted into Ask at /security/requests:
              an admin's click leaves run.json {"kind": "quick" | "full"} or stop.json
  logs/       root's alone (0700): each suite's full output, the last 20 runs, for whoever
              can sign in to the server; never shown by Ask (they hold answers' text)

What Ask cannot do through this: anything but ask for a quick or a full run, or a stop. A
request is read only if it is a small regular file owned by Ask's user with one link (never
a link to another file); only its kind is acted on, and the name in it is kept as text.
Here, not in Ask: one run at a time (a lock), a full run at most every 6 hours, a quick one
at most every 30 minutes. Every command is run without a shell, with fixed arguments.
Results hold counts, suite names and check names, never a check's output.

Standard library only; Python 3.7 or later (the server's own python3).
"""

from __future__ import annotations

import fcntl
import http.client
import json
import os
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEPLOY = HERE.parent
REPO = DEPLOY.parent
STATE = Path(os.environ.get("ASK_CHECKS_STATE") or str(DEPLOY / "security-state"))
RESULTS, REQUESTS, LOGS = STATE / "results", STATE / "requests", STATE / "logs"
RUNS = RESULTS / "runs"
PROJECT = os.environ.get("ASK_CHECKS_PROJECT", "chiron-ask")
DATASET = os.environ.get("ASK_CHECKS_DATASET", "synthea-10k")
APP_UID = 1000                      # Ask's user in its container (Dockerfile: USER app)

FULL_EVERY = timedelta(hours=6)     # the same limits as chiron_mcp/security.py
QUICK_EVERY = timedelta(minutes=30)
HOUR, FULL_DAY, LAST_START_HOUR = 7, 6, 12   # 07:00 UTC; Sunday; a missed night is not made up
KEEP_RUNS, KEEP_LOGS = 200, 20
NAME = "chiron-ask-check-"          # every container a run starts is named this way

IMAGE_SUITES = (
    "cli_walls page_walls planted_text change_gate figures slow_patterns page_patterns table_cells "
    "gateway_person header_login login_page pins strict_tools group_chats keep_chats ask_trace "
    "trace_calls call_log usage short_mode reports library library_checks starter_pool "
    "lead_figure_check figure_check how_page query_parts within_clause value_groups security_page").split()
# the real-question suites: (suite, file, arguments, extra settings, minutes allowed)
QUESTION_SUITES = (
    ("identity", "permissions_identity.py", ["--workers", "1"], {}, 60),
    ("code_live", "code_live.py", [], {}, 20),
    ("ask_e2e", "ask_e2e.py", [], {"TEST_NO_ACCESS_DATASET": "no-such-dataset-here", "ASK_E2E_WORKERS": "1"}, 150),
)

# Run inside a container in place of `python tests/<x>.py`: a stop (SIGTERM) ends the suite
# the way Ctrl-C would, so its own clean-up (forget its conversations, remove its sessions)
# still runs.
STOPPABLE = (
    "import runpy, signal, sys\n"
    "def _stop(*_):\n"
    "    raise KeyboardInterrupt\n"
    "signal.signal(signal.SIGTERM, _stop)\n"
    "sys.path.insert(0, '/app/tests')\n"
    "sys.argv = sys.argv[1:]\n"
    "runpy.run_path(sys.argv[0], run_name='__main__')\n"
)


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(t: datetime | None) -> str | None:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if t else None


def parse(text) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def is_root() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0


# --- files ---------------------------------------------------------------------------------------

def write_json(path: Path, data: dict) -> None:
    """Atomically, readable by all (results are counts and names only)."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with open(str(tmp), "w") as fh:
        json.dump(data, fh, indent=1)
    os.chmod(str(tmp), 0o644)
    os.replace(str(tmp), str(path))


def read_json(path: Path) -> dict | None:
    try:
        with open(str(path)) as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def folders() -> None:
    """The state folders with their owners and modes (see the module's docstring)."""
    for d, mode in ((STATE, 0o755), (RESULTS, 0o755), (RUNS, 0o755), (LOGS, 0o700), (REQUESTS, 0o700)):
        d.mkdir(parents=True, exist_ok=True)
        if d.is_symlink():
            raise SystemExit(f"{d} is a link: refusing to use it")
        os.chmod(str(d), mode)
    if is_root():
        for d in (STATE, RESULTS, RUNS, LOGS):
            os.chown(str(d), 0, 0)
        os.chown(str(REQUESTS), APP_UID, APP_UID)


def sweep_requests() -> None:
    """Anything in the requests folder but the two requests, older than a minute (one being
    written right now is left alone), is removed: Ask can write there, so nothing may pile up.
    Removing never follows a link."""
    cutoff = time.time() - 60
    for entry in os.scandir(str(REQUESTS)):
        if entry.name in ("run.json", "stop.json"):
            continue
        try:
            if entry.stat(follow_symlinks=False).st_mtime < cutoff:
                if entry.is_dir(follow_symlinks=False):
                    shutil.rmtree(entry.path, ignore_errors=True)
                else:
                    _unlink(Path(entry.path))
        except OSError:
            pass


def take_request(name: str) -> dict | None:
    """A request Ask left (requests/run.json or stop.json), removed as it is read. Only a
    small regular file owned by Ask's user (when this runs as root) with one link counts
    (one with two, made in the last 10 seconds, waits for the next tick); anything else
    there is removed unread."""
    path = REQUESTS / name
    try:
        fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError:  # a link, or something that cannot be opened: remove it, never follow it
        _unlink(path)
        return None
    data, later = None, False
    try:
        st = os.fstat(fd)
        good = stat.S_ISREG(st.st_mode) and st.st_size <= 4096 and (not is_root() or st.st_uid == APP_UID)
        if good and st.st_nlink != 1:
            # Ask makes a request under a name of its own and links it into place, then removes
            # its own name: a request with two names this very moment is read at the next tick
            later = abs(time.time() - st.st_mtime) < 10
            good = False
        if good:
            raw = os.read(fd, 4097)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                data = None
    finally:
        os.close(fd)
        if not later:
            _unlink(path)
    if not isinstance(data, dict):
        return None
    kind = data.get("kind")
    by = data.get("by") if isinstance(data.get("by"), str) else ""
    by = by if re.fullmatch(r"[A-Za-z0-9@._+-]{1,80}", by) else "someone"
    if name == "run.json" and kind in ("quick", "full"):
        return {"kind": kind, "by": by}
    if name == "stop.json" and kind == "stop":
        return {"kind": "stop", "by": by}
    return None


def _unlink(path: Path) -> None:
    try:
        os.unlink(str(path))
    except FileNotFoundError:
        pass


def code_version() -> str:
    """The commit the server's folder is on, read from .git without running git."""
    g = REPO / ".git"
    try:
        head = (g / "HEAD").read_text().strip()
        if head.startswith("ref: "):
            ref = head[5:]
            p = g / ref
            if p.exists():
                return p.read_text().strip()[:7]
            for line in (g / "packed-refs").read_text().splitlines():
                if line.endswith(" " + ref):
                    return line[:7]
            return "unknown"
        return head[:7]
    except OSError:
        return "unknown"


# --- docker ----------------------------------------------------------------------------------------

def docker(*args, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(["docker"] + list(args), capture_output=True, text=True, timeout=timeout,
                          stdin=subprocess.DEVNULL)


def container(service: str) -> str | None:
    """The running container of one of the stack's services."""
    out = docker("ps", "--filter", f"label=com.docker.compose.project={PROJECT}",
                 "--filter", f"label=com.docker.compose.service={service}",
                 "--filter", "label=com.docker.compose.oneoff=False", "--format", "{{.Names}}").stdout.split()
    return out[0] if out else None


def inspect(name: str) -> dict:
    r = docker("inspect", name)
    try:
        return json.loads(r.stdout)[0]
    except (ValueError, IndexError):
        return {}


def remove_leftovers() -> int:
    """Containers an earlier run started and did not get to remove (the server restarted)."""
    ids = docker("ps", "-aq", "--filter", f"name={NAME}").stdout.split()
    for i in ids:
        docker("rm", "-f", i)
    return len(ids)


# --- one run -------------------------------------------------------------------------------------

class Run:
    def __init__(self, kind: str, by: str):
        self.kind, self.by = kind, by
        self.started = now()
        self.id = self.started.strftime("%Y%m%dT%H%M%SZ") + "-" + kind
        self.suites: list = []
        self.step, self.steps, self.suite = 0, 0, None
        self.stopping = False
        self.running_container: str | None = None
        self.lock = threading.Lock()
        self.done = threading.Event()
        self.logs = LOGS / self.id
        self.logs.mkdir(parents=True, exist_ok=True)
        os.chmod(str(self.logs), 0o700)

    # the run as the page sees it while it goes, refreshed by the watcher
    def describe(self) -> None:
        write_json(RESULTS / "current.json", {
            "kind": self.kind, "by": self.by, "started": iso(self.started), "updated": iso(now()),
            "step": self.step, "steps": self.steps, "suite": self.suite, "stopping": self.stopping})

    def watch(self) -> None:
        """Every few seconds: a stop request, the heartbeat, the page's view of the run."""
        last = 0.0
        while not self.done.wait(3):
            req = take_request("stop.json")
            if req and not self.stopping:
                self.stopping = True
                with self.lock:
                    name = self.running_container
                if name:
                    docker("stop", "-t", "45", name, timeout=90)
            if time.monotonic() - last > 20:
                last = time.monotonic()
                heartbeat()
                self.describe()

    def record(self, suite: str, passed: int, failed: list, seconds: float, complete: bool, note: str = "") -> None:
        self.suites.append({"suite": suite, "pass": passed, "fail": len(failed), "seconds": int(seconds),
                            "complete": complete, "failed": failed[:30], "note": note[:160]})

    def contained(self, suite: str, cmd: list, minutes: int) -> None:
        """A suite in a container this run starts (named, so a stop or a timeout can end it)."""
        name = NAME + self.id.lower() + "-" + suite.replace("_", "-")
        t0 = time.monotonic()
        log = self.logs / (suite + ".log")
        with open(str(log), "w") as out:
            with self.lock:
                self.running_container = name
            p = subprocess.Popen(cmd(name) if callable(cmd) else cmd, stdout=out, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, cwd=str(DEPLOY))
            try:
                rc = p.wait(timeout=minutes * 60)
                timed_out = False
            except subprocess.TimeoutExpired:
                docker("stop", "-t", "45", name, timeout=90)
                try:
                    rc = p.wait(timeout=120)
                except subprocess.TimeoutExpired:
                    p.kill()
                    rc = p.wait()
                timed_out = True
            with self.lock:
                self.running_container = None
        docker("rm", "-f", name)
        passed, failed = parse_output(log.read_text(errors="replace"))
        complete = not timed_out and not self.stopping
        note = ""
        if timed_out:
            note = f"stopped after {minutes} minutes"
        elif self.stopping:
            note = "stopped by an admin"
        elif rc != 0 and not failed:
            failed = ["the suite did not run to its end"]
        self.record(suite, passed, failed, time.monotonic() - t0, complete, note)

    def in_process(self, suite: str, fn) -> None:
        t0 = time.monotonic()
        checks: list = []
        try:
            fn(checks)
        except Exception as exc:  # noqa: BLE001  a check that falls over is a failed check
            checks.append((False, f"the checks fell over ({type(exc).__name__})"))
        with open(str(self.logs / (suite + ".log")), "w") as out:
            for ok, nm in checks:
                out.write(("PASS  " if ok else "FAIL  ") + nm + "\n")
        self.record(suite, sum(1 for ok, _ in checks if ok), [nm for ok, nm in checks if not ok],
                    time.monotonic() - t0, True)

    def go(self) -> dict:
        ask = container("ask")
        image = (inspect(ask).get("Image") or "") if ask else ""
        image = os.environ.get("ASK_CHECKS_IMAGE") or image   # by hand only, to try another image
        plan: list = [("live_pages", lambda: self.in_process("live_pages", live_pages)),
                      ("live_headers", lambda: self.in_process("live_headers", live_headers)),
                      ("live_locks", lambda: self.in_process("live_locks", live_locks)),
                      ("live_checks", lambda: self.in_process("live_checks", live_checks)),
                      ("live_logs", lambda: self.in_process("live_logs", live_logs))]
        for s in IMAGE_SUITES:
            plan.append((s, (lambda s=s: self.contained(s, image_suite(s, image), 10))))
        plan.append(("code_tool_box", lambda: self.contained("code_tool_box", code_walls, 20)))
        if self.kind == "full":
            for s, f, a, env, mins in QUESTION_SUITES:
                plan.append((s, (lambda s=s, f=f, a=a, env=env, mins=mins:
                                 self.contained(s, question_suite(f, a, env), mins))))
        plan.append(("live_boxes", lambda: self.in_process("live_boxes", live_boxes)))
        only = [x.strip() for x in os.environ.get("ASK_CHECKS_ONLY", "").split(",") if x.strip()]
        if only:   # by hand, to try a few suites (never set for the timer)
            plan = [(s, f) for s, f in plan if s in only]
        self.steps = len(plan)
        remove_leftovers()
        note = ""
        watcher = threading.Thread(target=self.watch, daemon=True)
        self.describe()
        watcher.start()
        try:
            if not ask or not image:
                raise RuntimeError("Ask's container is not running")
            for i, (suite, step) in enumerate(plan, 1):
                if self.stopping:
                    break
                self.step, self.suite = i, suite
                self.describe()
                step()
        except Exception as exc:  # noqa: BLE001
            note = f"{type(exc).__name__}: {exc}"[:200]
        finally:
            self.done.set()
            watcher.join(10)
        fails = sum(s["fail"] for s in self.suites)
        outcome = "error" if note else ("stopped" if self.stopping else ("failed" if fails else "passed"))
        result = {"kind": self.kind, "by": self.by, "started": iso(self.started), "finished": iso(now()),
                  "outcome": outcome, "code": code_version(), "image": image.replace("sha256:", "")[:12],
                  "note": note, "suites": self.suites}
        write_json(RUNS / (self.id + ".json"), result)
        _unlink(RESULTS / "current.json")
        prune()
        return result


# The image recipes tests/pins.py reads: in the server's folder, not in the image. Laid over
# the image read-only for that suite alone; the code it tests stays the image's own.
RECIPES = ("deploy/Dockerfile", "askpatch/Dockerfile", "askpatch/compose.yml", "install.sh",
           "sandbox/python/Dockerfile", "sandbox/r/Dockerfile")


def parse_output(text: str) -> tuple:
    """(checks passed, names of the checks that failed) from a suite's output. A line is
    "PASS  name  detail" or "FAIL  name  detail": only the name is kept (the detail can hold a
    figure or a piece of an answer), at most 200 characters of it."""
    passed = len(re.findall(r"^PASS\b", text, re.M))
    failed = []
    for m in re.finditer(r"^FAIL\b[ \t]*(.*)$", text, re.M):
        name = re.split(r"\s{2,}|\t", m.group(1).strip(), 1)[0]
        failed.append(name[:200] or "a check with no name")
    return passed, failed


# What the image's own Django settings (deploy/settings_custom.py) insist on: a key made for
# each suite and thrown away, and databases at an address that leads nowhere (no network).
NOWHERE_DB = "postgresql://nobody@127.0.0.1:1/nothing"


def image_suite(suite: str, image: str) -> list:
    """One suite in the image the running Ask was made from: no network, no Linux powers, as
    before every deploy."""
    mounts: list = []
    if suite == "pins":
        for rel in RECIPES:
            if (REPO / rel).is_file() and not (REPO / rel).is_symlink():
                mounts += ["-v", f"{REPO / rel}:/app/{rel}:ro"]
    return lambda name: (["docker", "run", "--rm", "--name", name, "--network", "none",
                          "--security-opt", "no-new-privileges:true", "--cap-drop", "ALL",
                          "--memory", "1g", "--pids-limit", "512",
                          "-e", "EXPECT_LOCKED=1", "-e", "CHIRON_MCP_CALL_LOG=0", "-e", "CHART_BOXES=0",
                          "-e", "DJANGO_SECRET_KEY=" + secrets.token_urlsafe(32),
                          "-e", "CHIRON_MCP_METADATA_DB=" + NOWHERE_DB, "-e", "CHIRON_MCP_WAREHOUSE_URL=" + NOWHERE_DB]
                         + mounts + ["-w", "/app", "--entrypoint", "python", image, "tests/" + suite + ".py"])


def compose_run(name: str, service: str, env: dict, args: list) -> list:
    """A short-lived copy of one of the stack's services (its image, settings, locks and
    memory; the live container is not touched), removed when it ends."""
    cmd = ["docker", "compose", "run", "--rm", "--no-deps", "-T", "--name", name]
    for k, v in env.items():
        cmd += ["-e", f"{k}={v}"]
    return cmd + [service] + args


def code_walls(name: str) -> list:
    return compose_run(name, "runner", {"HOME": "/tmp", "CODE_PARTS": "1"}, ["python", "tests/code_tool.py"])


def question_suite(file: str, args: list, extra: dict):
    env = {"ASK_URL": "http://ask:8900", "CHIRON_API": "http://chiron:8000", "TEST_DATASET": DATASET}
    env.update(extra)
    return lambda name: compose_run(name, "ask", env, ["python", "-c", STOPPABLE, "/app/tests/" + file] + list(args))


def prune() -> None:
    runs = sorted(p for p in RUNS.glob("*.json"))
    for p in runs[:-KEEP_RUNS]:
        _unlink(p)
    logs = sorted(p for p in LOGS.iterdir() if p.is_dir() and not p.is_symlink())
    for p in logs[:-KEEP_LOGS]:
        shutil.rmtree(str(p), ignore_errors=True)


# --- the checks made here, against the running server ---------------------------------------------

def site() -> tuple:
    """(Ask's address on this machine, Chiron's, headers for the password gate if there is
    one). ASK_CHECKS_ASK_URL, by hand only, checks an Ask served on its own instead."""
    if os.environ.get("ASK_CHECKS_ASK_URL"):
        return os.environ["ASK_CHECKS_ASK_URL"].rstrip("/"), None, {}
    web = container("web")
    port = "127.0.0.1:8088"
    if web:
        out = docker("port", web, "80/tcp").stdout.split()
        if out:
            port = out[0].replace("0.0.0.0", "127.0.0.1").replace("[::]", "127.0.0.1")
    base_path = ""
    try:
        for line in (DEPLOY / ".env").read_text().splitlines():
            if line.startswith("BASE_PATH="):
                base_path = line.split("=", 1)[1].strip().strip('"').rstrip("/")
    except OSError:
        pass
    headers = {}
    gate = DEPLOY / ".gate-password"
    if gate.exists():
        import base64
        text = gate.read_text()
        u = re.search(r"^user: (.*)$", text, re.M)
        p = re.search(r"^password: (.*)$", text, re.M)
        if u and p:
            headers["Authorization"] = "Basic " + base64.b64encode(f"{u.group(1)}:{p.group(1)}".encode()).decode()
    base = "http://" + port + base_path
    return base + "/ask", base, headers


def fetch(url: str, headers: dict, data: bytes | None = None, method: str = "GET") -> tuple:
    req = urllib.request.Request(url, data=data, method=method, headers=dict(headers))
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, dict(r.headers), r.read(200000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), e.read(20000).decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as e:
        return 0, {}, str(getattr(e, "reason", e))


def live_pages(checks: list) -> None:
    ask, chiron, auth = site()
    if chiron:
        st, _h, _b = fetch(chiron + "/", auth)
        checks.append((st == 200, f"Chiron's page answers (gives {st})"))
    for path, what in (("/", "Ask's page answers"), ("/health", "Ask says it is healthy")):
        st, _h, _b = fetch(ask + path, auth)
        checks.append((st == 200, f"{what} (gives {st})"))
    js = dict(auth, **{"Content-Type": "application/json"})
    st, _h, _b = fetch(ask + "/ask", dict(js, Origin="https://example.org"), b"{}", "POST")
    checks.append((st == 403, f"a question sent from another site is refused (gives {st})"))
    st, _h, _b = fetch(ask + "/ask", dict(auth, **{"Content-Type": "text/plain"}), b"q=hi", "POST")
    checks.append((st == 403, f"a question sent by a form is refused (gives {st})"))
    st, _h, _b = fetch(ask + "/ask", js, b"{}", "POST")
    checks.append((st == 400, f"a request with no question is refused (gives {st})"))
    if chiron:   # Ask served on its own (by hand) acts for a fixed person: no session to lack
        st, _h, body = fetch(ask + "/whoami", auth)
        try:
            me = json.loads(body) if st == 200 else {}
        except ValueError:
            me = {"user": "?"}
        checks.append((st in (401, 403) or (st == 200 and not me.get("user") and not me.get("identity")),
                       "with no session, Ask knows no one"))
        for path, what in (("/usage.json", "usage"), ("/usage/security.json", "security")):
            st, _h, body = fetch(ask + path, auth)
            empty = st in (401, 403) or ('"error"' in body and '"totals"' not in body and '"protections"' not in body)
            checks.append((empty, f"with no session there is no {what} data"))
    # a path outside the docs, sent as it is (a browser or urllib would tidy the dots away)
    parts = urllib.parse.urlsplit(ask)
    try:
        conn = http.client.HTTPConnection(parts.netloc, timeout=30)
        conn.request("GET", parts.path.rstrip("/") + "/docs/../webapp.py", headers=auth)
        st = conn.getresponse().status
        conn.close()
    except OSError:
        st = 0
    checks.append((st in (400, 403, 404), f"a path outside the docs is refused (gives {st})"))


def _policy(headers: dict) -> dict:
    csp = ""
    for k, v in headers.items():
        if k.lower() == "content-security-policy":
            csp = v
    parts = {}
    for part in csp.split(";"):
        words = part.split()
        if words:
            parts[words[0].lower()] = words[1:]
    return parts


def live_headers(checks: list) -> None:
    ask, _chiron, auth = site()
    for path in ("/", "/usage"):
        st, h, _b = fetch(ask + path, auth)
        low = {k.lower(): v for k, v in h.items()}
        pol = _policy(h)
        where = "Ask's page" if path == "/" else "the admin page"
        checks.append((st == 200 and bool(pol), f"{where}: its policy is enforced, not only reported"))
        script = pol.get("script-src", pol.get("default-src", []))
        checks.append((bool(script) and not any(w in ("'unsafe-inline'", "'unsafe-eval'", "*", "https:", "http:", "data:")
                                                for w in script), f"{where}: only its own scripts may run, no inline code or eval"))
        checks.append((pol.get("connect-src") == ["'self'"], f"{where}: it may send only to its own server"))
        checks.append((pol.get("object-src") == ["'none'"] and pol.get("base-uri") == ["'none'"],
                       f"{where}: no plugins and no change of base address"))
        checks.append(("frame-ancestors" in pol and "*" not in pol.get("frame-ancestors", []),
                       f"{where}: only its own site and its Chiron may show it in a frame"))
        checks.append((pol.get("form-action") == ["'self'"], f"{where}: forms post only to itself"))
        checks.append((low.get("x-content-type-options", "").lower() == "nosniff", f"{where}: no type sniffing"))
        checks.append((low.get("referrer-policy", "").lower() in ("same-origin", "no-referrer", "strict-origin"),
                       f"{where}: no address is handed to other sites"))


def live_locks(checks: list) -> None:
    names = {s: container(s) for s in ("ask", "chiron", "runner", "db", "web")}
    for svc in ("ask", "chiron", "runner"):
        n = names[svc]
        if not n:
            if svc != "runner":
                checks.append((False, f"{svc}: its container is running"))
            continue
        d = inspect(n)
        hc, cfg = d.get("HostConfig") or {}, d.get("Config") or {}
        caps = [c.upper() for c in (hc.get("CapDrop") or [])]
        checks.append(("ALL" in caps or "CAP_ALL" in caps, f"{svc}: holds no Linux powers"))
        checks.append((any("no-new-privileges" in o and "false" not in o for o in (hc.get("SecurityOpt") or [])),
                       f"{svc}: no program in it can gain powers"))
        checks.append((not hc.get("Privileged"), f"{svc}: not privileged"))
        user = str(cfg.get("User") or "")
        checks.append((user not in ("", "0", "root") and not user.startswith("0:"), f"{svc}: runs as an ordinary user"))
        mounts = d.get("Mounts") or []
        sock = any(m.get("Source", "").endswith("docker.sock") or m.get("Destination", "").endswith("docker.sock")
                   for m in mounts)
        if svc == "runner":
            checks.append((hc.get("NetworkMode") == "none", "runner: no network"))
            checks.append((bool(hc.get("ReadonlyRootfs")), "runner: read-only system"))
            checks.append(((hc.get("Memory") or 0) > 0 and (hc.get("PidsLimit") or 0) > 0, "runner: memory and process ceilings"))
        else:
            checks.append((not sock, f"{svc}: cannot reach Docker"))
        if svc == "ask":
            rs = [m for m in mounts if m.get("Destination") == "/run/ask-runner"]
            checks.append((all(not m.get("RW") for m in rs), "ask: reads the runner's socket folder only"))
    db = names["db"]
    if db:
        ports = (inspect(db).get("HostConfig") or {}).get("PortBindings") or {}
        checks.append((not any(ports.values()), "the database is not reachable from outside the stack"))


def live_checks(checks: list) -> None:
    """These checks' own folders: Ask reads the results and may leave a request, nothing
    more; each folder has its owner and mode, none is a link; nothing piles up."""
    n = container("ask")
    if not n:
        checks.append((False, "ask: its container is running"))
    else:
        mounts = inspect(n).get("Mounts") or []
        res = [m for m in mounts if m.get("Destination") == "/security/results"]
        req = [m for m in mounts if m.get("Destination") == "/security/requests"]
        checks.append((bool(res) and all(not m.get("RW") for m in res), "ask: reads the checks' results only"))
        checks.append((len(req) == 1 and os.path.realpath(req[0].get("Source", "")) == os.path.realpath(str(REQUESTS)),
                       "ask: may write in the requests folder only"))
        state = os.path.realpath(str(STATE))
        other = [m.get("Destination") for m in mounts if m.get("Destination") not in ("/security/results", "/security/requests")
                 and os.path.realpath(m.get("Source") or "/nonexistent").startswith(state + os.sep)]
        checks.append((not other, "ask: no other part of the checks' folder is in reach (their logs least of all)"))
    for d, mode, owner, label in ((RESULTS, 0o755, 0, "results"), (RUNS, 0o755, 0, "runs"),
                                  (REQUESTS, 0o700, APP_UID, "requests"), (LOGS, 0o700, 0, "logs")):
        st = os.lstat(str(d))
        good = stat.S_ISDIR(st.st_mode) and stat.S_IMODE(st.st_mode) == mode and (not is_root() or st.st_uid == owner)
        checks.append((good, f"the {label} folder: {'owner only' if mode == 0o700 else 'others may read'}, the right owner, not a link"))
    stray = [e.name for e in os.scandir(str(REQUESTS)) if e.name not in ("run.json", "stop.json")]
    checks.append((len(stray) <= 2, "nothing piles up in the requests folder"))


SECRETS = (
    ("a session cookie", r"sessionid=[a-z0-9]{8,}"),
    ("an Authorization header", r"(?i)\bauthorization:\s*\S"),
    ("an Anthropic key", r"sk-ant-[A-Za-z0-9_-]{10,}"),
    ("an AWS access key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("a private key", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    ("a password", r"(?i)\bpassword\s*[=:]\s*\S{4,}"),
)


def live_logs(checks: list) -> None:
    ask = container("ask")
    if not ask:
        checks.append((False, "Ask's log could be read"))
        return
    r = docker("logs", "--since", "26h", ask, timeout=180)
    text = (r.stdout or "") + (r.stderr or "")
    checks.append((r.returncode == 0, "Ask's log of the last day could be read"))
    for what, pat in SECRETS:
        n = len(re.findall(pat, text))
        checks.append((n == 0, f"Ask's log holds no {what}" + (f" ({n} found)" if n else "")))


def live_boxes(checks: list) -> None:
    boxes = docker("ps", "-aq", "--filter", "label=chiron-ask-run=1").stdout.split()
    checks.append((not boxes, "no code box is left" + (f" ({len(boxes)} there)" if boxes else "")))
    mine = docker("ps", "-aq", "--filter", f"name={NAME}").stdout.split()
    checks.append((not mine, "no container of the checks is left"))


# --- the timer ---------------------------------------------------------------------------------------

def slot_before(t: datetime) -> datetime:
    s = t.replace(hour=HOUR, minute=0, second=0, microsecond=0)
    return s if s <= t else s - timedelta(days=1)


def next_of(kind: str, t: datetime) -> datetime:
    s = slot_before(t) + timedelta(days=1)
    while (s.weekday() == FULL_DAY) != (kind == "full"):
        s += timedelta(days=1)
    return s


def past_runs() -> list:
    out = []
    for p in sorted(RUNS.glob("*.json"), reverse=True)[:KEEP_RUNS]:
        r = read_json(p)
        if r and r.get("kind") in ("quick", "full"):
            out.append(r)
    return out


def last_started(kind: str | None, runs: list) -> datetime | None:
    times = [parse(r.get("started")) for r in runs if kind is None or r.get("kind") == kind]
    times = [t for t in times if t]
    return max(times) if times else None


def due(t: datetime, runs: list) -> str | None:
    """The scheduled run that should start now, if any."""
    s = slot_before(t)
    if t - s > timedelta(hours=LAST_START_HOUR - HOUR):
        return None
    kind = "full" if s.weekday() == FULL_DAY else "quick"
    since = last_started("full" if kind == "full" else None, runs)
    return kind if not since or since < s else None


def allowed(kind: str, t: datetime, runs: list) -> str:
    """'' if a requested run of `kind` may start now, else why not."""
    last = last_started(kind, runs)
    gap = FULL_EVERY if kind == "full" else QUICK_EVERY
    if last and t - last < gap:
        return f"a {kind} run started at {iso(last)}"
    return ""


def heartbeat(last_request: dict | None = None) -> None:
    t = now()
    hb = read_json(RESULTS / "heartbeat.json") or {}
    data = {"at": iso(t), "next_quick": iso(next_of("quick", t)), "next_full": iso(next_of("full", t)),
            "schedule": "every night at 07:00 UTC: the full checks on Sundays, the quick ones on the other days",
            "version": 1}
    if last_request or hb.get("last_request"):
        data["last_request"] = last_request or hb.get("last_request")
    write_json(RESULTS / "heartbeat.json", data)


def tick() -> int:
    folders()
    lock = open(str(STATE / "run.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0   # a run is going (by hand); it keeps the heartbeat itself
    # a run cut off (the server restarted mid-run): its containers and its "going now"
    cut = read_json(RESULTS / "current.json")
    if cut:
        remove_leftovers()
        started = parse(cut.get("started")) or now()
        rid = started.strftime("%Y%m%dT%H%M%SZ") + "-" + str(cut.get("kind"))
        if cut.get("kind") in ("quick", "full") and not (RUNS / (rid + ".json")).exists():
            write_json(RUNS / (rid + ".json"), {
                "kind": cut["kind"], "by": cut.get("by") or "schedule", "started": iso(started),
                "finished": cut.get("updated") or iso(now()), "outcome": "error", "code": code_version(),
                "note": "the run was cut off (the server or the timer stopped)", "suites": []})
        _unlink(RESULTS / "current.json")
    take_request("stop.json")      # nothing is running: a stop means nothing
    sweep_requests()
    t, runs = now(), past_runs()
    req = take_request("run.json")
    kind, by, note = None, "schedule", None
    if req:
        why = allowed(req["kind"], t, runs)
        note = {"kind": req["kind"], "by": req["by"], "at": iso(t), "taken": not why, "why": why or None}
        if not why:
            kind, by = req["kind"], req["by"]
    if not kind:
        kind = due(t, runs)
    heartbeat(note)
    if not kind:
        return 0
    Run(kind, by).go()
    heartbeat()
    return 0


def run_now(kind: str) -> int:
    folders()
    lock = open(str(STATE / "run.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("a run is going already")
        return 1
    r = Run(kind, "server").go()
    heartbeat()
    print(f"{r['outcome']}: {sum(s['pass'] for s in r['suites'])} passed, {sum(s['fail'] for s in r['suites'])} failed"
          + (f" ({r['note']})" if r["note"] else ""))
    for s in r["suites"]:
        print(f"  {s['suite']:<20} {s['pass']:>5} pass {s['fail']:>3} fail {s['seconds']:>5} s"
              + ("" if s["complete"] else "  (not complete)") + ("  " + "; ".join(s["failed"][:3]) if s["failed"] else ""))
    return 0 if r["outcome"] == "passed" else 1


def status() -> int:
    hb = read_json(RESULTS / "heartbeat.json") or {}
    print("timer last ran:", hb.get("at"), "| next quick:", hb.get("next_quick"), "| next full:", hb.get("next_full"))
    cur = read_json(RESULTS / "current.json")
    if cur:
        print(f"going now: {cur.get('kind')} step {cur.get('step')}/{cur.get('steps')} {cur.get('suite')}")
    for r in past_runs()[:10]:
        print(f"{r.get('started')}  {r.get('kind'):<5} {r.get('outcome'):<7} by {r.get('by')}: "
              f"{sum(s.get('pass', 0) for s in r.get('suites') or [])} passed, "
              f"{sum(s.get('fail', 0) for s in r.get('suites') or [])} failed" + (f" ({r['note']})" if r.get("note") else ""))
    return 0


UNIT = """[Unit]
Description=Ask's security checks: heartbeat, schedule and admins' requests (deploy/security/checks.py)
After=docker.service
Requires=docker.service

[Service]
Type=oneshot
ExecStart=/usr/bin/env python3 {script} tick
Nice=10
TimeoutStartSec=5h
"""

TIMER = """[Unit]
Description=Ask's security checks, every minute (deploy/security/checks.py)

[Timer]
OnBootSec=2min
OnUnitInactiveSec=1min
AccuracySec=5s

[Install]
WantedBy=timers.target
"""


def install() -> int:
    if not is_root():
        print("run as root: sudo python3 checks.py install")
        return 1
    folders()
    Path("/etc/systemd/system/chiron-ask-checks.service").write_text(UNIT.format(script=Path(__file__).resolve()))
    Path("/etc/systemd/system/chiron-ask-checks.timer").write_text(TIMER)
    for cmd in (["systemctl", "daemon-reload"], ["systemctl", "enable", "--now", "chiron-ask-checks.timer"]):
        r = subprocess.run(cmd, capture_output=True, text=True)
        print(" ".join(cmd), "->", r.returncode, (r.stderr or "").strip()[:200])
    print("state:", STATE)
    return 0


def main(argv: list) -> int:
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    if len(argv) >= 2 and argv[1] == "tick":
        return tick()
    if len(argv) >= 3 and argv[1] == "run" and argv[2] in ("quick", "full"):
        return run_now(argv[2])
    if len(argv) >= 2 and argv[1] == "status":
        return status()
    if len(argv) >= 2 and argv[1] == "install":
        return install()
    print(__doc__.split("\n\n")[0])
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
