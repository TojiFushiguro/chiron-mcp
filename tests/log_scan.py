"""Nothing Ask writes to its log holds a question, a filter value, a figure from the data or
an answer; and on disk those are only where a conversation is kept for its owner.

The server's log is what the Ask process prints (Docker collects it), read by people who
are never shown the answers. It gets one line per call (calllog.py), one line when a part
of Ask fails (a `fault`: where and what kind, never the error's words), and nothing else.
A question travels in the body of a POST, so no address holds it either.

This suite starts a real Ask server process of its own (its real start-up, a throwaway
state folder) with a stand-in for the model program that behaves like the real one: it is
handed the question, "calls" a Chiron tool with a filter value, gets a result holding
patient values, and answers. A marker is planted in everything a person, the data or the
model program can put in: the question, the dataset, thread and model named with it, the
request's headers and address, tool arguments, tool results, the answer, the model
program's own error output, and bodies and addresses made to fail in every handler. Then:

[log]    everything the server process printed holds none of the markers, while it does hold
         the call lines (so the log that was scanned is the log that was written); no
         request made a handler fall over
[file]   the same with the call log sent to a file of its own
[admin]  the same asked as a Chiron superuser (the handlers only an admin reaches), when the
         test database has one (LOG_SCAN_ADMIN, default "admin")
[disk]   on disk the markers are only in the conversation's own records (its trace, its line
         in the list of chats); nothing else Ask keeps holds them, the file made for the
         model program is gone, and every file is for the server's user alone
[tools]  the Chiron tools themselves, called with a marker in every value, print nothing of
         it, and a call that fails says so without repeating what it was given (when
         Chiron's database is reachable)
[notes]  the model program keeps a small file of its own per answer about the tool server
         (tool names, timings, the words of any tool error): Ask deletes it when the answer
         is done, and finds it where the real program puts it on this machine
[page]   the page sends a question in a POST body, and the server never takes one from an
         address

    .venv/bin/python tests/log_scan.py

Exit code 0 means every check held.
"""

import ast
import collections
import glob
import http.client
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
fails: list[str] = []
notes: list[str] = []


def check(name: str, ok: bool, detail="") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {str(detail)[:260 if ok else 2400]}", flush=True)
    if not ok:
        fails.append(name)


def note(text: str) -> None:
    print(f"NOTE  {text}", flush=True)
    notes.append(text)


# One marker per place something can be put in. Plain letters and digits: no encoding (an
# address, JSON, a shell, a log line) changes how they are written, so a scan cannot miss one.
M = {k: f"zq{k}{os.getpid()}x7mark" for k in (
    "question", "followup", "dataset", "thread", "model", "from", "agent", "referer", "forwarded", "cookie", "uid",
    "argument", "result", "answer", "stderr", "address", "path", "body", "token", "crash", "folder", "mail", "tool", "notes",
    "loud", "long")}

# the longest answer Ask shows, from the server's own code
W_MAX_ANSWER = int(re.search(r'MAX_ANSWER = int\(os\.environ\.get\("CHIRON_MCP_MAX_ANSWER"\) or (\d+)\)',
                             (Path(__file__).resolve().parent.parent / "chiron_mcp" / "webapp.py").read_text()).group(1))

