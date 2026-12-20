"""The answer trace (chiron_mcp/trace.py) records runs faithfully and its checks fire.

Offline: feeds synthetic Claude Code stream-json events, so it needs no Chiron, no
database and no model.

    .venv/bin/python tests/ask_trace.py

Exit code 0 means every check held.
"""

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("CHIRON_MCP_USERNAME", "tester")
os.environ.setdefault("CHIRON_MCP_USAGE_DB", "off")  # synthetic answers stay out of the real ledger

from chiron_mcp import trace as T  # noqa: E402
from chiron_mcp import webapp  # noqa: E402

fails: list[str] = []


def check(label: str, cond: bool, detail: str = "") -> None:
    print(f"{'PASS' if cond else 'FAIL'}  {label}  {str(detail)[:140]}")
    if not cond:
        fails.append(label)


DS = "demo-ds"
COND = f"{DS}__condition__description"


def assistant(mid, *blocks):
    return {"type": "assistant", "message": {"id": mid, "content": list(blocks),
                                            "usage": {"input_tokens": 5, "cache_read_input_tokens": 100}}}


def tool_use(tid, name, args):
    return {"type": "tool_use", "id": tid, "name": f"mcp__chiron__chiron_{name}", "input": args}


def result(tid, data, is_error=False):
    return {"type": "user", "message": {"content": [{
        "type": "tool_result", "tool_use_id": tid, "is_error": is_error,
        "content": [{"type": "text", "text": json.dumps(data)}]}]}}


def cset(cats, rule=None):
    e = {"entry_type": "criteria_set", "entry_id": "E1", "collection_id": "condition",
         "list": [{"entry_id": "F1", "concept_id": COND, "categories": cats, "exclude_selected": False}]}
    if rule:
        e["subcol_count_restriction"] = rule
    return [e]


def run(tr, events):
    for ev in events:
        tr.feed(ev)
        tr.raw(json.dumps(ev))


