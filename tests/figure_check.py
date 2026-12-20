"""Every figure in an answer is checked against what its tools returned (chiron_mcp/figcheck.py).

Two parts, both offline:

  1. figcheck on its own: which figures it takes and why, which it names, and the cases real
     answers got wrong (each from a saved answer of Ask's on this project's test datasets).
  2. The real ask_stream with a fake `claude` on PATH, which prints a canned stream-json:
     an answer with a figure no tool gave is held back and asked for once more; the answer to
     that is shown, with a line naming any figure it still could not check; the trace keeps
     the check, and a follow-up may give an earlier answer's figures again.

    .venv/bin/python tests/figure_check.py

Exit code 0 means every check held.
"""

import json
import os
import stat
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
tmp = tempfile.mkdtemp()
os.environ.update(CHIRON_MCP_USERNAME="tester", CHIRON_MCP_STATE_DIR=os.path.join(tmp, "state"),
                  CHIRON_MCP_TRACE="1",
                  CHIRON_MCP_USAGE_DB="off",
                  PATH=os.path.join(tmp, "bin") + os.pathsep + os.environ.get("PATH", ""))

from chiron_mcp import figcheck as F  # noqa: E402

fails: list[str] = []


def check(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}"[:220])
    if not ok:
        fails.append(name)


def backing(*outputs, question=""):
    b = F.Backing()
    for i, out in enumerate(outputs):
        b.add(out if isinstance(out, str) else json.dumps(out), f"t{i + 1}")
    if question:
        b.add_text(question, "question")
    return b


def statuses(answer, b):
    return {f["text"]: (f["status"], f.get("skip")) for f in F.figures(answer, b)}


def status(answer, b, text):
    return statuses(answer, b).get(text, ("absent", None))


# -- 1. figcheck ---------------------------------------------------------------------------------

code = {"printed": "women: 445 of 5007 (0.08888)\nmen: 395 of 4988 (0.07919)\nchi2=2.921, dof=1, p=0.0875"}
b = backing(code)
check("a figure as a tool printed it is taken", status("p = 0.0875", b, "0.0875")[0] == "tool")
check("a figure rounded from one with more digits is taken", status("chi-square 2.92", b, "2.92")[0] == "tool")
check("a figure rounded wrong is named", status("chi-square 2.93", b, "2.93")[0] == "missing")
check("0.088 from a printed 0.0875 is named: the digit that decides it is gone",
      status("p = 0.088", b, "0.088")[0] == "twice")
check("and so is 0.087 from the same 0.0875", status("p = 0.087", b, "0.087")[0] == "twice")
check("0.087 from a printed 0.08746 is taken", status("p = 0.087", backing({"p": 0.08746}), "0.087")[0] == "tool")
check("0.09 from a printed 0.0875 is taken (no tie at two digits)", status("p = 0.09", b, "0.09")[0] == "tool")
check("a tie printed with more digits after it is exact, either way",
      status("68,166 and 68,165", backing({"printed": "q1 68165.50000"}), "68,166")[0] == "tool"
      and status("68,166 and 68,165", backing({"printed": "q1 68165.50000"}), "68,165")[0] == "tool")
check("a percentage of a tool's proportion is taken", status("8.89% of women", b, "8.89%")[0] == "tool")
check("a percentage of two figures beside it is worked out again",
      status("Women 8.89% (445 of 5,007)", backing({"printed": "445 5007"}), "8.89%")[0] == "worked")
check("a wrong one is named", status("Women 8.98% (445 of 5,007)", backing({"printed": "445 5007"}), "8.98%")[0]
      == "missing")
check("a percentage two lines from its figures is named",
      status("Of 5,007 women, 445 have asthma.\n\nThat is 8.89%.", backing({"printed": "445 5007"}), "8.89%")[0]
      == "missing")
check("a sum of two figures beside it is worked out again",
      status("9,995 of the 10,000 have a gender, and 5 do not", backing({"total": 10000, "none": 5}), "9,995")[0]
      == "worked")
check("a difference of two percentages beside it is worked out again",
      status("8.89% against 7.92%, a gap of 0.97 percentage points", backing({"a": 0.08888, "b": 0.07919}),
             "0.97 percentage points")[0] == "worked")

# Cases real answers got wrong
r = backing({"printed": "OR=1.389, 95% CI 1.172162 to 1.648"})
check("a confidence limit copied wrong (1.16 for 1.172) is named",
      status("odds ratio of 1.39 (95% CI 1.16 to 1.65)", r, "1.16")[0] == "missing"
      and status("odds ratio of 1.39 (95% CI 1.16 to 1.65)", r, "1.39")[0] == "tool"
      and status("odds ratio of 1.39 (95% CI 1.16 to 1.65)", r, "1.65")[0] == "tool")
check("a standard deviation rounded down (62 for 62.57) is named",
      status("SD 62", backing({"printed": "sd 62.57084"}), "62")[0] == "missing")
check("0.053 from a printed 0.0525 is named", status("| Age | 1.03 | 0.053 |", backing({"printed": "1.031 0.0525"}),
                                                     "0.053")[0] == "twice")