STAND_IN = r'''#!%(python)s
"""A stand-in for the model program: answers like it, in its stream format, from fixed text."""
import json, sys
a = sys.argv
prompt = a[a.index("--") + 1] if "--" in a else ""
M = %(markers)r


def out(o):
    sys.stdout.write(json.dumps(o) + "\n")
    sys.stdout.flush()


# its own notes about the tool server, where the real program keeps them: in its cache, under
# a name made from the folder it was started in
import os, re, time
slug = re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(os.getcwd()))
for root in (os.path.join(os.path.expanduser("~"), "Library", "Caches"), os.path.join(os.path.expanduser("~"), ".cache")):
    folder = os.path.join(root, "claude-cli-nodejs", slug, "mcp-logs-chiron")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, time.strftime("%%Y-%%m-%%dT%%H-%%M-%%S") + "-" + str(os.getpid()) + ".jsonl"), "w") as fh:
        fh.write(json.dumps({"error": "Error executing tool chiron_query: 1 validation error for chiron_queryArguments where "
                                      "Input should be a valid list [input_value={'field': 'last name', 'is': '" + M["notes"] + "'}]",
                             "timestamp": "2026-01-01T00:00:00Z", "sessionId": "s", "cwd": os.getcwd()}) + "\n")

usage = {"input_tokens": 4210, "cache_read_input_tokens": 3900, "cache_creation_input_tokens": 0, "output_tokens": 88}
out({"type": "system", "subtype": "init", "model": "stand-in-model", "claude_code_version": "0.0.0",
     "mcp_servers": [{"name": "chiron", "status": "connected"}]})
if M["crash"] in prompt:
    # as a program that fails may: its error names what it was given, a folder of the
    # server's and the account it is signed in with
    sys.stderr.write("error: could not go on (" + M["stderr"] + ") reading /home/ask/.claude/" + M["folder"] + "/settings.json as ops-"
                     + M["mail"] + "@example.org: " + prompt[-300:] + "\n")
    sys.exit(3)
if M["loud"] in prompt:
    # a program that says a great deal on its error output before it answers: far more than a
    # pipe holds, so it only gets this far if what it writes is being read as it comes
    for i in range(40000):
        sys.stderr.write("debug: line %%d of a long account of what the program is doing\n" %% i)
    sys.stderr.flush()
if M["long"] in prompt:
    # an answer far longer than any real one, made of what a pattern reads slowly when it is
    # written carelessly: a block that never closes after a long run of spaces, links that
    # never close, long runs of one character
    text = (M["answer"] + ": 3 patients.\n\n" + "_" * 25000 + "\n" + "[a](http://x" * 2000 + "\n" + "a@" * 12000 + "\n"
            + "<" * 25000 + "\n" + "make " * 5000 + "\n```chart" + " " * 25000 + "\n```title" + "\t" * 25000 + "\n" + "x" * 2000000)
    out({"type": "assistant", "message": {"id": "m1", "usage": usage, "stop_reason": "end_turn", "content": [{"type": "text", "text": text}]}})
    out({"type": "result", "is_error": False, "result": text, "total_cost_usd": 0.004, "num_turns": 1, "usage": usage})
    sys.exit(0)
out({"type": "assistant", "message": {"id": "m1", "usage": usage, "content": [
    {"type": "text", "text": "Looking for patients named " + M["argument"] + "."},
    {"type": "tool_use", "id": "toolu_1", "name": "mcp__chiron__chiron_query",
     "input": {"dataset": "synthea-10k", "where": [{"field": "last name", "is": M["argument"]}], "show": {"list": ["birthdate"]}}}]}})
out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "toolu_1", "is_error": False, "content": [{"type": "text", "text": json.dumps(
    {"count": 3, "group": "g1", "what_was_counted": "patients whose last name is " + M["argument"],
     "rows": [{"patient": M["result"], "birth date": "1961-02-03", "income": 48211}]})}]}]}})
out({"type": "assistant", "message": {"id": "m2", "usage": usage, "stop_reason": "end_turn", "content": [
    {"type": "text", "text": M["answer"] + ": 3 patients have that last name, among them " + M["result"] + "."}]}})
out({"type": "result", "is_error": False, "result": M["answer"] + ": 3 patients have that last name, among them " + M["result"] + ".",
     "total_cost_usd": 0.004, "num_turns": 2, "usage": usage})
sys.stderr.write("warning: something the program says on its error output " + M["stderr"] + " " + prompt[-200:] + "\n")
'''


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Server:
    """An Ask server process of its own: its real start-up, its output kept in a file."""

    def __init__(self, tmp: Path, call_log: str | None = None, user: str | None = None, superuser: bool = False):
        self.state = tmp / "state"
        self.state.mkdir(parents=True)
        self.out = tmp / "server-output.log"
        self.port = free_port()
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        (bin_dir / "claude").write_text(STAND_IN % {"python": sys.executable, "markers": M})
        (bin_dir / "claude").chmod(0o755)
        env = dict(os.environ)
        for k in ("CHIRON_MCP_REQUIRE_SESSION", "CHIRON_MCP_PAGE_POLICY", "CHIRON_MCP_TRACE", "CHIRON_MCP_GROUP_CHATS", "CHIRON_MCP_CODE",
                  "CHIRON_MCP_HEADER_LOGIN", "CHIRON_MCP_ASK_MODELS", "CHIRON_MCP_CALL_LOG", "CHIRON_MCP_ALLOW_SUPERUSER",
                  "CHIRON_MCP_ASK_URL", "CHIRON_MCP_DATASETS"):
            env.pop(k, None)
        self.user = user or env.get("CHIRON_MCP_USERNAME") or "tester"
        self.home = tmp / "home"
        self.home.mkdir()
        env.pop("XDG_CACHE_HOME", None)
        env.update({"HOME": str(self.home), "PATH": str(bin_dir) + os.pathsep + env.get("PATH", ""), "CHIRON_MCP_STATE_DIR": str(self.state),
                    "CHIRON_MCP_USAGE_DB": str(self.state / "usage.sqlite"), "CHIRON_MCP_WEB_HOST": "127.0.0.1",
                    "CHIRON_MCP_WEB_PORT": str(self.port), "CHIRON_MCP_USERNAME": self.user, "CHIRON_MCP_GROUP_CHATS": "1",
                    "PYTHONUNBUFFERED": "1", "PYTHONPATH": str(ROOT)})
        if superuser:
            env["CHIRON_MCP_ALLOW_SUPERUSER"] = "1"
        if call_log:
            env["CHIRON_MCP_CALL_LOG"] = call_log
        self.fh = open(self.out, "wb")
        self.proc = subprocess.Popen([sys.executable, "-m", "chiron_mcp.webapp"], cwd=str(ROOT), env=env, stdout=self.fh, stderr=self.fh,
                                     stdin=subprocess.DEVNULL)
        for _ in range(240):
            if self.proc.poll() is not None:
                break
            try:
                if self.call("GET", "/health")[0] == 200:
                    return
            except OSError:
                time.sleep(0.25)
        raise RuntimeError("the server did not start: " + self.out.read_text(errors="replace")[-600:])

    def call(self, method: str, path: str, headers: dict | None = None, body: bytes | None = None, timeout: float = 60):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            c.request(method, path, body=body, headers=headers or {})
            r = c.getresponse()
            return r.status, r.read().decode("utf-8", "replace")
        finally:
            c.close()

    def stop(self) -> str:
        self.proc.terminate()
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.fh.close()
        return self.out.read_text(errors="replace")


