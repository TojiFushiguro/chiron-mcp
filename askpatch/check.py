"""Check the Ask add-on end to end, through the same front door a browser uses.

    python3 check.py                      # from the askpatch/ directory, after compose up
    python3 check.py --user alice --dataset synthea-10k
    python3 check.py --url https://other.example.org   # through another front door than PUBLIC_URL
    python3 check.py --ask-url http://localhost:8900   # Ask opened directly (ASK_URL), no web server
    python3 check.py --code               # only the code tool's boxes: a line of Python and one of R

Standard library only. Reads askpatch/.env for PUBLIC_URL and ASK_BIND, makes a real
Chiron login session inside the ask container (no password is typed or sent), and then
asks a question as that person. The account comes from --user, else ASK_CHECK_USER in
.env, else demouser; it needs access to a dataset (--dataset, ASK_CHECK_DATASET, or the
first it can see). An admin account works too. It checks that Ask's Chiron tools started
(an answer can name the right count without them), and deletes its question from that
person's conversations afterwards. With the code tool on (ASK_CODE=1) it also runs both
boxes and asks a second question that needs code. Exit code 0 means every check passed.
"""

import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
results = []

# Inside the ask container: of the Chiron logins live now (not the check's own), how many
# Ask cannot read. With another SECRET_KEY than Chiron's it can read none of them, and
# everyone is told to log in, while the check's own login, made by Ask, still works.
READ_LOGINS = """
import logging
from chiron_mcp.bootstrap import ensure_django
ensure_django()
logging.disable(logging.WARNING)  # one "Session data corrupted" per login it cannot read
from django.contrib.sessions.models import Session
from django.utils import timezone
live = Session.objects.filter(expire_date__gt=timezone.now()).order_by("-expire_date")[:500]
seen = [s.get_decoded() for s in live]
people = [d for s, d in zip(live, seen) if not d.get("ask_check")]
print(sum(1 for d in people if not d), len(people))
"""

# Inside the ask container: one line of Python and one of R, sent to the runner the way an
# answer sends them. No account is used and no question is asked.
CODE_PROBE = """
import json
from chiron_mcp import coderun
said = {}
for language, code in (("python", "print(6 * 7)"), ("r", "cat(6 * 7)")):
    try:
        r = coderun._send({"language": language, "code": code, "who": "check", "thread": "check"}, b"")
        said[language] = (r.get("stdout") or r.get("problem") or r.get("refused") or "nothing printed")[:160]
    except Exception as exc:
        said[language] = str(exc)[:160]
print(json.dumps(said))
"""


def env():
    out = {}
    p = HERE / ".env"
    if not p.exists():
        sys.exit("askpatch/.env is missing: copy env.example to .env and fill it in")
    for line in p.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def arg(name, default=None):
    if name in sys.argv:
        i = sys.argv.index(name)
        if i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return default


def get(url, headers=None, timeout=30, data=None):
    """(status, body, seconds between the first and the last byte); status 0 with the
    reason as the body when nothing answered. With `data`, a JSON POST (how a question is
    sent: in the body, so it is in no address and no web server's log)."""
    headers = dict(headers or {})
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, headers=headers, method="POST" if data is not None else "GET",
                                 data=json.dumps(data).encode() if data is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            # Line by line: a read of a fixed size would wait for that many bytes, and a
            # short answer's events would all seem to arrive together at the end.
            lines, first = [], None
            while True:
                line = r.readline()
                if not line:
                    break
                if first is None:
                    first = time.monotonic()
                lines.append(line)
            spread = (time.monotonic() - first) if first else 0.0
            return r.status, b"".join(lines).decode("utf-8", "replace"), spread
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), 0.0
    except (urllib.error.URLError, OSError) as e:
        return 0, f"no answer: {getattr(e, 'reason', e)}", 0.0


def post(url, body, headers=None, timeout=30):
    """(status, body) of a JSON POST; status 0 when nothing answered."""
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as e:
        return 0, f"no answer: {getattr(e, 'reason', e)}"