def main() -> int:
    built = cset(["Asthma"])
    by_hand = cset(["Asthma", "ASTHMA"], rule={"type": "at_least", "value": 2})
    answer = ("**845** patients have asthma or so (about 12.5%).\n\n"
              "```chart\n{\"type\":\"bar\",\"data\":[{\"x\":\"Asthma\",\"y\":845}]}\n```\n\n"
              "Contact ops@example.org, see /Users/someone/secret.txt")
    tr = T.Trace(question="How many patients have asthma but not COPD?", dataset=DS, user="alice",
                 thread="thread-1", followup=False, redact=webapp._redact)
    tr.launched(["/opt/bin/claude", "-p", "--system-prompt", "SP", "--mcp-config", "/tmp/x.json", "--", "Q"],
                "Question: How many patients have asthma?", "SP", False)
    run(tr, [
        {"type": "system", "subtype": "init", "model": "test-model", "claude_code_version": "9.9",
         "cwd": "/Users/operator/.cache", "tools": ["mcp__chiron__chiron_count_cohort"],
         "mcp_servers": [{"name": "chiron", "status": "connected"}]},
        {"type": "system", "subtype": "status", "status": "requesting"},
        assistant("m1", {"type": "thinking", "thinking": "Look up asthma values first."},
                  tool_use("t1", "concept_values", {"dataset_id": DS, "concept_id": COND})),
        result("t1", {"concept_id": COND, "values": [
            {"category": "Asthma", "count": 800, "uniquePatientCount": 800},
            {"category": "asthma", "count": 41, "uniquePatientCount": 41},
            {"category": "Asthm", "count": 4, "uniquePatientCount": 4}]}),
        {"type": "system", "subtype": "status", "status": "requesting"},
        assistant("m2", tool_use("t2", "edit_cohort", {
            "dataset_id": DS, "cohort_def": [], "transformation": {
                "type": "add_entry", "concept_id": COND, "selected_categories": ["Asthma"],
                "exclude_selected": True}})),
        result("t2", {"successful": True, "cohort_def": built, "describe": "Subject has<br>asthma"}),
        {"type": "system", "subtype": "status", "status": "requesting"},
        # Two tools in one message, the first answering before the second is sent.
        assistant("m3", {"type": "text", "text": "Counting now."},
                  tool_use("t3", "count_cohort", {"dataset_id": DS, "cohort_def": built})),
        result("t3", {"dataset_id": DS, "subject_count": 841, "is_whole_dataset": False}),
        assistant("m3", tool_use("t4", "count_cohort", {"dataset_id": "other-ds", "cohort_def": by_hand})),
        result("t4", {"error": "No published concept"}, is_error=False),
        {"type": "system", "subtype": "api_retry", "attempt": 1, "max_retries": 10,
         "retry_delay_ms": 500, "error": "overloaded"},
        {"type": "system", "subtype": "status", "status": "requesting"},
        assistant("m4", {"type": "text", "text": answer}),
        {"type": "result", "subtype": "success", "is_error": False, "result": answer,
         "usage": {"input_tokens": 10, "output_tokens": 50, "cache_read_input_tokens": 900},
         "total_cost_usd": 0.05, "num_turns": 4, "session_id": "s-1", "stop_reason": "end_turn"},
    ])
    tr.post("charts", T.chart_audit(answer))
    tr.post("followups", webapp.followup_audit(answer + '\n```followups\n["What is their average age?"]\n```'))
    tr.post("cohort", {"offered": None, "figure": 845, "verified": 841, "step": "s7"})
    tr.answer(answer)
    tr.finish(0, "")
    snap = tr.snapshot()
    steps = snap["steps"]
    kinds = [s["kind"] for s in steps]
    models = [s for s in steps if s["kind"] == "model"]
    tools = [s for s in steps if s["kind"] == "tool"]

    check("steps are in order: request, startup, model, tool ...", kinds[:4] == ["request", "startup", "model", "tool"], kinds)
    check("every step has ended", all(s["t1"] is not None for s in steps))
    check("one model step per message, even when a tool answers mid-message", len(models) == 4, len(models))
    check("the model's reasoning is kept", models[0]["thinking"] == "Look up asthma values first.")
    check("tool calls are recorded with inputs", [t["short"] for t in tools] == ["concept_values", "edit_cohort", "count_cohort", "count_cohort"])
    check("a count's outcome reads as patients", tools[2]["summary"] == "841 patients", tools[2]["summary"])
    check("a tool's error marks the step", tools[3]["status"] == "error", tools[3]["summary"])
    check("Chiron's description is plain text", tools[1]["describe"] == "Subject has\nasthma", tools[1]["describe"])
    # Step names read as sentences, with a verb for every tool; the page reads traces saved
    # before 2026-11-25 ("Model #1 → looking up values") the same way (OLD_VERBS in index.html).
    check("a model step says what it did", models[0]["label"] == "Model call 1: looks up values", models[0]["label"])
    check("the same tool twice in one step is named once", models[2]["label"] == "Model call 3: counts patients", models[2]["label"])
    check("every tool has a verb", set(T.TOOL_VERBS) == set(T.TOOL_LABELS), set(T.TOOL_VERBS) ^ set(T.TOOL_LABELS))
    import re as _re
    page = (Path(__file__).resolve().parent.parent / "chiron_mcp" / "webui" / "index.html").read_text()
    old_verbs = dict(_re.findall(r"'([a-z -]+)': '([^']+)'", page.split("const OLD_VERBS = {", 1)[1].split("};", 1)[0]))
    check("old traces' step names read like new ones",
          all(old_verbs.get(T.TOOL_LABELS[k].lower()) == T.TOOL_VERBS[k] for k in T.TOOL_LABELS),
          [k for k in T.TOOL_LABELS if old_verbs.get(T.TOOL_LABELS[k].lower()) != T.TOOL_VERBS[k]])
    check("a retry becomes a step", any(s["kind"] == "retry" for s in steps))
    check("stats add up", snap["stats"]["tool_calls"] == 4 and snap["stats"]["model_calls"] == 4, snap["stats"])
    check("a new conversation's cost is all its own", snap["stats"]["cost_usd"] == 0.05)

    titles = " | ".join(c["title"] for c in snap["checks"])
    has = lambda text: any(text in c["title"] for c in snap["checks"])  # noqa: E731
    check("check: hand-written cohort", has("was handed a cohort no Chiron tool produced"), titles)
    check("check: count rule Chiron does not read", has("Count rule 'at_least'"), titles)
    check("check: exclude_selected", has("exclude_selected used"), titles)
    check("check: missed spelling variants", has("Possibly missed spelling variants"), titles)
    check("check: other dataset", has("queried a different dataset"), titles)
    check("check: figure in no tool result", has("appear in no tool result: 845"), titles)
    near = next(f for f in snap["figures"] if f["text"] == "845").get("near") or {}
    check("a missing figure points at Chiron's nearest count", near.get("value") == 841, near)
    # A percentage no tool gave and no two figures beside it make is not "worked out": it is
    # a figure from no tool like any other (figcheck, since 2026-12-20).
    check("check: a percentage from no tool is named with the others",
          any("appear in no tool result" in c["title"] and "12.5%" in c["title"] for c in snap["checks"]), titles)
    check("check: answer leads with another figure than its cohort", has("The answer leads with 845"), titles)
    check("check: chart with a single bar and no title", has("Chart: A chart with a single bar"), titles)
    check("check: hidden follow-up suggestion", has("suggested follow-up not shown"), titles)
    check("check: negation without an exactly-0 rule", has("without something"), titles)
    check("check: API retries", has("Claude's API was busy"), titles)
    check("checks are worst first", [c["level"] for c in snap["checks"]] ==
          sorted((c["level"] for c in snap["checks"]), key=["fail", "warn", "info", "pass"].index))

    text = json.dumps(snap)
    check("no operator email in the trace", "ops@example.org" not in text)
    check("no local paths in the trace", "/Users/" not in text and "/opt/bin" not in text)
    check("the command hides the prompt", snap["command"][:2] == ["claude", "-p"]
          and snap["command"][-2:] == ["--", "<below>"] and "Q" not in snap["command"]
          and "SP" not in snap["command"], snap["command"])
    old = T.Trace(question="q", dataset="d", user="u", thread="t-old", followup=False)
    old.launched(["/opt/bin/claude", "-p", "Q", "--system-prompt", "SP"], "Q", "SP", False)
    check("a prompt straight after -p is hidden too", old.snapshot()["command"] == ["claude", "-p", "<below>", "--system-prompt", "<below>"],
          old.snapshot()["command"])
    live = tr.drain()
    check("drained steps carry no full outputs", all("output" not in s and "output_numbers" not in s for s in live))

    # Storage: per user, per conversation, deleted with it.
    with tempfile.TemporaryDirectory() as root:
        path = tr.save(Path(root))
        check("saved with owner-only permissions", path and oct(path.stat().st_mode)[-3:] == "600")
        check("found by its owner", (T.find(Path(root), tr.id, "alice") or {}).get("id") == tr.id)
        check("hidden from anyone else", T.find(Path(root), tr.id, "mallory") is None)
        check("a malformed id finds nothing", T.find(Path(root), "../../etc/passwd", "alice") is None)
        before = T.prior(Path(root), "thread-1", "alice")
        check("a follow-up sees the earlier answer", len(before) == 1 and before[0]["cohorts"], before)

        follow = T.Trace(question="And how many are women?", dataset=DS, user="alice", thread="thread-1",
                         followup=True, prior=before, redact=webapp._redact)
        run(follow, [
            {"type": "system", "subtype": "init", "model": "test-model", "mcp_servers": [{"name": "chiron", "status": "connected"}]},
            assistant("f1", tool_use("u1", "count_cohort", {"dataset_id": DS, "cohort_def": built})),
            result("u1", {"dataset_id": DS, "subject_count": 432}),
            assistant("f2", {"type": "text", "text": "**432** of the 841 are women."}),
            {"type": "result", "is_error": False, "result": "**432** of the 841 are women.",
             "total_cost_usd": 0.08, "usage": {}},
        ])
        follow.answer("**432** of the 841 are women.")
        follow.finish(0, "")
        fs = follow.snapshot()
        check("a follow-up is numbered", fs["turn"] == 2 and fs["previous"] == ["How many patients have asthma but not COPD?"])
        check("a cohort from an earlier answer is not hand-written",
              not any("no Chiron tool produced" in c["title"] for c in fs["checks"]), [c["title"] for c in fs["checks"]])
        check("a figure from an earlier answer is credited to it",
              any(f["text"] == "841" and f["status"] in ("earlier", "tool") for f in fs["figures"]), fs["figures"])
        check("a follow-up's cost is its own share", abs((fs["stats"]["cost_usd"] or 0) - 0.03) < 1e-9, fs["stats"]["cost_usd"])

        # A follow-up answered by a model on the second model server: Claude Code prices
        # it as if Claude had answered, which means nothing, so the answer has no cost.
        # Its running total is still kept, for the share of the answer after it.
        follow.save(Path(root))
        other = T.Trace(question="And how many are men?", dataset=DS, user="alice", thread="thread-1",
                        followup=True, prior=T.prior(Path(root), "thread-1", "alice"), redact=webapp._redact)
        other.data["server"] = "models.example.org:4000"
        run(other, [
            {"type": "system", "subtype": "init", "model": "their-model", "mcp_servers": [{"name": "chiron", "status": "connected"}]},
            assistant("o1", {"type": "text", "text": "**409** of the 841 are men."}),
            {"type": "result", "is_error": False, "result": "**409** of the 841 are men.",
             "total_cost_usd": 0.15, "usage": {}},
        ])
        other.answer("**409** of the 841 are men.")
        other.finish(0, "")
        os_ = other.snapshot()["stats"]
        check("an answer from the second model server has no cost",
              os_["cost_usd"] is None and os_["cost_usd_cumulative"] is None, str((os_["cost_usd"], os_["cost_usd_cumulative"])))
        check("its running total is still kept", os_["cost_meter"] == 0.15, os_.get("cost_meter"))
        check("the trace says where that model ran",
              "second model server" in T._calls(other)["via"] and "models.example.org" in T._calls(other)["via"],
              T._calls(other)["via"])
        other.save(Path(root))
        back = T.Trace(question="And the rest?", dataset=DS, user="alice", thread="thread-1",
                       followup=True, prior=T.prior(Path(root), "thread-1", "alice"), redact=webapp._redact)
        run(back, [
            {"type": "system", "subtype": "init", "model": "test-model", "mcp_servers": [{"name": "chiron", "status": "connected"}]},
            assistant("b1", {"type": "text", "text": "**0** are neither."}),
            {"type": "result", "is_error": False, "result": "**0** are neither.", "total_cost_usd": 0.16, "usage": {}},
        ])
        back.answer("**0** are neither.")
        back.finish(0, "")
        bs = back.snapshot()["stats"]
        check("the answer after it is charged its own share only, not the other server's",
              abs((bs["cost_usd"] or 0) - 0.01) < 1e-9, bs["cost_usd"])

        T.delete_thread(Path(root), "thread-1")
        check("deleting the conversation deletes its traces", T.find(Path(root), tr.id, "alice") is None)

        # A model reached through ANTHROPIC_BASE_URL (Ollama, or OpenAI and Gemini through
        # LiteLLM): Claude Code still prices it as Claude, so an answer from one that is not
        # Claude has no cost. A Claude model behind such an address (a gateway) keeps it.
        def priced_as(model, base):
            was = os.environ.get("ANTHROPIC_BASE_URL")
            os.environ["ANTHROPIC_BASE_URL"] = base
            try:
                t = T.Trace(question="How many?", dataset=DS, user="alice", thread="thread-x", followup=False)
                run(t, [
                    {"type": "system", "subtype": "init", "model": model, "mcp_servers": [{"name": "chiron", "status": "connected"}]},
                    assistant("x1", {"type": "text", "text": "**841** patients."}),
                    {"type": "result", "is_error": False, "result": "**841** patients.", "total_cost_usd": 0.48, "usage": {}},
                ])
                t.answer("**841** patients.")
                t.finish(0, "")
                return t.snapshot()["stats"]["cost_usd"]
            finally:
                if was is None:
                    os.environ.pop("ANTHROPIC_BASE_URL", None)
                else:
                    os.environ["ANTHROPIC_BASE_URL"] = was
        cost = priced_as("gpt-oss-20b-64k", "http://host.docker.internal:11434")
        check("a model on Ollama, not Claude, has no cost", cost is None, cost)
        cost = priced_as("gpt-6.2-sol", "http://litellm:4000")
        check("OpenAI through LiteLLM has no cost", cost is None, cost)
        cost = priced_as("claude-haiku-5-5", "https://gateway.example.org")
        check("a Claude model behind a gateway keeps its cost", cost == 0.48, cost)

    # Edits whose fields Chiron silently ignores.
    ig = T.Trace(question="Asthma but never COPD?", dataset=DS, user="alice", thread="t2", followup=False)
    run(ig, [
        assistant("g1", tool_use("v1", "edit_cohort", {"dataset_id": DS, "cohort_def": built, "transformation": {
            "type": "add_criteria_set", "collection_id": "condition", "concept_id": COND}})),
        result("v1", {"successful": True, "cohort_def": built}),
        assistant("g2", tool_use("v2", "edit_cohort", {"dataset_id": DS, "cohort_def": built, "transformation": {
            "type": "add_entry", "concept_id": COND, "selected_categories": ["COPD"], "parent_id": "E1"}})),
        result("v2", {"successful": True, "cohort_def": built}),
        assistant("g3", tool_use("v3", "edit_cohort", {"dataset_id": DS, "cohort_def": built, "transformation": {
            "type": "add_entry", "concept_id": COND, "selected_categories": ["COPD"], "entry_id": "E1"}})),
        result("v3", {"successful": True, "cohort_def": built}),
    ])
    ig.finish()
    titles = [c["title"] for c in ig.snapshot()["checks"]]
    check("check: fields add_criteria_set ignores", "Chiron ignored fields the model sent to add_criteria_set" in titles, titles)
    check("check: add_entry cannot pick a criteria set", "Chiron ignored fields the model sent to add_entry" in titles, titles)
    check("check: add_entry given a criteria set's id", "add_entry was given a criteria set's entry_id" in titles, titles)

    # Tracing must never break an answer.
    bad = T.Trace(question="q", dataset=DS, user="alice", thread="t", followup=False)
    bad.feed({"type": "assistant", "message": {"content": [{"type": "tool_use", "input": None, "name": 5}]}})
    bad.feed("not an event")
    bad.finish()
    check("bad events are recorded, not raised", bool(bad.snapshot()["trace_errors"]))
    check("tracing switched off does nothing", T.OFF.drain() == [] and T.OFF.feed({}) is None)

    # The follow-up audit agrees with what the page shows.
    text = 'Answer\n```followups\n["How many are women?", "Average age?", "how many are women?", "a", "b", "c"]\n```'
    _, shown = webapp.split_followups(text)
    audit = webapp.followup_audit(text)
    check("split_followups shows the audit's kept suggestions", shown == [a["q"] for a in audit if a["shown"]], shown)
    check("the audit says why one was dropped",
          {a["q"]: a["why"] for a in audit}["Average age?"] == "asks for something the tools cannot do")

    said_it_could_not()

    print(f"\n{len(fails)} failed" if fails else "\nall passed")
    return 1 if fails else 0