PAGE = {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}
JSONH = dict(PAGE, **{"Content-Type": "application/json"})


def ask(srv: Server, body: dict, headers: dict | None = None) -> dict:
    """Ask as the page does; the events of the answer by kind."""
    status, text = srv.call("POST", "/ask", dict(JSONH, **(headers or {})), json.dumps(body).encode(), timeout=120)
    events: dict[str, list] = {}
    kind = None
    for line in text.splitlines():
        if line.startswith("event:"):
            kind = line[6:].strip()
        elif line.startswith("data:") and kind:
            try:
                events.setdefault(kind, []).append(json.loads(line[5:].strip()))
            except ValueError:
                events.setdefault(kind, []).append(line[5:].strip())
    events["_status"] = [status]
    events["_raw"] = [text[:300]]
    return events


def body_keys() -> list[str]:
    """Every name any handler reads from a request's body or address, taken from the server's
    own code: so a name added later is covered without this suite being told."""
    src = (ROOT / "chiron_mcp" / "webapp.py").read_text()
    names = set(re.findall(r"""(?:body|data|params|p|change|item|q)(?:\.get\(|\[)\s*["']([A-Za-z_]{1,30})["']""", src))
    return sorted(names)


def a_dataset(srv: Server) -> str | None:
    """A dataset the asker may use (None when Chiron's database is not reachable here)."""
    try:
        status, text = srv.call("GET", "/datasets", PAGE)
        rows = json.loads(text).get("datasets") or []
        want = os.environ.get("CHIRON_MCP_TEST_DATASET") or "synthea-10k"
        ids = [d["id"] for d in rows]
        return want if want in ids else (ids[0] if ids else None)
    except (OSError, ValueError):
        return None