def in_container(*cmd, extra_env=None):
    """Run a command inside the ask container; the last line of its output, or ''."""
    full = ["docker", "compose", "exec", "-T"]
    for k, v in (extra_env or {}).items():
        full += ["-e", f"{k}={v}"]
    full += ["ask", *cmd]
    # stdin closed: nothing here reads it, and Chiron's tools server, started by hand
    # below, would otherwise wait for input
    r = subprocess.run(full, cwd=HERE, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    lines = r.stdout.strip().splitlines()
    return (lines[-1] if lines else ""), r.stderr.strip()


def last_line(text):
    """The last line of an error: Python ends a traceback with its message."""
    lines = [ln.strip() for ln in (text or "").splitlines()
             if ln.strip() and not re.fullmatch(r"exit status \d+", ln.strip())]
    return lines[-1][-200:] if lines else ""


def forget_login(session):
    """The check's own login is not left behind."""
    if session and re.fullmatch(r"[0-9a-z]{20,}", session):
        in_container("python", "-c", "from chiron_mcp.bootstrap import ensure_django; ensure_django(); "
                     "from django.contrib.sessions.models import Session; "
                     f"Session.objects.filter(session_key='{session}').delete()")


def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""))


def switched_on(e):
    return e.get("ASK_CODE", "").strip().lower() == "1"


def code_box():
    """The code tool's two boxes, each with one line of code."""
    out, err = in_container("python", "-c", CODE_PROBE)
    try:
        said = json.loads(out)
    except ValueError:
        said = {}
    for language, name in (("python", "Python"), ("r", "R")):
        told = str(said.get(language) or "").strip()
        check(f"the code box runs {name}", told == "42",
              "" if told == "42" else told or last_line(err) or "no answer: docker compose ps runner")


def code_question(ask, cookie, dataset, count, user):
    """A question that needs code, as that person: it must run in a box and find Chiron's
    own count. Someone who sees only counts must not be offered the tool at all."""
    _, body, _ = get(f"{ask}/datasets?dataset={urllib.parse.quote(dataset)}", cookie)
    try:
        info = json.loads(body)
    except ValueError:
        info = {}
    if info.get("access_level") not in ("deid", "phi"):
        check(f"{user} sees only counts, so is not offered code", info.get("code") is False)
        return
    if info.get("code") is not True:
        check(f"{user} is offered the code tool", False,
              "ASK_CODE_USERS leaves this account out, or: docker compose up -d")
        return
    status, body, _ = get(f"{ask}/ask", cookie, timeout=300, data={
        "q": "Use the code tool: in Python, load every patient and print how many there are. "
             "Give me that number.", "dataset": dataset})
    events = dict(re.findall(r"event: (\w+)\ndata: (.*)", body))

    def said(name, empty):
        try:
            return json.loads(events.get(name) or "null") or empty
        except ValueError:
            return empty

    runs = said("code", {}).get("runs") or []
    good = [r for r in runs if r.get("ok")]
    check("an answer runs code in a box", bool(good),
          f"{len(good)} of {len(runs)} run(s) worked" if runs else
          str(said("error", "") or said("answer", "") or f"HTTP {status}")[:140].replace("\n", " "))
    if good:
        printed = {int(n.replace(",", "")) for r in good
                   for n in re.findall(r"\d{1,3}(?:,\d{3})+(?!\d)|\d+", str(r.get("printed") or ""))}
        check("the code found Chiron's count", count in printed, f"{count} expected")
    thread = said("thread", "")
    if thread:
        st, out = post(f"{ask}/forget", {"thread": thread}, cookie)
        if st != 200 or '"forgotten": true' not in out:
            print(f"     (the check's conversation stays in {user}'s list: delete it there)")


def tools_started(end):
    """(passed, detail) for Ask's Chiron tools, from the trace at the end of an answer."""
    failed = [c for c in end.get("checks") or [] if c.get("title") == "Chiron's tools did not start"]
    calls = (end.get("stats") or {}).get("tool_calls")
    if failed:
        return False, ("often CHIRON_SETTINGS, or a package for requirements-extra.txt "
                       "(the guide's \"If something goes wrong\")")
    return True, f"{calls} Chiron call(s) in this answer" if calls is not None else ""