def said_it_could_not() -> None:
    """The sentences in which an answer says it could not do something (counted on the usage
    page, listed in the trace's checks). The rule is the one pattern written out below; the
    code finds the same sentences in two passes, because that pattern is slow on a long
    answer made of its own first words."""
    import random
    import re
    import time

    rule = re.compile(
        rf"\b{T._LIMIT_SUBJECT}\b[^.\n]{{0,80}}?\b{T._LIMIT_VERB}\b"
        rf"|\b(?:I|it|this|that)\s+(?:can(?:'|\u2019)?t|cannot|couldn(?:'|\u2019)?t|could not|am unable to|was unable to)"
        r"\s+(?:graph|chart|plot|show|list|pair|tell|give|get|find|compute|calculate|match|relate|work out|determine)\b", re.I)
    yes = ["Chiron cannot pair a medication with the visit it was given at.", "Ask only gives the counts, not the rows.",
           "The tools can\u2019t compute a rolling average.", "I couldn't find a way to relate the two tables.",
           "The server does not keep the order of visits, so this is not available.", "This tool, as far as I can see, is unable to do that"]
    no = ["Chiron has 841 patients with asthma.", "Ask me anything about the cohort.", "The count cannot be right.",
          "Chiron holds the data. Nothing more was needed, and I can\u2019t complain.", "I can show the rest on request.",
          "Chiron" + " x" * 41 + " cannot do that"]
    check("a sentence that says Chiron, Ask or the model could not do something is found",
          all(T.says_limit(x) for x in yes), [x for x in yes if not T.says_limit(x)])
    check("and a sentence that says no such thing is not (another subject, a full stop between, more than 80 characters between)",
          not any(T.says_limit(x) for x in no), [x for x in no if T.says_limit(x)])
    subjects = ["Chiron", "Ask", "the tool", "the tools", "the query tool", "this tool", "the server", "ASK", "Asks", "the toolbox", "xAsk", "Chiron's"]
    verbs = ["can't", "can\u2019t", "cannot", "can not", "couldn't", "does not", "didn't", "won't", "isn't able", "not able", "unable", "no way",
             "not possible", "not available", "only gives", "only returned", "only as", "only summar", "separate lists", "not paired", "aren't paired",
             "cant", "unablex", "notable", "can", "not"]
    own = ["I can't show", "it cannot list", "this couldn't pair", "that could not tell", "I am unable to find", "it was unable to work out", "I can't", "it  can't  chart"]
    between = ["", " ", ", ", " and ", ".", ". ", "\n", " 3.5 ", "x" * 70, " " + "y" * 77 + " ", " " + "y" * 78 + " ", " " + "y" * 79 + " ", " " + "y" * 80 + " ",
               "x" * 81, " a.b ", "!", "? ", "\r", "\t"]
    made = [pre + a + gap + b + post for a in subjects for gap in between for b in verbs for pre in ("", "So ", "x") for post in ("", " that", "x")]
    made += [pre + x + post for x in own for pre in ("", "And ", "x") for post in ("", " it", "ing", ".")]
    rng = random.Random(7)
    pieces = subjects + verbs + own + between + ["word", "the", "I", "it", "this", "that", "able", "paired", "lists"]
    made += ["".join(rng.choice(pieces) + rng.choice(["", " ", " ", "  "]) for _ in range(rng.randint(1, 9))) for _ in range(40_000)]
    differ = [x for x in made if bool(rule.search(x)) != T.says_limit(x)]
    check(f"the two passes find exactly the sentences the one pattern finds ({len(made):,} made sentences, each subject, verb and gap around the 80 mark)",
          not differ, [x[:120] for x in differ[:3]])
    slowest = (0.0, "")
    for unit in ("Ask ", "Chiron ", "the tool ", "Ask\n", "Ask. ", "I ", "it  ", "can't ", "Ask can ", "Ask " * 30 + "can't ", "unable Ask ", "Ask.can't ",
                 "Ask" + " " * 79 + "x "):
        text = unit * (200_000 // len(unit))
        t0 = time.perf_counter()
        T.limitation_phrases(text)
        T.says_limit(text)
        took = time.perf_counter() - t0
        if took > slowest[0]:
            slowest = (took, unit[:20])
    check("the longest answer Ask keeps (200,000 characters), made of the words it looks for, is read in a fraction of a second",
          slowest[0] < 0.5, f"slowest: {slowest[0]:.3f} s for runs of {slowest[1]!r}")


if __name__ == "__main__":
    raise SystemExit(main())