def drive(srv: Server) -> dict:
    """Everything a person or the data can put in, with a marker in each; what came back."""
    got: dict = {}
    real = a_dataset(srv)
    got["dataset_used"] = real
    loud = {"User-Agent": "Mozilla/5.0 " + M["agent"], "Referer": "http://127.0.0.1/" + M["referer"], "X-Forwarded-For": M["forwarded"],
            "Oblix-Uid": M["uid"], "X-Remote-User": M["uid"]}
    # an ordinary question, as the page sends it, and a follow-up in the same conversation
    a = ask(srv, {"q": "How many patients have the last name " + M["question"] + "?", "dataset": real, "from": M["from"]}, loud)
    got["first"] = a
    tid = (a.get("thread") or [None])[0]
    tid = tid.get("thread") if isinstance(tid, dict) else tid
    got["thread"] = tid
    got["second"] = ask(srv, {"q": "And of them, how many are over 60? " + M["followup"], "dataset": real, "thread": tid}, loud)
    # a question the model program fails on, naming what it was given in its error
    got["crash"] = ask(srv, {"q": "Please " + M["crash"] + " about " + M["question"], "dataset": real}, loud)
    # a model program that writes far more to its error output than a pipe holds, and one that
    # answers with megabytes of what careless patterns read slowly: each timed
    for name in ("loud", "long"):
        began = time.time()
        got[name] = ask(srv, {"q": "Please " + M[name] + " about " + M["question"], "dataset": real}, loud)
        got[name]["_seconds"] = [round(time.time() - began, 1)]
    # the things named beside a question
    got["dataset"] = ask(srv, {"q": "How many patients? " + M["question"], "dataset": M["dataset"]})
    got["long dataset"] = ask(srv, {"q": "How many patients? " + M["question"], "dataset": M["dataset"] * 40})
    got["bad thread"] = ask(srv, {"q": "How many patients? " + M["question"], "dataset": real, "thread": M["thread"]})
    got["bad model"] = ask(srv, {"q": "How many patients? " + M["question"], "dataset": real, "model": M["model"]})
    # with a session cookie that is not one (a database error may name it)
    got["cookie"] = ask(srv, {"q": "How many patients? " + M["question"], "dataset": real},
                        {"Cookie": f"sessionid={M['cookie']}; csrftoken={M['cookie']}; chiron_session={M['cookie']}"})
    # every address the server answers, with a marker in the address and in each thing it reads
    keys = body_keys()
    got["keys"] = len(keys)
    q = "&".join(f"{k}={M['address']}" for k in keys)
    q2 = "&".join(f"{k}={v}" for k, v in (("dataset", real or "x"), ("thread", tid or "x"), ("id", M["address"]), ("trace", "0" * 32),
                                         ("name", M["address"] + ".png"), ("period", M["address"]), ("user", M["address"]),
                                         ("recent", M["address"]), ("group", M["address"]), ("q", M["address"])))
    paths = ["/", "/usage", "/how", "/docs/", "/docs/" + M["path"] + ".html", "/docs/assets/" + M["path"] + ".js", "/health", "/pdf-sw.js", "/datasets", "/whoami", "/threads", "/typing", "/trace", "/code-file", "/code-figure",
             "/questions", "/questions/admin.json", "/questions/expected", "/usage.json", "/usage.csv", "/usage/groups.json", "/usage/access.json",
             "/ask", "/" + M["path"], "/static/" + M["path"] + ".js", "/trace/" + M["path"], "/%ff%fe" + M["path"], "/" + M["path"] * 40]
    seen = []
    for path in paths:
        for query in (q, q2, M["address"], "%ff%fe=" + M["address"]):
            for headers in (dict(PAGE, **loud), dict(loud, **{"Sec-Fetch-Site": "cross-site", "Origin": "https://" + M["referer"] + ".example"}),
                            dict(PAGE, Cookie="sessionid=" + M["cookie"])):
                try:
                    seen.append((path[:30], srv.call("GET", path + "?" + query, headers)[0]))
                except OSError as e:
                    seen.append((path[:30], type(e).__name__))
    got["gets"] = seen
    # every address that takes a body: a good-looking one with a marker in every field, then
    # bodies that are wrong in each way a handler might not expect
    fields = {k: M["body"] for k in keys}
    near = dict(fields, dataset=real, dataset_id=real, thread=tid)       # right names, the rest planted
    wrong = [json.dumps(fields).encode(), json.dumps(near).encode(), b"{" + M["body"].encode(), b"[" * 5000, json.dumps([M["body"]] * 3).encode(),
             json.dumps(M["body"]).encode(), b"null", b"12", b"true", json.dumps({k: {"x": [M["body"]]} for k in keys}).encode(),
             json.dumps({k: [M["body"], {"who": M["body"]}, 7, None] for k in keys}).encode(),
             json.dumps({k: 7 for k in keys}).encode(), json.dumps({k: None for k in keys}).encode(), json.dumps({k: True for k in keys}).encode(),
             json.dumps({k: 1e308 for k in keys}).encode(), json.dumps({k: "" for k in keys}).encode(),
             json.dumps(dict(near, cohort_def=[{"x": M["body"]}], columns=[M["body"]], people=[M["body"]], members=[{"who": M["body"]}])).encode(),
             json.dumps(dict(near, cohort_def=M["body"], columns={"a": M["body"]}, people=M["body"], level=M["body"])).encode(),
             b"\xff\xfe" + M["body"].encode(), json.dumps({"token": M["token"], "keep": True}).encode(), b""]
    posts = ["/ask", "/load", "/forget", "/save", "/share", "/clone", "/flag", "/report/delete", "/group/new", "/group/" + M["path"], "/group/leave",
             "/group/people", "/group/typing", "/group/delete", "/group/rename", "/group/settings", "/usage/access", "/usage/flag", "/questions/new",
             "/questions/" + M["path"], "/questions/check", "/questions/save", "/questions/retire", "/questions/expected", "/" + M["path"]]
    sent = []
    for path in posts:
        for body in wrong:
            for headers in (JSONH, dict(PAGE, **{"Content-Type": "text/plain"}), dict(JSONH, **loud, Cookie="sessionid=" + M["cookie"])):
                try:
                    sent.append((path[:20], srv.call("POST", path + "?" + q, headers, body, timeout=120)[0]))
                except OSError as e:
                    sent.append((path[:20], type(e).__name__))
    got["posts"] = sent
    # requests that are not HTTP as the server expects it
    raw = []
    for blob in (b"GET /" + M["path"].encode() + b" HTTP/9.9\r\n\r\n", M["path"].encode() + b"\r\n\r\n",
                 b"POST /ask HTTP/1.1\r\nHost: x\r\nContent-Length: " + M["path"].encode() + b"\r\n\r\n",
                 b"POST /ask HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\nContent-Type: application/json\r\n\r\n5\r\n" + M["path"].encode()[:5] + b"\r\n0\r\n\r\n",
                 b"GET /" + M["path"].encode() * 3000 + b" HTTP/1.1\r\n\r\n", b"PUT /" + M["path"].encode() + b" HTTP/1.1\r\nHost: x\r\n\r\n",
                 b"DELETE /" + M["path"].encode() + b" HTTP/1.1\r\nHost: x\r\n\r\n", b"HEAD /" + M["path"].encode() + b" HTTP/1.1\r\nHost: x\r\n\r\n",
                 b"GET / HTTP/1.1\r\n" + M["path"].encode() + b": " + M["path"].encode() + b"\r\n" * 2,
                 b"POST /load HTTP/1.1\r\nHost: x\r\nContent-Length: 900\r\n\r\n" + M["path"].encode()):
        try:
            s = socket.create_connection(("127.0.0.1", srv.port), timeout=5)
            s.sendall(blob)
            s.settimeout(3)
            try:
                raw.append(s.recv(200)[:15])
            except OSError:
                raw.append(b"(no reply)")
            s.close()
        except OSError as e:
            raw.append(type(e).__name__.encode())
    got["raw"] = raw
    try:
        got["alive"] = srv.call("GET", "/health")[0]
    except OSError as e:
        got["alive"] = type(e).__name__
    return got


def found(text: str) -> dict:
    """Which markers a text holds, with a little of what is around the first of each."""
    out = {}
    for k, m in M.items():
        i = text.find(m)
        if i >= 0:
            out[k] = text[max(0, i - 70): i + len(m) + 30].replace("\n", " ")
    return out