def main():
    e = env()
    if "--code" in sys.argv:
        code_box()
        print(f"\n{sum(results)}/{len(results)} passed")
        return 0 if all(results) else 1
    base = (arg("--url") or e.get("PUBLIC_URL", "")).rstrip("/")
    if not base:
        sys.exit("PUBLIC_URL is not set in askpatch/.env")
    bind = e.get("ASK_BIND", "127.0.0.1:8900")
    local = "http://" + (bind if ":" in bind else f"127.0.0.1:{bind}")
    # Where browsers reach Ask: <PUBLIC_URL>/ask through the web server in front of
    # Chiron, or, for a Chiron on this computer with no web server, ASK_URL directly.
    ask = (arg("--ask-url") or e.get("ASK_URL") or base + "/ask").rstrip("/")
    direct = ask != base + "/ask"
    user = arg("--user", e.get("ASK_CHECK_USER") or "demouser")
    dataset = arg("--dataset", e.get("ASK_CHECK_DATASET") or "")
    print(f"checking {base} (Ask at {ask}, container at {local}) as {user}\n")

    status, body, _ = get(local + "/health", timeout=10)
    try:
        health = json.loads(body)
    except ValueError:
        health = {}
    check("the Ask container answers", status == 200 and health.get("ok") is True,
          f"HTTP {status}" if status else body)
    check("Ask answers only people logged into Chiron", health.get("require_session") is True)

    status, body, _ = get(base + "/accounts/login/")
    if status == 200 and "login" in body.lower():
        check("Chiron's login page", True)
    else:
        # A site where a sign-on gateway logs people in has no login page of Chiron's
        # own (404). Its front page answering is what matters here.
        front, fbody, _ = get(base + "/")
        check(f"Chiron answers at {base}", front == 200,
              "no login page of its own: people sign in through a gateway" if front == 200
              else f"HTTP {front}" if front else fbody)

    status, body, _ = get(ask + "/")
    check(f"the Ask page at {ask}" if direct else "the Ask page through the site (the /ask route)",
          status == 200 and "Ask Chiron" in body, f"HTTP {status}" if status else body)
    if status != 200:
        print("     Nothing answers at ASK_URL: it should name the port in ASK_BIND." if direct else
              "     The web server does not forward /ask to the Ask container yet; see proxy/.")

    session, err = in_container("python", "/app/deploy/mint_session.py", user)
    check(f"a Chiron session for {user}", bool(re.fullmatch(r"[0-9a-z]{20,}", session or "")),
          "made inside the ask container" if session else last_line(err))
    # the login cookie's name: Django's SESSION_COOKIE_NAME, "sessionid" unless renamed
    name, _ = in_container("python", "-c", "from chiron_mcp.bootstrap import ensure_django; "
                           "ensure_django(); from django.conf import settings; "
                           "print(settings.SESSION_COOKIE_NAME)")
    name = name if re.fullmatch(r"[A-Za-z0-9_.-]+", name or "") else "sessionid"
    cookie = {"Cookie": f"{name}={session}"} if session else {}

    out, _ = in_container("python", "-c", READ_LOGINS)
    m = re.fullmatch(r"(\d+) (\d+)", out or "")
    if m and int(m.group(2)):
        unread, live = int(m.group(1)), int(m.group(2))
        check("Ask can read people's Chiron logins", unread < live,
              f"{live - unread} of {live} live login(s)" if unread < live else
              f"none of the {live} live login(s): SECRET_KEY in .env must be Chiron's own")
    elif m:
        print("     (nobody is logged in to Chiron now, so reading people's logins is not checked)")

    status, body, _ = get(f"{ask}/datasets?dataset={urllib.parse.quote(dataset)}", cookie)
    try:
        info = json.loads(body)
    except ValueError:
        info = {}
    who = info.get("identity")
    check("Ask knows who is logged in", who == user, f"identity {who!r}, HTTP {status}")
    if not dataset:
        usable = [d.get("dataset_id") or d.get("id") for d in info.get("datasets", [])
                  if d.get("accessible", True)]
        dataset = next((d for d in usable if d), "")
    check(f"{user} can see a dataset", bool(dataset), dataset)
    if not dataset:
        forget_login(session)
        print(f"\n{sum(results)}/{len(results)} passed")
        return 1

    # As that person. An admin (superuser) account works too: the count helper refuses
    # one unless told it is the person acting as themselves, as the Ask server does for
    # a superuser's own login.
    out, err = in_container("python", "/app/deploy/count_subjects.py", dataset,
                            extra_env={"CHIRON_MCP_USERNAME": user, "CHIRON_MCP_ALLOW_SUPERUSER": "1"})
    count = int(out) if out.isdigit() else None
    check(f"Chiron counts {dataset}", count is not None, f"{count} subjects" if count else last_line(err))

    status, body, spread = get(f"{ask}/ask", cookie, timeout=300,
                               data={"q": "How many patients are in this dataset?", "dataset": dataset})
    events = dict(re.findall(r"event: (\w+)\ndata: (.*)", body))
    answer = json.loads(events["answer"]) if "answer" in events else ""
    error = json.loads(events["error"]) if "error" in events else ""
    try:
        end = json.loads(events.get("trace_end") or "{}")
    except ValueError:
        end = {}
    try:
        thread = json.loads(events.get("thread") or '""')
    except ValueError:
        thread = ""
    if error and re.search(r"claude account|/login|not logged in|authentication", error, re.I):
        check("Ask answers a question", False, "the container is not logged in to a model yet: "
              "docker compose exec -it ask claude, then /login (or set the Bedrock lines in .env)")
    else:
        # a figure may be grouped with commas or spaces: "10,000", "10 000"
        figures = {int(re.sub(r"[, \u00a0\u202f]", "", n))
                   for n in re.findall(r"\d{1,3}(?:[, \u00a0\u202f]\d{3})+(?!\d)|\d+", answer)}
        check("Ask answers a question with Chiron's count", bool(answer) and count in figures,
              (answer or error or f"HTTP {status}")[:140].replace("\n", " "))
        # The events of an answer arrive over its whole run; a proxy that buffers hands
        # them over all at once at the end, and the page then shows nothing until then.
        if answer:
            check("answers stream to the browser" if direct else "answers stream through the web server",
                  spread > 1.0,
                  f"{spread:.1f} s between the first and the last event")
    # The model can name the right count from the dataset's description alone, so the
    # answer passing says nothing about Chiron's tools. The trace says whether they started.
    if end:
        ok, detail = tools_started(end)
        if not ok:
            # Why: the tools server's own words, which reach no log. Started by hand as
            # that person it says "bound to ..." when it can start, or its reason.
            _, err = in_container("chiron-mcp", extra_env={"CHIRON_MCP_USERNAME": user,
                                                            "CHIRON_MCP_ALLOW_SUPERUSER": "1"})
            reason = [ln for ln in err.splitlines() if ln.strip()
                      and not ln.startswith("chiron-mcp: the host Chiron lacks")  # a note, not a reason
                      and not re.fullmatch(r"exit status \d+", ln.strip())]      # docker compose's own
            if reason:
                detail = "the tools say: " + reason[-1].strip()[-220:]
        check("Ask's Chiron tools started", ok, detail)
    elif answer or error:
        print("     (Ask's traces are off, so whether its Chiron tools started is not checked)")
    # The check's question is not left in that person's list of conversations.
    if thread and session:
        st, out = post(f"{ask}/forget", {"thread": thread}, cookie)
        if st != 200 or '"forgotten": true' not in out:
            print(f"     (the check's conversation stays in {user}'s list: delete it there)")

    # The code tool, where it is switched on (ASK_CODE=1 in .env).
    if switched_on(e):
        code_box()
        if session:
            code_question(ask, cookie, dataset, count, user)

    forget_login(session)

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