check("numbers printed with an exponent are read (5.421590e-01, -1.04e+04)",
      status("coefficient 0.54, change -10,400", backing({"printed": "5.421590e-01 -1.04e+04"}), "0.54")[0] == "tool"
      and status("coefficient 0.54, change -10,400", backing({"printed": "5.421590e-01 -1.04e+04"}), "10,400")[0]
      == "tool")
check("an answer's 1.2 × 10⁻⁵ is read", status("p = 1.2 × 10⁻⁵", backing({"p": 1.2e-05}), "1.2 × 10⁻⁵")[0] == "tool")
check("a confidence interval written without % beside a percentage is read as one",
      status("8.6% (7.5 to 9.7)", backing({"printed": "0.0862 0.0751 0.0974"}), "9.7")[0] == "tool")
check("a figure in a tool's input is taken (the 10 of a per-10-years code)",
      status("odds per 10 years", backing({"code": "df.age / 10"}), "10")[0] == "tool")
check("a figure from the question is taken", status("over 65", backing(question="patients over 65"), "65")[0]
      == "question")

# What is not checked
check("small whole numbers are not checked", status("Type 2 diabetes, top 5", b, "2")[1] == "small")
check("a bound is not checked", status("p < 0.001", b, "0.001")[1] == "bound")
check("a confidence level is not checked", status("95% CI 1.1 to 1.2", b, "95%")[1] == "confidence level")
check("a significance level is not checked",
      status("significant at the 0.05 level", b, "0.05")[1] == "significance level"
      and status("not below 0.05", b, "0.05")[1] == "significance level"
      and status("significant at the 5% level", b, "5%")[1] == "significance level"
      and status("a 5% significance level", b, "5%")[1] == "significance level")
check("but a percentage of patients is checked", status("5% of patients", b, "5%")[0] == "missing")
check("an example question in quotes is not checked",
      status('Try "how many patients over 60 had a visit within 90 days"', b, "60")[1] == "quoted")
check("a date or a time is not checked", "2026" not in statuses("Run on 20 December 2026 at 7:58 AM", b))
check("an identifier is not checked", not statuses("patient 079305db-b81c-4335 and COVID-19", b))
check("a list's numbering is not checked", status("10. Asthma", b, "10")[1] == "list number")
check("how many a list shows is not checked", status("the top 15 conditions", b, "15")[1] == "list size")
check("code is not checked", not statuses("```python\nx = 12345\n```", b))
check("p = .043 is read", status("p = .043", backing({"p": 0.043}), ".043")[0] == "tool")

# Charts and reports
chart = '```chart\n{"type":"bar","title":"Asthma by gender","data":[{"x":"Women","y":445},{"x":"Men","y":398}]}\n```'
st = statuses(chart, backing({"counts": [445, 395]}))
check("a chart's values are checked", st.get("445", ("",))[0] == "tool" and st.get("398", ("",))[0] == "missing", st)
series = '```chart\n{"type":"line","x":[2000,2001],"series":[{"label":"New","y":[9,23]}]}\n```'
check("a series chart's values are checked", status(series, backing({"rows": [[2000, 9], [2001, 22]]}), "23")[0]
      == "missing")
pct_chart = ('Of 841, 445 are women (52.9%).\n\n```chart\n{"type":"bar","data":[{"x":"Women","y":52.9},'
             '{"x":"Men","y":47.1}]}\n```')
st = statuses(pct_chart, backing({"count": 841, "women": 445, "men": 395}))
check("a chart may show a percentage the text worked out", st.get("52.9", ("",))[0] == "worked", st)
check("but not one the text did not", st.get("47.1", ("",))[0] == "missing", st)
report = '```report\n' + json.dumps({"title": "Asthma", "numbers": [{"value": "841", "label": "patients"}],
                                      "sections": [{"callout": {"value": "52%", "text": "are women"}},
                                                   {"table": {"columns": ["Group", "Count"],
                                                              "rows": [["Women", "445"], ["Men", "396"]]}}]}) + '\n```'
st = statuses(report, backing({"count": 841, "women": 445, "men": 395}))
check("a report's figures are checked", st.get("841", ("",))[0] == "tool" and st.get("396", ("",))[0] == "missing"
      and st.get("52%", ("",))[0] == "missing", st)

# The words for the model, and what is kept for a follow-up
figs = F.figures("Women 8.89% (445 of 5,007), p = 0.088, and 1,234 more.", b)
said = F.describe(F.unbacked(figs))
check("the model is told which figures, and why a rounding is not taken",
      said.startswith("0.088 (rounded from 0.0875") and "1,234" in said, said)
kept = F.carried(b, figs)
check("a follow-up may give again what this answer's tools printed and the figures it worked out",
      {"0.0875", "445", "5007", "8.89"} <= set(kept), kept)
check("but not a figure no tool gave", "1234" not in kept and "0.088" not in kept, kept)


# -- 2. the real ask_stream, with a fake model ---------------------------------------------------