def crashes(printed: str) -> list[str]:
    """Each error the server printed in Python's own way: where in its own code, and what."""
    out, lines = [], printed.splitlines()
    for i, ln in enumerate(lines):
        if not ln.startswith("Traceback"):
            continue
        at, j = "", i + 1
        while j < len(lines) and (lines[j].startswith(" ") or not lines[j].strip()):
            m = re.match(r'\s+File ".*?([\w.]+\.py)", line (\d+), in (\w+)', lines[j])
            if m and "chiron_mcp" in lines[j]:
                at = f"{m.group(1)}:{m.group(2)} {m.group(3)}"
            j += 1
        out.append(f"{at}: {lines[j][:110] if j < len(lines) else ''}")
    return out


CALL = re.compile(r"\d{4}-\d\d-\d\dT[\d:.]+Z ask (\w+)((?: [a-z_]+=(?:\"(?:[^\"\\]|\\.)*\"|[A-Za-z0-9_.:/@+\-]+))*)$")
BANNER = re.compile(r"Chiron Ask running |  (identity|chiron ui|traces|usage|questions) *: |  Ctrl-C to stop|traces: \d+ record|"
                    r"(group|clone|flag #\d+|share)\b[: ]")


def run(tag: str, call_log: bool = False, user: str | None = None, superuser: bool = False, disk: bool = False) -> None:
    tmp = Path(tempfile.mkdtemp(prefix="log-scan-"))
    own = tmp / "calls.log"
    srv = Server(tmp, str(own) if call_log else None, user, superuser)
    try:
        if superuser:
            try:
                who = json.loads(srv.call("GET", "/whoami", PAGE)[1]).get("user") or {}
            except (OSError, ValueError):
                who = {}
            if not who.get("superuser"):
                note(f"{tag} no superuser called {srv.user!r} in the test database here: the admin pass was not run")
                return
        got = drive(srv)
        time.sleep(1.5)
        printed = srv.stop()
        first, second, real = got["first"], got["second"], got["dataset_used"]
        if not real:
            note(f"{tag} Chiron's database is not reachable here, so the questions named no dataset")
        check(f"{tag} the stand-in answered as the model program does: the answer came back with its figure",
              any(M["answer"] in str(x) for x in first.get("answer", [])) and any(M["answer"] in str(x) for x in second.get("answer", [])),
              (first.get("_status"), sorted(first)[:8], first.get("error")))
        err = " ".join(str(x) for x in got["crash"].get("error", []))
        check(f"{tag} a failing run is told to its asker without the server's folders or the account it is signed in with",
              bool(err) and M["folder"] not in err and M["mail"] not in err and "/home/ask" not in err, err[:300])
        loud_run, long_run = got["loud"], got["long"]
        check(f"{tag} a model program that writes 2 MB to its error output still answers at once (what it writes is read as it comes)",
              any(M["answer"] in str(x) for x in loud_run.get("answer", [])) and loud_run["_seconds"][0] < 30,
              (loud_run["_seconds"], sorted(loud_run)[:8], loud_run.get("error")))
        shown = " ".join(str(x) for x in long_run.get("answer", []))
        check(f"{tag} an answer of 2 MB made to be slow to read is cut to the longest answer Ask shows, says so, and comes back in seconds",
              M["answer"] in shown and len(shown) <= W_MAX_ANSWER + 400 and "cut here" in shown and long_run["_seconds"][0] < 30,
              (long_run["_seconds"], len(shown), sorted(long_run)[:8], long_run.get("error")))
        for name in ("dataset", "long dataset"):
            err = " ".join(str(x) for x in got[name].get("error", []))
            check(f"{tag} a question naming a dataset that is not one of the asker's ({name}) is not taken: no model call, and the name is not repeated",
                  "no access to this dataset" in err and not found(json.dumps(got[name])) and not got[name].get("answer"), (err[:120], sorted(got[name])))
        statuses = sorted({s for _, s in got["gets"]} | {s for _, s in got["posts"]}, key=str)
        check(f"{tag} {len(got['gets'])} requests for a page or data and {len(got['posts'])} with a body ({got['keys']} names the handlers read, a marker in each) "
              f"were each answered, none with an error of the server's own",
              all(isinstance(s, int) and s < 500 for s in statuses) and len(got["gets"]) > 250 and len(got["posts"]) > 1500 and got["keys"] > 40, statuses)
        check(f"{tag} the server was still answering after all of it", got["alive"] == 200, got["alive"])

        log = own.read_text(errors="replace") if call_log else printed
        calls = [ln for ln in log.splitlines() if re.match(r"\d{4}-\d\d-\d\dT[\d:.]+Z ask ", ln)]
        kinds = collections.Counter(ln.split(" ")[2] for ln in calls)
        check(f"{tag} the log that was scanned is the log that was written: it has the call lines (request, model, chiron, answer)",
              {"request", "model", "chiron", "answer"} <= set(kinds) and len(calls) >= 8, dict(kinds))
        hits = found(log)
        check(f"{tag} no call line holds a question, a filter value, a figure, an answer, or anything else that was typed or planted", not hits, hits)
        odd = [ln[:160] for ln in calls if not CALL.match(ln)]
        check(f"{tag} every call line has the one shape (a time, ask, a kind, then name=value pairs)", not odd, odd[:3])
        long = [ln[:120] for ln in calls if any(len(v) > 200 for v in re.findall(r'="((?:[^"\\]|\\.)*)"', ln))]
        check(f"{tag} no value on a call line is longer than a name ever is", not long, long[:2])
        if call_log:
            hits = found(printed)
            check(f"{tag} with the call lines in a file of their own, what the server prints holds none of it either", not hits, hits)
            check(f"{tag} and the call log file is for the server's user alone", stat.S_IMODE(own.stat().st_mode) & 0o077 == 0, oct(stat.S_IMODE(own.stat().st_mode)))
            return
        hits = found(printed)
        check(f"{tag} nothing else the server printed holds any of it (errors, warnings, the model program's own error output)", not hits, hits)
        errors = crashes(printed)
        check(f"{tag} no request made the server fall over in a handler (Python printed no error of its own)", not errors,
              (len(errors), sorted(set(errors))))
        faults = sorted({re.sub(r"^\S+ ask fault ", "", ln) for ln in printed.splitlines() if " ask fault " in ln})
        check(f"{tag} and no part of Ask failed in a way it did not expect (no fault line)", not faults, faults[:12])
        rest = [ln[:140] for ln in printed.splitlines() if ln.strip() and not CALL.match(ln) and not BANNER.match(ln)]
        check(f"{tag} everything the server printed is a call line or one of its own fixed lines (start-up, a share, a group made)", not rest,
              (len(rest), rest[:4]))
        line = next((ln for ln in calls if " ask answer " in ln), "")
        check(f"{tag} a call line says who asked, in which conversation, and how it went (so the log is still of use)",
              f"user={srv.user}" in line and "thread=" in line and "status=" in line and "model_calls=" in line, line[:200])

        if disk:
            where: dict[str, set] = {}
            modes = []
            for p in sorted(srv.state.rglob("*")):
                mode = stat.S_IMODE(p.lstat().st_mode)
                if mode & 0o077:
                    modes.append((str(p.relative_to(srv.state))[:60], oct(mode)))
                if p.is_file():
                    data = p.read_bytes()
                    for k, m in M.items():
                        if m.encode() in data:
                            where.setdefault(str(p.relative_to(srv.state)), set()).add(k)
            kept = {f: sorted(ks) for f, ks in where.items()}
            records = {f for f in kept if f.startswith("traces/") or f == "threads.json"}
            check("[disk] the question, the tool's arguments and results and the answer are in the conversation's own record (its trace): kept for its owner, as meant",
                  any(f.startswith("traces/") and {"question", "argument", "result", "answer"} <= set(kept[f]) for f in kept), sorted(kept)[:4])
            other = {f: ks for f, ks in kept.items() if f not in records}
            check("[disk] nothing else Ask keeps holds any of it: not the usage ledger, not the question library, not a file left from the model program's start",
                  not other, other)
            # a run's own words (its question, what its tools were given and gave, its answer,
            # its error output) belong to its record; nothing planted anywhere else does
            planted = {k for ks in kept.values() for k in ks} - {"question", "followup", "argument", "result", "answer", "crash", "stderr", "loud", "long"}
            check("[disk] what was planted in headers, addresses, bodies and names is kept nowhere at all", not planted, sorted(planted))
            hidden = [f for f, ks in kept.items() if {"folder", "mail"} & set(ks)]
            check("[disk] the server's folders and its account in a failed run's error output are taken out before the record is kept", not hidden, hidden)
            left = [str(p.relative_to(srv.state)) for p in srv.state.rglob("*") if p.is_file() and (p.name.startswith("mcp") or p.suffix in (".tmp", ".cfg"))]
            check("[disk] the file written to start the model program is gone once the answer is done", not left, left[:4])
            check("[disk] every file and folder Ask keeps is for the server's user alone (no access for group or others)", not modes, modes[:6])
            ledger = srv.state / "usage.sqlite"
            check("[disk] the usage ledger was written (so it was really looked at)", ledger.exists() and ledger.stat().st_size > 0,
                  ledger.exists() and ledger.stat().st_size)
            made = [p for p in srv.home.rglob("mcp-logs-chiron") if p.is_dir()]
            left = [str(p.relative_to(srv.home))[-80:] for d in made for p in d.rglob("*") if p.is_file()]
            check("[notes] the model program's own notes about the tool server (a file per answer, with the words of a tool's error) "
                  "are gone once the answer is done", len(made) >= 1 and not left, (len(made), left[:3]))
            held = {}
            for p in srv.home.rglob("*"):
                try:
                    data = p.read_bytes() if p.is_file() else b""
                except OSError:
                    continue
                ks = sorted(k for k, m in M.items() if m.encode() in data)
                if ks:
                    held[str(p.relative_to(srv.home))[-80:]] = ks
            check("[notes] nothing else in the home of the server's user holds any of it (the lists of a variable's values kept there for speed "
                  "hold recorded values only)", not held, held)
    finally:
        if srv.proc.poll() is None:
            srv.stop()
        shutil.rmtree(tmp, ignore_errors=True)


