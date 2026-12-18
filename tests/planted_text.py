"""The most that text planted in the data could make Ask do (chiron_mcp/server.py, webapp.py).

The model reads names, values and what other people typed, and any of that could be worded
as an instruction. It can act only through the tools it is handed. So this test keeps the
list of what those tools are able to change, and fails when that list grows: a new tool, a
new write, or a new way out has to be looked at and added here by hand.

[tools]   every tool is on this test's list, as one that reads or one that changes something,
          and Ask hands the model the ones it should and no other
[change]  a tool that changes something: only with the operator's switch on, only what the
          asker made themselves, and a deletion needs the report's exact name
[reach]   no tool can share a chat, remove one, change who sees what, start a program or
          send anything anywhere

It does not show what a model does when it reads such text (that needs a model and planted
data); it shows the worst that could happen if the model did everything the text said.

The code is read, not run: no model, no database, no network.

    .venv/bin/python tests/planted_text.py

Exit code 0 means every check held.
"""

import ast
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
PKG = ROOT / "chiron_mcp"
SRC = {p.stem: p.read_text() for p in sorted(PKG.glob("*.py"))}
TREE = {name: ast.parse(text) for name, text in SRC.items()}

fails: list[str] = []


def check(name: str, ok: bool, detail="") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {str(detail)[:300]}")
    if not ok:
        fails.append(name)


def whole(part, tag: str) -> None:
    """Run one part; if it stops halfway that is a failure of the part, and the next still runs."""
    try:
        part()
    except Exception as exc:  # noqa: BLE001
        check(f"[{tag}] this part of the test ran to its end", False, f"{type(exc).__name__}: {str(exc)[:200]}")