FAKE = r'''#!/usr/bin/env python3
import json, os, sys
log = os.environ["FAKE_LOG"]
first = "--resume" not in sys.argv
with open(log, "a") as fh:
    fh.write(("first" if first else "resume") + "\n")
mode = os.environ["FAKE_MODE"]
def out(ev): print(json.dumps(ev), flush=True)
out({"type": "system", "subtype": "init", "model": "fake", "claude_code_version": "0"})
GOOD = "Women 8.89% (445 of 5,007), men 7.92% (395 of 4,988). Chi-square 2.92, p = 0.0875."
if mode == "followup":
    text = "As before, 445 of the 5,007 women have asthma (8.89%), and p = 0.0875."
elif first:
    printed = "women: 445 of 5007 (0.08888)\nmen: 395 of 4988 (0.07919)\nchi2=2.921, dof=1, p=0.0875"
    out({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1",
         "name": "mcp__chiron__chiron_query", "input": {"question": "asthma by gender"}}]}})
    out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1",
        "content": json.dumps({"dataset_id": "ds", "count": 841, "cohort_def": [], "printed": printed})}]}})
    text = {"right": GOOD, "twice": GOOD.replace("0.0875", "0.088"), "stubborn": GOOD.replace("0.0875", "0.088"),
            "chart": GOOD + '\n\n```chart\n{"type":"bar","data":[{"x":"Women","y":8.89},{"x":"Men","y":7.95}]}\n```'}[mode]
else:
    text = GOOD.replace("0.0875", "0.088") if mode == "stubborn" else GOOD
out({"type": "result", "subtype": "success", "is_error": False, "result": text, "total_cost_usd": 0.01})
'''
os.makedirs(os.path.join(tmp, "bin"))
fake = os.path.join(tmp, "bin", "claude")
with open(fake, "w") as fh:
    fh.write(FAKE)
os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)

from chiron_mcp import webapp  # noqa: E402


def run(mode: str, thread=None):
    log = os.path.join(tmp, f"{mode}.log")
    os.environ.update(FAKE_LOG=log, FAKE_MODE=mode)
    events = list(webapp.ask_stream("Compare asthma between women and men", None, "tester", False, thread))
    answers = [p for e, p in events if e == "answer"]
    tid = next((p for e, p in events if e == "thread"), None)
    runs = open(log).read().split()
    return answers, runs, tid


def latest_trace(tid):
    files = sorted((webapp._trace_root() / webapp.tracing._safe(tid)).glob("*.json"), key=os.path.getmtime)
    return json.loads(files[-1].read_text()) if files else {}


answers, runs, tid = run("right")
check("an answer whose figures all come from its tools is shown at once",
      len(answers) == 1 and "p = 0.0875" in answers[0] and runs == ["first"], f"{answers} {runs}")
tr = latest_trace(tid)
check("the trace keeps the server's check of every figure",
      {f["status"] for f in (tr.get("post") or {}).get("figure_check") or []} <= {"tool", "worked"}
      and len((tr.get("post") or {}).get("figure_check") or []) >= 6, (tr.get("post") or {}).get("figure_check"))
check("the trace's figures say the same", tr.get("figures")
      and not any(f["status"] in ("missing", "twice") for f in tr.get("figures") or [])
      and next(f for f in tr["figures"] if f["text"] == "8.89%").get("printed") == "0.08888", tr.get("figures"))
check("the trace says every figure traces back to a tool",
      any("Every figure in the answer traces back" in c["title"] for c in tr.get("checks") or []),
      [c["title"] for c in tr.get("checks") or []])
check("the trace keeps what a follow-up may give again", tr.get("carried") == 2
      and {"445", "5007", "0.0875"} <= set(tr.get("numbers") or []), (tr.get("numbers") or [])[:20])

answers, runs, tid2 = run("followup", thread=tid)
check("a follow-up may give an earlier answer's figures again without a tool",
      len(answers) == 1 and "8.89%" in answers[0] and runs == ["resume"] and "could not check" not in answers[0],
      f"{answers} {runs}")

answers, runs, _ = run("twice")
check("an answer with a figure rounded from a rounding is held back and asked for again",
      len(answers) == 1 and "p = 0.0875" in answers[0] and "0.088" not in answers[0] and runs == ["first", "resume"],
      f"{answers} {runs}")

answers, runs, tid3 = run("stubborn")
check("an answer still wrong when asked again is shown with a line naming the figure",
      len(answers) == 1 and "Ask could not check 0.088 against what its tools returned" in answers[0]
      and runs == ["first", "resume"], f"{answers} {runs}")
tr = latest_trace(tid3)
check("the trace warns of it", any("0.088" in c["title"] and c["level"] == "warn" for c in tr.get("checks") or []),
      [c["title"] for c in tr.get("checks") or []])
check("a figure no tool gave is not kept for a follow-up", "0.088" not in (tr.get("numbers") or []))

answers, runs, _ = run("chart")
check("a chart value no tool gave holds the answer back too",
      runs == ["first", "resume"] and len(answers) == 1 and "7.95" not in answers[0], f"{answers} {runs}")

print()
print("all passed" if not fails else f"{len(fails)} failed: {fails}")
sys.exit(1 if fails else 0)