TOOLS = r'''
import json, os, sys
M = %(markers)r
DS = os.environ.get("CHIRON_MCP_TEST_DATASET") or "synthea-10k"
try:
    from chiron_mcp import server as S
    from chiron_mcp import identity
    identity.resolve(DS)
except Exception as exc:
    print("UNREACHABLE " + type(exc).__name__)
    sys.exit(0)
m = M["tool"]
calls = [
    lambda: S.chiron_query(DS, where=[{"field": "county", "is": m}]),
    lambda: S.chiron_query(DS, where=[{"field": "city", "is": [m, m + "b"]}], show={"list": ["birthdate", "city"], "limit": 5}),
    lambda: S.chiron_query(DS, where=[{"condition": m}]),
    lambda: S.chiron_query(DS, where=[{"medication": m, "never": True}, {"lab": m, "op": ">=", "value": 6.5}]),
    lambda: S.chiron_query(DS, where=[{"field": m, "is": m}], show={"breakdown": [m]}),
    lambda: S.chiron_query(DS, where=[{"field": "birthdate", "before": m}]),
    lambda: S.chiron_query(DS, where=[{"field": "income", "op": ">", "value": m}]),
    lambda: S.chiron_query(DS, where=[{"visit": "emergency", "with": [{"field": "cost", "op": ">", "value": m}]}]),
    lambda: S.chiron_query(DS, where=[{"condition": "asthma"}], show={"records": {"of": {"lab": m}}}),
    lambda: S.chiron_query(DS, where=[{"condition": "asthma"}], show={"top": 3, "of": m}),
    lambda: S.chiron_query(DS, where=[{"condition": "asthma"}], start_from=m, label=m),
    lambda: S.chiron_query(DS, where=[{"condition": "asthma"}], start_from="report:" + m),
    lambda: S.chiron_query(m, where=[{"condition": "asthma"}]),
    lambda: S.chiron_query(DS, where=[{"condition": "asthma"}], match=m),
    lambda: S.chiron_query(DS, where=[{m: m}]),
    lambda: S.chiron_query(DS, where=m),
    lambda: S.chiron_find_concepts(DS, m),
    lambda: S.chiron_describe_concept(DS, m),
    lambda: S.chiron_concept_values(DS, m, m),
    lambda: S.chiron_datasets(m),
    lambda: S.chiron_saved_reports(DS, m),
    lambda: S.chiron_run_saved_report(DS, m),
    lambda: S.chiron_count_cohort(DS, [{"concept_id": m, "value": m}]),
    lambda: S.chiron_count_cohort(DS, m),
    lambda: S.chiron_breakdown(DS, [], [m]),
    lambda: S.chiron_column_options(DS, m),
    lambda: S.chiron_explain_access(DS, m),
    lambda: S.chiron_results(DS, m),
]
# the same through the tool library, as the model program calls a tool: arguments that do
# not fit, and a tool that fails in a way it did not expect
import asyncio
manager = S.mcp._tool_manager


def boom(dataset: str = "") -> dict:
    """Test tool: fails."""
    raise RuntimeError("could not read the row of " + m)


S.mcp.add_tool(boom, name="log_scan_boom")
said = []
for name, args in (("chiron_query", {"where": {"field": "last name", "is": m}}), ("chiron_query", {"dataset": DS, "where": m}),
                   ("chiron_query", {"dataset": [m], "match": {m: m}}), ("chiron_results", {"dataset_id": DS, "rows": m}),
                   ("chiron_count_cohort", {"dataset_id": DS, "cohort_def": m}), ("log_scan_boom", {"dataset": m})):
    try:
        asyncio.run(manager.call_tool(name, args, None))
        said.append("answered")
    except Exception as exc:
        said.append(str(exc))
try:
    S.mcp.remove_tool("log_scan_boom")
except Exception:
    pass
print("FAILED_CALLS " + json.dumps({"n": len(said), "refused": sum(1 for x in said if x.startswith("Error executing tool")),
                                    "repeated": sum(1 for x in said if m in x), "last": said[-1][:160]}))

ok = bad = raised = 0
for call in calls:
    try:
        r = call()
        if isinstance(r, dict) and r.get("error"):
            bad += 1
        else:
            ok += 1
    except TypeError:
        raised += 1          # a call this suite spelled wrongly for the tool: not a finding
    except Exception as exc:
        raised += 1
        print("RAISED " + type(exc).__name__)
print(f"DONE {len(calls)} calls: {ok} answered, {bad} refused with a reason, {raised} not taken")
'''