def functions(module: str) -> dict[str, str]:
    """Every function in a module (methods and inner ones too), by name, with its source."""
    lines = SRC[module].splitlines()
    return {n.name: "\n".join(lines[n.lineno - 1:n.end_lineno]) for n in ast.walk(TREE[module])
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def owner(module: str, line: int) -> str:
    """The innermost function a line is in."""
    inside = [(n.lineno, n.name) for n in ast.walk(TREE[module])
              if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.lineno <= line <= n.end_lineno]
    return max(inside)[1] if inside else "<module>"


def code_lines(module: str):
    """(line number, text) of every line that is code, not a comment."""
    for i, text in enumerate(SRC[module].splitlines(), 1):
        if not text.strip().startswith("#"):
            yield i, text


def imports(module: str) -> set[str]:
    """The modules of this package a module brings in, anywhere in it."""
    out = set()
    for n in ast.walk(TREE[module]):
        if isinstance(n, ast.ImportFrom):
            if n.level and not n.module:
                out |= {a.name for a in n.names}
            elif n.level:
                out.add(n.module.split(".")[0])
            elif n.module == "chiron_mcp":
                out |= {a.name for a in n.names}
            elif n.module and n.module.startswith("chiron_mcp."):
                out.add(n.module.split(".")[1])
        elif isinstance(n, ast.Import):
            out |= {a.name.split(".")[1] for a in n.names if a.name.startswith("chiron_mcp.")}
    return {m for m in out if m in SRC}


def reached_from(start: str) -> set[str]:
    seen, todo = set(), [start]
    while todo:
        m = todo.pop()
        if m not in seen:
            seen.add(m)
            todo += sorted(imports(m))
    return seen


# ---- this test's list: every tool, and what it can do ------------------------------------
READ = {
    "chiron_datasets", "chiron_find_concepts", "chiron_describe_concept", "chiron_concept_values",
    "chiron_edit_cohort", "chiron_query", "chiron_event_rule_options", "chiron_count_cohort",
    "chiron_run_table", "chiron_export_table", "chiron_crosstab", "chiron_breakdown",
    "chiron_saved_reports", "chiron_run_saved_report", "chiron_column_options", "chiron_results",
    "chiron_validate_dictionary", "chiron_schema_diagram", "chiron_etl_history", "chiron_explain_access",
}
# what each can change, at the most; the function its writing is in
CHANGE = {
    "chiron_update_report": ("saves a report for the asker, or changes one the asker made", "chiron_update_report"),
    "chiron_delete_report": ("under Ask only puts a Delete button under the answer (the person presses it); "
                             "elsewhere deletes a report the asker made", "delete_report"),
    "chiron_update_results": ("changes the asker's own Results tab (Chiron keeps the earlier steps for undo)",
                              "chiron_update_results"),
    "chiron_open_in_ui": ("makes a report for the asker, or loads a query into the asker's own workspace", "open_in_ui"),
}
RUN = {"chiron_run_code"}      # the code tool: Python or R in the locked box (tests/code_tool.py)
ASK_SHORT_CHANGES = {"chiron_update_report", "chiron_delete_report", "chiron_update_results"}
ASK_FULL_CHANGES = ASK_SHORT_CHANGES | {"chiron_open_in_ui"}

MODEL_WRITE = re.compile(r"\.save\(|\.delete\(|objects\.create\(|bulk_create\(|bulk_update\(|update_or_create\("
                         r"|get_or_create\(|\)\.update\(|\.set_password\("
                         r"|\b(groups|permissions|user_permissions|shared_with|datasets|members)\.(add|remove|clear|set)\(")
SQL_WRITE = re.compile(r"\b(INSERT\s+INTO\s|UPDATE\s+\S+\s+SET\s|DELETE\s+FROM\s|DROP\s+(TABLE|INDEX|VIEW|SCHEMA|DATABASE)\s"
                       r"|ALTER\s+(TABLE|ROLE|SYSTEM|DATABASE)\s|TRUNCATE\s+(TABLE\s+)?[\w\"]+\s*(;|$|,|CASCADE)"
                       r"|CREATE\s+(TABLE|INDEX|TEMP|TEMPORARY|VIEW|EXTENSION|SCHEMA|ROLE|FUNCTION)\s"
                       r"|COPY\s+\S+\s+(FROM|TO)\s+(STDIN|STDOUT|PROGRAM|')|GRANT\s+\w+\s+ON\s|REVOKE\s+\w+\s+ON\s)", re.I)
FILE_WRITE = re.compile(r"write_text\(|write_bytes\(|open\([^)]*,\s*['\"][wax]b?\+?['\"]|os\.fdopen\(|os\.remove\(|os\.unlink\("
                        r"|\.unlink\(|shutil\.|os\.rename\(|os\.replace\(|\.rmdir\(")
# where the tools' code keeps files of Ask's own (never Chiron's data, never another person's chat):
# a code run's files (and, beside each table among them, the copy a download is given), the
# sign-in key of the HTTP endpoint, the lists and figures kept to answer faster, a group of
# patients named for a follow-up, the runner's socket, and the empty file code runs lock so
# that they build their tables one at a time
OWN_FILES = {("coderun", "_keep"), ("coderun", "_building"), ("cells", "keep_marked"), ("oauth", "_key"), ("oauth", "_state_dir"),
             ("query", "_groups"), ("query", "units_by_name"), ("query", "_save_group"), ("query", "_statistics"),
             ("query", "_computing"), ("runner", "serve")}
WAYS_OUT = re.compile(r"\bsubprocess\b|os\.system\(|os\.popen\(|\bPopen\(|urllib\.request|urlopen\(|http\.client"
                      r"|\bimport requests\b|\brequests\.(get|post|put|delete|request|Session)\(|\bsmtplib\b|\bftplib\b"
                      r"|\bhttpx\b|\baiohttp\b|\bparamiko\b|\btelnetlib\b|socket\.create_connection\(")
# where chats are shared, removed and kept, who may see what is changed, and what is recorded
NOT_FOR_TOOLS = {"webapp", "groups", "usage", "library", "trace", "header_login", "calllog"}


def registered() -> set[str]:
    return {n.name for n in TREE["server"].body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and any(isinstance(d, ast.Call) and getattr(d.func, "attr", "") == "tool" for d in n.decorator_list)}


def part_tools() -> None:
    print("# [tools] what the model can be handed")
    have = registered()
    known = READ | set(CHANGE) | RUN
    check("[tools] every tool there is, is on this test's list (a new one has to be looked at first)",
          have <= known and len(have) >= 20, sorted(have - known))
    check("[tools] and the list names no tool that is not there", known <= have, sorted(known - have))

    os.environ.setdefault("CHIRON_MCP_STATE_DIR", tempfile.mkdtemp(prefix="planted-text-"))
    os.environ.setdefault("CHIRON_MCP_CALL_LOG", "0")
    os.environ.setdefault("CHIRON_MCP_USERNAME", "planted-text-tester")
    from chiron_mcp import webapp as W

    short, full = set(W.TOOLS_SHORT), set(W.TOOLS_FULL)
    check("[tools] every tool Ask hands over exists", short | full <= have, sorted((short | full) - have))
    check("[tools] the usual list has three tools that change something: the Results tab, save a report, delete a report",
          short & (set(CHANGE) | RUN) == ASK_SHORT_CHANGES, sorted(short & (set(CHANGE) | RUN)))
    check("[tools] the long list has those and one more (open in Chiron)",
          full & (set(CHANGE) | RUN) == ASK_FULL_CHANGES, sorted(full & (set(CHANGE) | RUN)))
    extra = {level: set(W._tools_for(level)) for level in (None, "agg", "limited", "deid", "phi", "anything")}
    check("[tools] what an access level adds to the list only reads",
          all(v <= READ for v in extra.values()), {k: sorted(v) for k, v in extra.items() if v})
    ask = functions("webapp")["_ask_stream"]
    at = [m.start() for m in re.finditer(r'"chiron_run_code"', ask)]
    gate = ask.rfind("if (coderun.enabled()", 0, at[0]) if at else -1
    check("[tools] the code tool is handed over in one place, only where the operator switched it on",
          len(at) == 1 and 0 <= gate and at[0] - gate < 600 and "chiron_run_code" not in (short | full), (len(at), gate))
    cfg = Path(os.environ["CHIRON_MCP_STATE_DIR"]) / "mcp.json"
    cfg.write_text("{}")
    check("[tools] every tool that changes something is one Ask hands over only when the person's own message asked",
          set(CHANGE) == set(W.CHANGE_TOOLS) and not (RUN & set(W.CHANGE_TOOLS)), sorted(set(CHANGE) ^ set(W.CHANGE_TOOLS)))
    reading = [t for t in W.TOOLS if t not in CHANGE]
    check("[tools] for a message that asks for no change, the list is the reading tools and nothing else",
          W.tools_for_changes(W.TOOLS, set()) == reading and set(reading) <= READ
          and W.tools_for_changes(W.TOOLS_FULL, set()) == [t for t in W.TOOLS_FULL if t not in CHANGE], W.tools_for_changes(W.TOOLS, set()))
    cmd = W._claude_command("claude", "Question: x", ["--session-id", "s"], cfg, None)
    allowed = cmd[cmd.index("--allowed-tools") + 1].split(",")
    check("[tools] the model program is started with exactly the reading tools unless told otherwise, and none of its own tools",
          sorted(allowed) == sorted(f"mcp__chiron__{t}" for t in reading) and cmd[cmd.index("--tools") + 1] == ""
          and "--strict-mcp-config" in cmd, allowed[:3])
    cmd = W._claude_command("claude", "Question: x", ["--session-id", "s"], cfg, None, tools=[])
    check("[tools] an empty list never turns into every tool",
          sorted(cmd[cmd.index("--allowed-tools") + 1].split(",")) == sorted(f"mcp__chiron__{t}" for t in reading))
    # (which words ask for which change, and that each tool refuses without them: tests/change_gate.py)
    for name, (what, _) in sorted(CHANGE.items()):
        print(f"NOTE  [tools] {name}: {what}")


def part_change() -> None:
    print("\n# [change] the tools that change something")
    reach = reached_from("server")
    writes = sorted({(m, owner(m, i)) for m in reach for i, text in code_lines(m) if MODEL_WRITE.search(text)})
    expected = sorted(("server", fn) for _, fn in CHANGE.values())
    check("[change] in all the code a tool can reach, Chiron is written to in four functions and no other",
          writes == expected, [w for w in writes if w not in expected] or writes)
    sql = sorted({(m, n.lineno) for m in reach for n in ast.walk(TREE[m])
                  if isinstance(n, ast.Constant) and isinstance(n.value, str) and SQL_WRITE.search(n.value)})
    check("[change] and no SQL in that code changes anything (it only reads)", not sql, sql[:5])

    server = functions("server")
    for tool, (_, fn) in sorted(CHANGE.items()):
        body = server[fn]
        switch = body.find("if not CONFIG.allow_save")
        first = MODEL_WRITE.search(body)
        check(f"[change] {tool}: refused unless the operator switched saving on, before anything is written",
              0 <= switch < (first.start() if first else -1) and "raise AccessError" in body[switch:switch + 200], (switch, first and first.start()))
        if fn != tool:
            check(f"[change] {tool}: does its writing only through {fn}", f"{fn}(" in server[tool] and not MODEL_WRITE.search(server[tool]))
    own = server["_own_report"]
    check("[change] a report is changed or deleted only by the person who made it",
          "creator_id != cu.pk" in own and "raise AccessError" in own[own.index("creator_id != cu.pk"):]
          and "get_viewable_reports().filter(pk=report_id)" in own, "")
    # every way to a report that is already there goes through the owner check
    fetch = r"Report\.objects\.(?:get|filter)\(|get_viewable_reports\(\)"
    body = server["chiron_update_report"]
    first = MODEL_WRITE.search(body).start()
    got = [m.start() for m in re.finditer(r"_own_report\(", body)]
    check("[change] chiron_update_report: a report that is there is only ever fetched through that check, before the write",
          got and min(got) < first and not re.findall(fetch, body), (got[:2], re.findall(fetch, body)))
    check("[change] chiron_delete_report: the same, in the tool, in what a button's press runs, and in the check they share",
          "_own_report(ident, report_id)" in server["_deletable"]
          and not any(re.findall(fetch, server[fn]) for fn in ("chiron_delete_report", "delete_report", "_deletable"))
          and "_deletable(" in server["chiron_delete_report"] and "_deletable(" in server["delete_report"], "")
    able, body = server["_deletable"], server["delete_report"]
    named = able.find("(confirm_name or \"\").strip() != (oReport.name or \"\").strip()")
    check("[change] deleting needs the report's exact name, checked before it is deleted",
          0 <= named and "raise AccessError" in able[named:named + 160] and "_own_report(ident, report_id)" in able[:named]
          and 0 <= body.find("_deletable(") < body.index("oReport.delete()"), named)
    tool = server["chiron_delete_report"]
    check("[change] the delete tool itself deletes nothing under Ask: it hands back what a button would delete",
          "oReport.delete()" not in tool and "if under_ask():" in tool and '"needs_click": True' in tool
          and tool.index("if under_ask():") < tool.index("return delete_report("), "")
    for tool, fn in (("chiron_update_results", "chiron_update_results"), ("chiron_open_in_ui", "open_in_ui")):
        body = server[fn]
        first = MODEL_WRITE.search(body).start()
        who = [body.find(k) for k in ("identity.resolve(", "identity.require_workspace(", "identity.checked_chironuser(")]
        check(f"[change] {tool}: writes as the asker, in the asker's own workspace (who they are is settled first)",
              all(0 <= k < first for k in who), who)
    files = sorted({(m, owner(m, i)) for m in reach for i, text in code_lines(m) if FILE_WRITE.search(text)})
    check("[change] files are written only where Ask keeps its own (libraries, run files, things kept to answer faster)",
          set(files) <= OWN_FILES, [f for f in files if f not in OWN_FILES])


def part_reach() -> None:
    print("\n# [reach] what no tool can do")
    reach = reached_from("server")
    check("[reach] the code where chats are shared, removed and kept, and access is changed, is out of a tool's reach",
          not (reach & NOT_FOR_TOOLS) and len(reach) >= 8, sorted(reach & NOT_FOR_TOOLS))
    check("[reach] those parts are still there under these names (or this check means nothing)",
          NOT_FOR_TOOLS <= set(SRC), sorted(NOT_FOR_TOOLS - set(SRC)))
    # A tool that fails leaves one line in the server's log. The part that writes it is all a
    # tool reaches of what is recorded, so it must be able to do nothing else: no part of Ask
    # brought in, nothing written to a file, one print, and no words of the error in the line.
    f = TREE.get("faults")
    brought = sorted({a.name for n in ast.walk(f) if isinstance(n, ast.Import) for a in n.names}
                     | {n.module or "." for n in ast.walk(f) if isinstance(n, ast.ImportFrom)}) if f else ["missing"]
    prints = [n for n in ast.walk(f) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "print"] if f else []
    calls = sorted({getattr(n.func, "attr", getattr(n.func, "id", "?")) for n in ast.walk(f) if isinstance(n, ast.Call)}) if f else []
    words = [n.lineno for n in ast.walk(f) if isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("str", "repr", "format")
             and any(isinstance(a, ast.Name) and a.id == "exc" for a in n.args)] if f else []
    words += [n.lineno for n in ast.walk(f) if isinstance(n, ast.FormattedValue) and isinstance(n.value, ast.Name) and n.value.id == "exc"] if f else []
    words += [n.lineno for n in ast.walk(f) if isinstance(n, ast.Attribute) and n.attr == "args" and getattr(n.value, "id", "") == "exc"] if f else []
    check("[reach] a tool that fails can leave one line in the server's log and nothing else: the part that writes it brings in "
          "no part of Ask, writes no file, prints once, and never reads the error's own words",
          "faults" in reach and brought == ["__future__", "datetime", "os", "re", "sys"] and len(prints) == 1 and not words
          and not any(FILE_WRITE.search(t) or WAYS_OUT.search(t) for _i, t in code_lines("faults"))
          and set(calls) <= {"compile", "sub", "str", "getattr", "basename", "now", "strftime", "type", "print", "_plain"},
          {"reached": "faults" in reach, "brings in": brought, "prints": len(prints), "reads the error's words at": words, "calls": calls})
    out = sorted({(m, owner(m, i)) for m in reach - {"runner"} for i, text in code_lines(m) if WAYS_OUT.search(text)})
    check("[reach] no tool starts a program or opens a connection to another machine", not out, out[:6])
    socks = sorted({(m, text.strip()[:70]) for m in reach for i, text in code_lines(m) if "socket.socket(" in text})
    check("[reach] the one socket is the code runner's, a file on this machine (never a network address)",
          socks and all(m in ("coderun", "runner") and "socket.AF_UNIX" in text for m, text in socks), socks)
    used = {n.attr for n in ast.walk(TREE["coderun"])
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "runner"}
    # (the reading is room_mb, which also reads the container's own limit; free_mb in versions before it)
    check("[reach] the code tool takes two things from the runner, its address and its reading of the memory that is free "
          "(it never starts a box itself)", used in ({"default_socket", "room_mb"}, {"default_socket", "free_mb"}), sorted(used))
    readers = [name for name in ("room_mb", "free_mb", "container_left_mb") if name in functions("runner")]
    free = "\n".join(functions("runner")[name] for name in readers)
    check("[reach] that reading only reads: files of the machine's own (its memory, and this container's own limit where the "
          "version reads it), nothing written, no program started",
          "/proc/meminfo" in free and ("room_mb" not in readers or ("/sys/fs/cgroup" in free and "free_mb(), container_left_mb()" in free))
          and (used - {"default_socket"}) <= set(readers)
          and not FILE_WRITE.search(free) and not WAYS_OUT.search(free) and "socket" not in free, (readers, free[:160]))
    asked = [n for n in ast.walk(TREE["server"]) if isinstance(n, ast.Call)
             and getattr(n.func, "attr", getattr(n.func, "id", "")) in ("eval", "exec", "compile", "__import__")]
    check("[reach] no tool turns text into code on the Ask server", not asked, [n.lineno for n in asked])


whole(part_tools, "tools")
whole(part_change, "change")
whole(part_reach, "reach")
print()
print("ALL PASS" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