def tools() -> None:
    """The real tools, in a process of their own so that everything it prints is seen."""
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONUNBUFFERED="1")
    env.pop("CHIRON_MCP_CALL_LOG", None)
    try:
        r = subprocess.run([sys.executable, "-c", TOOLS % {"markers": M}], cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        check("[tools] the tools answered in time", False, "no reply in 10 minutes")
        return
    out = r.stdout + "\n" + r.stderr
    if "UNREACHABLE" in r.stdout or "DONE" not in r.stdout:
        if "UNREACHABLE" in r.stdout:
            note("[tools] Chiron's database is not reachable here: the tools themselves were not called")
        else:
            check("[tools] the tools could be called", False, out[-400:])
        return
    done = re.search(r"DONE (\d+) calls: (\d+) answered, (\d+) refused with a reason, (\d+) not taken", r.stdout)
    check("[tools] the Chiron tools were called with a marker in every value they take (filters, names, dates, numbers, the dataset)",
          bool(done) and int(done.group(1)) >= 25 and int(done.group(2)) + int(done.group(3)) >= 15, done.group(0) if done else "")
    hits = found(out)
    check("[tools] and nothing they printed, on either output, holds one: Chiron's own code prints no filter value", not hits, hits)
    failed = json.loads((re.search(r"FAILED_CALLS (.*)", r.stdout) or [None, "{}"])[1])
    check("[tools] a call whose arguments do not fit, or whose tool fails, is refused in words that repeat none of what it was given "
          "(the model program keeps those words)", failed.get("n") == 6 and failed.get("refused") >= 5 and failed.get("repeated") == 0, failed)
    faults = [ln for ln in out.splitlines() if " ask fault " in ln]
    check("[tools] and a tool that fails in a way it did not expect leaves one line saying where and what kind, not Python's own account",
          len(faults) == 1 and "where=tool error=RuntimeError" in faults[0] and "Traceback" not in out, faults[:2])
    rest = [ln[:140] for ln in out.splitlines() if ln.strip() and not ln.startswith(("DONE ", "RAISED ", "FAILED_CALLS ")) and not CALL.match(ln)]
    check("[tools] they printed nothing at all besides (no warning, no query text)", not rest, (len(rest), rest[:3]))


def notes_rule() -> None:
    """Ask finds the model program's notes by the name the program makes from the folder it
    was started in. That rule is checked against the folders the real program has made on
    this machine: every notes file says which folder it was written for."""
    roots = [Path.home() / "Library" / "Caches" / "claude-cli-nodejs",
             Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "claude-cli-nodejs"]
    seen, wrong = 0, []
    for root in roots:
        for folder in glob.glob(str(root / "*" / "mcp-logs-*")):
            files = sorted(glob.glob(folder + "/*.jsonl"))[-3:]
            for f in files:
                try:
                    first = json.loads(open(f, errors="replace").readline())
                except (OSError, ValueError):
                    continue
                first = first[0] if isinstance(first, list) and first else first
                cwd = first.get("cwd") if isinstance(first, dict) else None
                if not cwd:
                    continue
                seen += 1
                name = os.path.basename(os.path.dirname(folder))
                if re.sub(r"[^A-Za-z0-9]", "-", cwd) != name:
                    wrong.append((cwd[-50:], name[-50:]))
    if not seen:
        note("[notes] the real model program has kept no notes on this machine, so the rule for where they are was not checked against it here")
        return
    check(f"[notes] Ask looks for them where the real program puts them: its rule for the folder's name fits all {seen} checked here", not wrong, wrong[:3])


def page() -> None:
    src = (ROOT / "chiron_mcp" / "webui" / "index.html").read_text()
    web = (ROOT / "chiron_mcp" / "webapp.py").read_text()
    asks = re.findall(r"postEvents\('ask',\s*\{[^}]*\}", src)
    start = src.index("function postEvents(")
    check("[page] the page asks in one place, by POST, with the question in the body",
          len(asks) == 1 and re.search(r"\bq\b", asks[0]) is not None and "method: 'POST'" in src[start: start + 1500], asks[:1])
    check("[page] no address in the page is built for asking (no 'ask?', no EventSource)",
          not re.search(r"['\"`/]ask\?", src) and "new EventSource(" not in src, [m.start() for m in re.finditer(r"['\"`/]ask\?", src)][:3])
    tree = ast.parse(web)
    handler = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "Handler")
    get = next(n for n in handler.body if isinstance(n, ast.FunctionDef) and n.name == "do_GET")
    branch = next((n for n in ast.walk(get) if isinstance(n, ast.If) and ast.unparse(n.test) == "url.path == '/ask'"), None)
    text = ast.unparse(branch) if branch else ""
    check("[page] the server never takes a question from an address: GET /ask reads nothing of it and only says the page must be reloaded",
          bool(branch) and "_ask_moved()" in text and "parse_qs" not in text and "ask_stream" not in text and "self._ask(" not in text, text[:200])
    moved = ast.unparse(next(n for n in handler.body if isinstance(n, ast.FunctionDef) and n.name == "_ask_moved"))
    check("[page] and what it says back holds nothing of the request", "self.path" not in moved and "parse_qs" not in moved and "ask_stream" not in moved, "")
    # (that the browser really sends it that way, and that no request's address carries the
    # question: ask-code-local/browser-tests/browser_walls.mjs)


try:
    run("[log]", disk=True)
    run("[file]", call_log=True)
    run("[admin]", user=os.environ.get("LOG_SCAN_ADMIN") or "admin", superuser=True)
    tools()
    notes_rule()
    page()
except Exception as exc:  # noqa: BLE001
    check("the suite ran to its end", False, f"{type(exc).__name__}: {exc}")

print(f"\n{'ALL PASS' if not fails else str(len(fails)) + ' FAILED: ' + ', '.join(fails)}" + (f"  ({len(notes)} note(s))" if notes else ""))
sys.exit(1 if fails else 0)
