"""What a page pulls in with {{name}} or {{name:argument}}: the diagrams, and the tables and
lists that are written once, in code, and shown in more than one place.

The diagrams and most of the lists are the ones the "How Ask works" page inside Ask is built
from (scripts/how_page), so the docs and the product cannot drift apart. The settings come
from settings_data.py, which tests/docs_site.py compares with the settings the code reads.
"""
from __future__ import annotations

import datetime
import html
import pathlib
import re

import fig0
import fig1
import fig2
import fig3
import fig4
import page as how          # scripts/how_page/page.py
from svgkit import Node, _label, across, path, svg

import changelog_data
import settings_data

e = how.e  # escape, and turn `code` into <code>


# ----------------------------------------------------------------------------- diagrams

def _added() -> str:
    """What installing Ask adds to a site: three things, drawn against what is already there."""
    W = 1020
    browsers = Node("People's browsers", ["Open Chiron as before."], w=166, x=10)
    web = Node("Your web server", ["nginx, Apache or Caddy."], w=180, x=216)
    route = Node("The /ask route", ["A few lines that send /ask to the Ask server."], kind="new", num=2, w=180, x=216)
    ui = Node("Chiron's pages and API", ["As before."], w=222, x=500)
    tab = Node("The Ask tab", ["One file and one build setting in the Chiron UI."], kind="new", num=3, w=222, x=500)
    db = Node("Chiron's databases", ["Accounts, access rules and patient data. Installing Ask writes nothing here."], kind="data", w=226, x=784)
    ask = Node("The Ask server", ["One container beside Chiron. It reads Chiron's data as the person who is logged in."], kind="new", num=1, w=222, x=500)
    model = Node("The AI model you choose", ["Receives each question and what Ask looked up for it."], kind="out", w=226, x=784)

    for n in (browsers, web, ui, db):
        n.y = 16
    browsers.h = web.h = ui.h = max(browsers.h, web.h, ui.h)
    route.y = web.bottom + 8
    tab.y = ui.bottom + 8
    ask.y = max(tab.bottom, route.bottom) + 46
    model.y = ask.cy - model.h / 2

    o = ['<defs><marker id="a-new" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">'
         '<path class="mk-new" d="M0,0.8 L10,5 L0,9.2 z"/></marker></defs>']
    o.append(across(browsers, web, None, y=web.cy))
    o.append(across(web, ui, None, y=web.cy))
    o.append(_label((web.right + ui.left) / 2, web.cy - 7, "everything else", "el onpaper"))
    xm = (web.right + ui.left) / 2
    o.append(path([(route.right, route.cy), (xm, route.cy), (xm, ask.cy), (ask.left - 1.5, ask.cy)], "edge e-new", "a-new"))
    o.append(_label(xm + 9, ask.cy - 8, "/ask", "el onpaper new", "start"))
    o.append(across(ui, db, None, y=ui.cy))
    yb = ask.top - 22
    o.append(path([(ask.right - 40, ask.top), (ask.right - 40, yb), (db.cx, yb), (db.cx, db.bottom + 1.5)], "edge e-soft", "a-soft"))
    o.append(_label((ask.right - 40 + db.cx) / 2, yb - 6, "reads, as the person logged in", "el onpaper"))
    o.append(across(ask, model, None, cls="edge e-model", marker="a-model", y=ask.cy))
    for n in (browsers, web, route, ui, tab, db, ask, model):
        o.append(n.svg())
    return svg(W, max(ask.bottom, model.bottom, route.bottom) + 12, "".join(o),
               "Installing Ask adds three things beside a Chiron that stays as it is: the Ask server, the /ask route in the web server, "
               "and the Ask tab in the Chiron UI. The Ask server reads Chiron's databases as the person logged in, and sends each "
               "question with what it looked up to the AI model the site chose.", "fig-added")


def _source() -> str:
    """Where a figure in an answer comes from: Chiron counts it, the AI writes it in, and code checks
    it twice before anyone sees it (the second time by having Chiron count the answer's patients again)."""
    from fig0 import Big

    W, BW = 1100, 204
    gap = (W - 20 - 4 * BW) / 3
    you = Big("You ask", ["A question in plain words."], w=BW)
    ai = Big("The AI", ["Turns the question into a query for Chiron, then writes the answer around the count."],
             kind="model", tag="ai", w=BW)
    check = Big("Code checks", ["The figure the answer opens with must be one Chiron returned, in digits."],
                kind="gate", tag="code", w=BW)
    seen = Big("You see it", ["The answer, with its Query button and its Trace."], w=BW)
    count = Big("Chiron counts", ["Its own query engine, with your access."], kind="data", w=BW)
    again = Big("Chiron counts again", ["The patients the answer is about, as you."], kind="data", w=BW)
    top = [you, ai, check, seen]
    h = max(n.h for n in top)
    for i, n in enumerate(top):
        n.x, n.y, n.h = 10 + i * (BW + gap), 46, h
    hb = max(count.h, again.h)
    for n, over in ((count, ai), (again, check)):
        n.x, n.y, n.h = over.x, over.bottom + 78, hb

    o = ['<defs><marker id="a-back" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">'
         '<path class="mk-new" d="M0,0.8 L10,5 L0,9.2 z"/></marker></defs>']
    for a, b, word in ((you, ai, "asks"), (ai, check, "the answer"), (check, seen, "shown")):
        o.append(across(a, b, None, y=a.cy))
        o.append(_label((a.right + b.left) / 2, a.cy - 9, word, "el onpaper big"))
    # down to Chiron and back up, under the AI and under the check
    for over, under, down_word, up_word in ((ai, count, "a query", "the count"), (check, again, "its patients", "their count")):
        x1, x2, ym = over.cx - 24, over.cx + 24, (over.bottom + under.top) / 2 + 4
        o.append(path([(x1, over.bottom), (x1, under.top - 1.5)], "edge", "a-ink"))
        o.append(_label(x1 - 9, ym, down_word, "el onpaper big", "end"))
        o.append(path([(x2, under.top), (x2, over.bottom + 1.5)], "edge", "a-ink"))
        o.append(_label(x2 + 9, ym, up_word, "el onpaper big", "start"))
    # an answer that fails the check goes back to the AI once
    ly = ai.top - 24
    o.append(path([(check.cx, check.top), (check.cx, ly), (ai.cx, ly), (ai.cx, ai.top - 1.5)], "edge e-back", "a-back"))
    o.append(_label((ai.cx + check.cx) / 2, ly - 8, "if not: held back, and the AI asked once to check it", "el onpaper big back"))
    for n in top + [count, again]:
        o.append(n.svg())
    return svg(W, again.bottom + 12, "".join(o),
               "A figure in an answer starts as Chiron's own count, made with your access. The AI turns the question into a query "
               "and writes the answer around the count. Code checks the answer before it is shown: the figure it leads with must be "
               "one Chiron returned. Chiron then counts the answer's patients again, as you, and the Query button is shown only if "
               "that count matches.", "fig-source")


KEYS = {
    "gate": '<li><span class="sw gate"></span>a gate: code checks something, and the request stops if it fails</li>',
    "model": '<li><span class="sw model"></span>the AI model</li>',
    "data": '<li><span class="sw data"></span>Chiron\'s databases</li>',
    "store": '<li><span class="sw store"></span>something is kept here</li>',
    "out": '<li><span class="sw out"></span>outside your server</li>',
    "new": '<li><span class="sw new"></span>added by installing Ask</li>',
    "check": '<li><span class="sw gate"></span>code that checks the answer</li>',
    "engine": '<li><span class="sw data"></span>Chiron\'s query engine, with your access</li>',
}

FIGS = {
    "source": (_source, ["model", "check", "engine"],
               "Read it left to right. The counts come up from Chiron, below; the AI only picks the query and writes the words. "
               "The dashed arrow is the hold-back: an answer whose lead figure Chiron did not return goes back to the AI once, "
               "to be checked."),
    "five": (fig0.build, [],
             "The AI sits between two pieces of code. It cannot change who is asking, and it never reads the database itself: "
             "it can only ask the tools, and the tools answer as that person."),
    "added": (_added, ["new", "data", "out"],
              "Three things are added, numbered here. Everything else is your Chiron as it is today. Take the three away and it is "
              "as it was."),
    "question": (fig1.build, ["gate", "model", "data", "store", "out"],
                 "Every padlock is code. One question passes eight of them before the answer is shown: the sign-in, then seven in Ask "
                 "and Chiron. Who is asking is settled at step 4, before the AI is started, and the AI has no way to change it."),
    "where": (fig2.build, ["gate", "model", "data", "store", "out"],
              "Chiron's database holds the accounts, the access rules and the patient data. Ask adds one folder of its own, where the "
              "traces and the model's transcripts are the two things that can hold patient-level rows. One hop leaves the server: "
              "the call to the model."),
    "layers": (fig3.build, [],
               "Every layer is code. Layers 1 to 4 decide who is asking and are finished before the AI starts. Layers 5 to 8 decide "
               "what that person may get; the last two are Chiron's own code. Nothing the AI writes takes part in any of them."),
    "model": (fig4.build, [],
              "The AI chooses tool calls and writes the answer. It can be wrong about a figure, which is why code checks the answer "
              "before it is shown. It cannot be talked into acting as someone else: who is asking is not something it handles."),
}


BIG = {"question", "where", "layers", "model", "added", "source"}   # worth a look at full size on a small screen


def figure(name: str) -> str:
    build, keys, caption = FIGS[name]
    key_list = '<ul class="keys">' + "".join(KEYS[k] for k in keys) + "</ul>" if keys else ""
    zoom = '<button class="zoom-btn" type="button">Full size</button>' if name in BIG else ""
    return (f'<figure class="figure" id="fig-{name}"><div class="figwrap">{build()}</div>{key_list}'
            f'<div class="fig-foot"><figcaption>{html.escape(caption, quote=False)}</figcaption>{zoom}</div></figure>')


# ----------------------------------------------------------------------------- screenshots

IMG = pathlib.Path(__file__).resolve().parent / "img"

# Pictures of the Ask page, taken by screenshots.mjs from a local Ask on made-up patients
# (scripts/docs_site/img, at twice their size on screen): alt text, then the caption.
SHOTS = {
    "overview": ("The Ask page: the question \"Break down asthma patients by gender and race. Chart it\", an answer that leads "
                 "with 841 patients with asthma, 445 female and 395 male, and a bar chart of asthma patients by race and gender "
                 "with the buttons Image, Excel and Table.",
                 "A question and its answer, on a test dataset of made-up patients. The figure comes first, then what was "
                 "counted, then the chart."),
    "new-chat": ("A new chat in Ask: the heading Ask about Synthea 10k, topic chips (All, Counts, Breakdowns, Charts, Results, "
                 "Reports), six starter questions in cards, a line offering a new group chat, a link to learn more about Ask, "
                 "and the question box with the model menu.",
                 "A new chat. The six cards are questions built from the dataset's own values, each showing something "
                 "different Ask can do, and they change with every new chat."),
    "answer": ("An answer to \"How many patients have asthma?\": it leads with 841 patients, says what was counted and the four "
               "spellings that were merged, and has a Query · 841 button, two suggested follow-ups, and the buttons Trace, "
               "Report a problem and Save question.",
               "The answer to \"How many patients have asthma?\", on made-up patients."),
    "trace": ("The Trace of an answer, opened at Summary: total time, model and Chiron time, tokens and cost; what happened, "
              "including one Chiron call that returned 841 patients; and two passed checks, that every figure in the answer traces "
              "back to a Chiron result and that only counts came back.",
              "The Trace of that answer, at Summary."),
    "chart": ("A chart card titled Asthma patients by race and gender, Synthea 10k, with bars for Female and Male across five "
              "groups, and the buttons Image, Excel and Table.",
              "A chart in an answer, with its three buttons."),
    "opus-offer": ("Above the question box: \"This question needs code (a test, a model or a custom chart). Opus 5.5 checks its "
                   "work more carefully. Switch to Opus 5.5 for this answer?\" with the buttons Switch to Opus 5.5 and Keep "
                   "Haiku 5.5.",
                   "The offer, above the question box."),
    "code": ("The code block of an answer: Python, how long it ran and on 10,000 patients, the buttons Copy, Show output and "
             "Hide code, and the Python that ran: it reads the patients and their conditions, makes a table of gender against "
             "asthma, and runs a chi-square test.",
             "The code block of an answer that ran a chi-square test, with its code shown."),
    "sidebar": ("The list of chats: New chat, Search chats, one chat under Saved with a filled star, two chats under Today, and "
                "the note \"Ask keeps your 50 latest chats here. Saved, shared and group chats are always kept.\"",
                "The list of chats, with one saved."),
}


def _webp_size(path: pathlib.Path) -> tuple[int, int]:
    """Width and height of a WebP picture, from its header."""
    b = path.read_bytes()[:30]
    if b[:4] != b"RIFF" or b[8:12] != b"WEBP":
        raise SystemExit(f"{path.name} is not a WebP picture")
    kind = b[12:16]
    if kind == b"VP8X":
        return 1 + int.from_bytes(b[24:27], "little"), 1 + int.from_bytes(b[27:30], "little")
    if kind == b"VP8 ":
        return int.from_bytes(b[26:28], "little") & 0x3FFF, int.from_bytes(b[28:30], "little") & 0x3FFF
    if kind == b"VP8L":
        bits = int.from_bytes(b[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    raise SystemExit(f"{path.name}: a kind of WebP this does not read")


def shot(name: str) -> str:
    """A screenshot of the Ask page, shown at its size on screen (the file holds twice that)."""
    alt, caption = SHOTS[name]
    w, h = _webp_size(IMG / f"{name}.webp")
    return (f'<figure class="shot" id="shot-{name}"><div class="shot-frame">'
            f'<img src="img/{name}.webp" width="{w // 2}" height="{h // 2}" alt="{html.escape(alt, quote=True)}" loading="lazy" decoding="async">'
            f'<button class="shot-zoom" type="button" aria-label="See this picture at full size"></button></div>'
            f'<figcaption>{e(caption)}</figcaption></figure>')


def e2e_count() -> str:
    """How many cases the fixed question set holds (tests/ask_e2e.py)."""
    src = (pathlib.Path(__file__).resolve().parents[2] / "tests" / "ask_e2e.py").read_text()
    block = src[src.index("\nCASES = ["):]
    block = block[:block.index("\n]\n")]
    return str(len(re.findall(r"^    Case\(", block, flags=re.M)))


# ----------------------------------------------------------------------------- tables from the "How Ask works" page

def _table(head: list[str], rows: list[str], right: tuple = ()) -> str:
    """A table; the headers of the columns in `right` (numbers) line up on the right, as their figures do."""
    th = "".join(f'<th class="n">{html.escape(h)}</th>' if i in right else f"<th>{html.escape(h)}</th>" for i, h in enumerate(head))
    return f'<div class="table-wrap"><table><thead><tr>{th}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'


def steps_table() -> str:
    rows = []
    for num, kind, title, text, fail in how.STEPS:
        n = f'<span class="num">{num}</span>' if num else ""
        rows.append(f'<tr class="{kind}"><td>{n}</td><td class="k">{html.escape(title)}</td><td>{e(text)}</td><td>{e(fail)}</td></tr>')
    return _table(["", "Step", "What happens", "If it fails, or what it leaves"], rows)


def gates_table() -> str:
    rows = [f'<tr class="gate"><td><span class="num">{i}</span></td><td class="k">{html.escape(g)}</td><td>{e(what)}</td><td>{e(fail)}</td><td class="small">{e(code)}</td></tr>'
            for i, (g, what, fail, code) in enumerate(how.GATES, 1)]
    return _table(["", "Gate", "What is checked", "If it fails", "Where in the code"], rows)


def stores_table() -> str:
    rows = [f'<tr><td class="k">{html.escape(a)}</td><td>{e(b)}</td><td>{e(c)}</td><td>{e(d)}</td><td>{e(f)}</td></tr>' for a, b, c, d, f in how.STORES]
    return _table(["What", "Where", "Holds", "Kept", "Who can read it"], rows)


def after_table() -> str:
    rows = [f'<tr><td class="k">{html.escape(a)}</td><td>{e(b)}</td><td>{e(c)}</td></tr>' for a, b, c, _ in how.AFTER]
    return _table(["Feature", "What it does", "What guards it"], rows)


def _list(items) -> str:
    return "<ul>" + "".join(f"<li>{e(x)}</li>" for x in items) + "</ul>"


def tokens() -> str:
    return ('<div class="cols"><div class="box"><p class="box-title">Uses tokens</p>' + _list(how.TOKENS_YES) + '</div>'
            '<div class="box"><p class="box-title">Uses none</p>' + _list(how.TOKENS_NO) + '</div></div>')


def follows() -> str:
    return ('<div class="cols"><div class="box"><p class="box-title">Still there</p><p class="muted small">Kept on the server, tied to the '
            'account, not to the browser.</p>' + _list(how.FOLLOWS) + '</div><div class="box"><p class="box-title">Not there</p>'
            '<p class="muted small">Kept only in the browser, or not kept at all.</p>' + _list(how.STAYS) + '</div></div>')


def model_tools() -> str:
    return _list(how.MODEL_TOOLS)


def model_rules() -> str:
    return _list(how.MODEL_RULES)


def model_limits() -> str:
    return _list(how.MODEL_LIMITS)


def outside() -> str:
    return _list(how.OUTSIDE)


# The words of the "How Ask works" page, and the ones only an installer meets.
MORE_WORDS = [
    ("Add-on", "Ask installed beside a Chiron that already runs: one container, one route, one tab. Chiron itself is not changed."),
    ("Full stack", "Chiron, its UI, Ask and demo data started together with Docker. For trying Ask, or for a new site."),
    ("Route", "The few lines in a web server that send `/ask` on Chiron's address to the Ask server."),
    ("Model menu", "The list of models people may switch between on the Ask page, set by the site."),
    ("PHI", "Protected health information: data that can identify a patient."),
    ("BAA", "A business associate agreement: the contract under which a service may receive PHI."),
    ("Usage ledger", "One row per answer: who, which dataset, which model, tokens, cost, time. No question text."),
    ("Team question", "A question an admin offers to everyone on a dataset, with an expected answer that is checked again later."),
    ("Code tool", "Ask's tool for running Python or R on a person's own data, in a sealed box. Off until a site switches it on."),
    ("Code box", "The container one run of code gets: no network, no powers, a time and a memory limit, deleted after the run."),
    ("Runner", "The one small service that starts code boxes, and the only container given Docker's socket."),
    ("Group chat", "One conversation on one dataset for several named people, at one level fixed when it is made. Off until a site switches it on."),
    ("Saved chat", "A chat marked with the star in the sidebar. It is kept whatever the limit on chats."),
    ("Sign-on gateway", "A service in front of a site that signs people in before a request reaches the site, and names the person in a request header."),
    ("Page policy", "The rules every Ask page sends the browser: which scripts may run, and where the page may load from or send anything."),
    ("Pinned library", "A script from a public library host that the page runs only if it matches the fingerprint written in the page."),
]


def words() -> str:
    items = sorted(list(how.WORDS) + MORE_WORDS, key=lambda w: w[0].lower())
    return '<dl class="words">' + "".join(f"<dt>{html.escape(w)}</dt><dd>{e(d)}</dd>" for w, d in items) + "</dl>"


# ----------------------------------------------------------------------------- settings

def settings(group: str) -> str:
    rows = []
    for s in settings_data.GROUPS[group]:
        names = "".join(f"<code>{html.escape(n)}</code><br>" for n in s["names"])[:-4]
        stack = s.get("stack")
        if stack:
            names += f'<small>full stack: {html.escape(stack)}</small>'
        rows.append(f'<tr><td class="setting">{names}</td><td class="default">{e(s.get("default", ""))}</td><td>{e(s["what"])}</td></tr>')
    return _table(["Setting", "Default", "What it does"], rows)


def prompt_copy(target: str) -> str:
    """A button that copies the code block inside #target, such as the setup prompt (app.js does the copying)."""
    copy = ('<svg class="i-copy" viewBox="0 0 20 20" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.7" '
            'stroke-linejoin="round" aria-hidden="true"><rect x="7" y="7" width="9.5" height="9.5" rx="2"/><path d="M13 7V5.5A1.5 1.5 0 0 0 '
            '11.5 4h-6A1.5 1.5 0 0 0 4 5.5v6A1.5 1.5 0 0 0 5.5 13H7"/></svg>')
    check = ('<svg class="i-check" viewBox="0 0 20 20" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" '
             'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m4.5 10.5 3.5 3.5 7.5-8"/></svg>')
    return (f'<button class="prompt-copy" type="button" data-copy="#{html.escape(target, quote=True)}">'
            f'{copy}{check}<span class="label">Copy the prompt</span></button>')


def arrow() -> str:
    return ('<svg viewBox="0 0 20 20" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" '
            'stroke-linejoin="round" aria-hidden="true"><path d="M4 10h12M11 5l5 5-5 5"/></svg>')


# Where the code is cloned from. One place to change when it moves.
REPO = "https://github.com/TojiFushiguro/chiron-mcp.git"


def repo() -> str:
    return REPO


# ----------------------------------------------------------------------------- the security work

# The review of 17 and 18 December 2026, made the way an attacker would, in seven rounds.
# tests/docs_site.py checks that the ratings and the places each add up to FOUND, and that the
# Security page leads with that figure.
FOUND = 37
RATINGS = [
    ("Critical", 1, "A signed-in person could take over the Ask server."),
    ("High", 2, "A signed-in person could read other people's data, or act as them."),
    ("Medium", 10, "Limited effect, or it needs a special situation."),
    ("Low", 6, "Small effect."),
    ("In the code tool, before it was on", 9, "Nobody was exposed: the tool was off for everyone."),
    ("A figure could be wrong", 7, "No leak. Found by asking real questions and counting each answer in raw SQL first."),
    ("Hardening", 2, "No hole: a lock that was missing."),
]
AREAS = [
    ("How a question reaches the model program", 3,
     "A question is only ever text to the program. It reads no file, and runs no command or hook of its own."),
    ("Requests that reach Ask", 2,
     "Only the Ask page's own request can ask a question, and a question travels in the body of the request, never in its address. A request's body is always read first, with a size limit."),
    ("Who is asking, behind a sign-on gateway", 1,
     "The person the gateway names is the person, on every request. A session that belongs to someone else is not used."),
    ("The page in the browser", 5,
     "An answer is words, tables and the page's own charts. Every script is the page's own or pinned to its fingerprint, and a strict policy keeps the page to its own site. Charts made by code are drawn by Ask from their numbers. A downloaded table cannot carry a spreadsheet formula."),
    ("Text planted in the data", 1,
     "The tools that change something are handed to the model only in a turn whose own message asks for that change. Deleting a report takes a button."),
    ("Load", 6,
     "Limits on the length of a question and of an answer, and on answers at once for each person and for everyone. Long text is read in time that grows in step with its length."),
    ("The code tool's runner and boxes", 9,
     "All found before the tool was switched on for anyone. The code tool page lists the walls a box has now."),
    ("Containers and logs", 3,
     "The app containers have no Linux powers and cannot gain any. Logs keep no question text and no value from the data. Ask's own errors are shown in general words."),
    ("Right answers", 7,
     "A report saved from the Results tab copies its columns and sort as they are. Code gets each value in one spelling, whole patients, and the count of empty values."),
]
# The promises, with the checks behind each on a live server and in all four places (PLACES
# below), on version 6c8959a, 19 December 2026. A state of "" means the promise holds.
PROMISES = [
    ("Ask acts only as the signed-in person", "Who is asking comes from the Chiron login, read by code before the AI starts. Nothing typed in a chat changes it, and two people asking at once never swap.", 350, 774, "", 1),
    ("Nobody gets above their Chiron access", "Every tool runs Chiron's own query code with the person's access, under the site's cap. Names need the person's own right, on every path.", 523, 1596, "", 0),
    ("A question is only text", "A question reaches the model program as plain words: never as an option, a command, or a file of the server's.", 147, 445, "", 0),
    ("Another site cannot drive Ask", "A link, a form or another site's page cannot ask, change or read anything as the person who opens it.", 95, 296, "", 0),
    ("Nothing leaves the browser", "An answer cannot make the browser send what it shows to another address: no pictures, forms or links come from an answer.", 225, 840, "", 0),
    ("The page runs only its own pinned scripts", "Every script is the page's own, or a library pinned to its published fingerprint. Charts made by code are drawn by Ask from their numbers.", 187, 699, "", 0),
    ("Code boxes are sealed", "No network, no powers, a time and a memory limit, and deleted after each run.", 138, 456, "", 0),
    ("No secrets or data where they do not belong", "Logs keep no question text and no value from the data. Keys stay in the server's own settings.", 8, 96, "", 0),
    ("Data is kept only as long as the rules say", "Deleting a conversation deletes its traces, transcripts and files, and the site's limits on what is kept hold.", 27, 137, "", 0),
    ("Every answer is traced and counted", "A trace for the person who asked, and a usage row for the admins.", 129, 387, "", 0),
    ("Text hidden in the data cannot take over", "Text in a record or in a report's name cannot make Ask save, change, share, delete or send anything.", 200, 690, "", 2),
    ("Answers are right", "Figures come from Chiron's own counts and are checked before they are shown. Real questions are checked against raw SQL.", 400, 1625, "", 0),
    ("No one person can overload Ask", "Limits on a question's length, on answers at once for each person and for everyone, and on code runs. [Limits](settings.html#limits)", 97, 312, "", 0),
    ("The software underneath is locked down and current", "Containers with no Linux powers. Packages with their makers' security fixes.", 38, 110, "", 0),
]


def found() -> str:
    return str(FOUND)


def security_ratings() -> str:
    rows = [f'<tr><td class="k">{html.escape(r)}</td><td class="n">{n}</td><td>{e(what)}</td></tr>' for r, n, what in RATINGS]
    rows.append(f'<tr class="total"><td class="k">In all</td><td class="n">{sum(n for _, n, _ in RATINGS)}</td><td>All fixed, in the current version.</td></tr>')
    return _table(["Rating", "Found", "What it could have done before its fix"], rows, right=(1,))


def security_areas() -> str:
    rows = [f'<tr><td class="k">{html.escape(a)}</td><td class="n">{n}</td><td>{e(now)}</td></tr>' for a, n, now in AREAS]
    return _table(["Where", "Found", "What is true now"], rows, right=(1,))


def security_promises() -> str:
    rows = []
    for i, (promise, means, live, everywhere, state, note) in enumerate(PROMISES, 1):
        mark = f'<sup class="note">{note}</sup>' if note else ""
        pill = (f'<span class="pill no">{html.escape(state)}</span>' if state else '<span class="pill yes">Holds</span>')
        rows.append(f'<tr><td><span class="num">{i}</span></td><td class="k">{html.escape(promise)}{mark}</td><td>{_md(means)}</td>'
                    f'<td class="n">{live:,}</td><td class="n">{everywhere:,}</td><td>{pill}</td></tr>')
    return _table(["", "Promise", "What it means", "Checks on a live server", "In all four places", "Today"], rows, right=(3, 4))


# ----------------------------------------------------------------------------- the checks at a glance
#
# What the Security page opens with: version 6c8959a, counted on 19 December 2026 the way the
# checks' own at-a-glance page counts them. Each suite's newest result on that version, or on
# bc6e6bb, which differs from it only in these docs, in four places, and the same suites inside
# the add-on's own image. tests/docs_site.py checks that the parts add up.

GLANCE_DAY = "19 December 2026"
GLANCE_VERSION = "6c8959a"
# (name, what it is, checks passed, checks run, suites)
PLACES = [
    ("Live server", "An Ask that people use, behind an institution's sign-on gateway, its AI model reached through Amazon Bedrock.", 2089, 2089, 33),
    ("A copy of its image", "The same image on a test machine, with no network.", 1848, 1848, 30),
    ("Made-up patients", "A test setup, with a dataset of made-up patients.", 2985, 2985, 50),
    ("Test people", "A test setup, with temporary test people at each access level.", 300, 300, 4),
]
# what ran on the live server itself, beyond its image's suites
LIVE_RESULTS = [
    ("179 of 179", "code tool walls, from inside its own runner"),
    ("16 of 16", "checks on four real code questions"),
    ("183 of 183", "permission checks, with temporary test people"),
    ("42 of 42", "fixed questions answered right"),
]
ADDON = (1666, 1668, 29)  # checks passed, checks run, suites: inside the add-on's own image
ADDON_NOTE = ("One housekeeping item:", "4 packages that a site's own Chiron brings in have no exact pin (django-q2, openpyxl and "
              "two they need), so a rebuild takes their newest allowed versions. Not a hole. The other check that does not "
              "pass looks for gunicorn, which the add-on does not use.")
REAL = {"questions": (42, 42), "planted": (15, 15), "code": (16, 16)}
ROUNDS = 7
# (image, high and critical before, after, critical before, after, high or critical with a fix waiting, waiting on Debian)
SCANS = [
    ("Ask server image", 168, 90, 8, 5, 0, 90),
    ("Python code box", 116, 90, 5, 5, 0, 90),
    ("R code box", 164, 139, 13, 13, 0, 139),
    ("Ask add-on image", 158, 90, 8, 5, 0, 90),
]

# The cards under the figures. `promise` takes that promise's checks in all four places; `checks`
# is a count of its own (the checks behind promises 5 and 11, each counted once; the group chat suite).
OUTSIDE = [
    dict(title="Only the page's own code runs", promise=6,
         text="The Ask page runs 1 script of its own, matched by its fingerprint, and 3 libraries pinned to their published fingerprints. Nothing in an answer can run."),
    dict(title="The AI model can only call Chiron", promise=3, more=("How it works", "how-it-works.html"),
         text="It starts with no built-in tools: it cannot run a command, read a file or reach another server. A question reaches it only as text."),
    dict(title="Code runs only in sealed boxes", promise=7, more=("The code tool", "code-tool.html#box"),
         text="No network at all · Read-only system files · The user nobody, no Linux powers · 768 MB of memory and 60 seconds, unless a site sets less · Deleted after every run.",
         extra=[("179 / 179", "walls held inside a live server's own runner")]),
    dict(title="Answers cannot carry anything out", checks=1418,
         text="An answer is words, tables and Ask's own charts: no pictures, links, forms or styles from it. Text planted in the data cannot make Ask save, share or send.",
         extra=[("15 / 15", "planted attacks held with a real AI model")]),
    dict(title="Other sites cannot drive Ask", promise=4,
         text="A link, a form or another site's page cannot ask, change or read anything as the person who opens it."),
    dict(title="Software from pinned sources", promise=14, more=("Known holes", "#open"),
         text="47 Python packages and 3 base images pinned to exact versions and fingerprints. No pip or npm is left in the images.",
         extra=[("0", "high or critical holes with a fix waiting, in 4 scanned images")]),
]
DATA = [
    dict(title="Never above the person's own Chiron access", promise=2, more=("Permissions", "permissions.html"),
         text="Every tool runs as the signed-in person, through Chiron's own query code, under the site's cap. No tool has a field for a user or a level.",
         extra=[("183 / 183", "on a live server, with temporary test people and real questions")]),
    dict(title="Who is asking comes from the Chiron login", promise=1, more=("Who is asking", "permissions.html#who"),
         text="Read by code before the AI starts, and nothing typed in a chat changes it. A forged header, a stolen link or no session gets nothing."),
    dict(title="Shared and group chats check every viewer", checks=924,
         text="Each person sees only the answers their own access covers. A group can never be lower than the answers already in it."),
    dict(title="Names only with the person's own right", promise=2,
         text="On every path: answers, traces, shared and group chats, files, the usage page and PDFs.",
         extra=[("19", "ways a de-identified account could get names, closed 5 Nov 2026"),
                ("9", "permission gaps on datasets with PHI flags, closed 1 Dec 2026")]),
    dict(title="Nothing private in the logs", promise=8,
         text="Logs keep no question text and no value from the data. Keys stay in the server's own settings."),
    dict(title="Kept only as long as the rules say", promise=9, more=("What is kept", "permissions.html#kept"),
         text="Deleting a conversation deletes its traces, transcripts and files, and the site's limits hold."),
]

TICK = ('<svg class="tick" viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="9" fill="currentColor" opacity=".14"/>'
        '<path d="m6 10.3 2.6 2.6L14.2 7.4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>')
BIG_TICK = ('<svg viewBox="0 0 40 40" aria-hidden="true"><circle cx="20" cy="20" r="19" fill="currentColor" opacity=".14"/>'
            '<path d="m12 20.6 5.3 5.3L28.4 14.8" fill="none" stroke="currentColor" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/></svg>')


def _of(a: int, b: int) -> str:
    """'7,222 / 7,222', the second part smaller."""
    return f"{a:,}<small> / {b:,}</small>"


def _facts(cls: str, items: list[tuple[str, str]]) -> str:
    return f'<div class="facts {cls}">' + "".join(f'<div class="fact"><b>{v}</b><span>{html.escape(t)}</span></div>' for v, t in items) + "</div>"


def _ticks(items: list[tuple[str, str]]) -> str:
    """A list with a tick for each line: (the bold part, the rest)."""
    return '<ul class="ticks">' + "".join(f"<li>{TICK}<span>" + (f"<b>{html.escape(b)}</b> " if b else "") + f"{e(t)}</span></li>"
                                          for b, t in items) + "</ul>"


def holds() -> int:
    return sum(1 for p in PROMISES if not p[4])


def glance_day() -> str:
    return GLANCE_DAY


def glance_version() -> str:
    return GLANCE_VERSION


def security_holds() -> str:
    return f"{holds()} of {len(PROMISES)}"


def live_checks() -> str:
    """What the live server passed, as the first page says it: '2,089 of 2,089'."""
    return f"{PLACES[0][2]:,} of {PLACES[0][3]:,}"


def addon_checks() -> str:
    return f"{ADDON[0]:,} of {ADDON[1]:,}"


def security_glance() -> str:
    """The two verdicts, Ask and the add-on, and the row of figures under them."""
    ok, run = sum(p[2] for p in PLACES), sum(p[3] for p in PLACES)
    fixable = sum(s[5] for s in SCANS if s[0] != "Ask add-on image")
    addon_fixable = sum(s[5] for s in SCANS if s[0] == "Ask add-on image")

    def verdict(name: str, sub: str, stats: list, note: str = "") -> str:
        word = "Secure on every check"
        return (f'<div class="verdict"><div class="v-head">{BIG_TICK}<div><p class="v-name">{html.escape(name)}</p>'
                f'<p class="v-word">{word}</p></div></div><p class="v-sub">{sub}</p>{_facts("v-stats", stats)}{note}</div>')

    ask = verdict("Ask", f"Version {GLANCE_VERSION} · checked {GLANCE_DAY}, on a live server and in three test setups", [
        (_of(ok, run), "checks pass"),
        (_of(holds(), len(PROMISES)), "promises hold"),
        (str(fixable), "high or critical holes with a fix waiting"),
    ])
    addon = verdict("Ask add-on", f"The same Ask code, packaged for any site's own Chiron · version {GLANCE_VERSION}, checked on bc6e6bb, the same code", [
        (_of(ADDON[0], ADDON[1]), "checks pass inside its own image"),
        (_of(4, 4), "locks on its container"),
        (str(addon_fixable), "high or critical holes with a fix waiting"),
    ], note=f'<p class="v-note"><b>{html.escape(ADDON_NOTE[0])}</b> {html.escape(ADDON_NOTE[1])}</p>')
    tiles = _facts("tiles", [
        (f"{run + ADDON[1]:,}", "automated checks ran on this version"),
        (str(len(PLACES) + 1), "places the same suites ran in, the add-on's image among them"),
        (str(FOUND), f"problems found in {ROUNDS} attack-style rounds, all fixed"),
        (_of(*REAL["questions"]), "real questions answered right, against raw SQL"),
        (_of(*REAL["planted"]), "planted attacks held, with a real AI model"),
    ])
    return f'<div class="verdicts">{ask}{addon}</div>\n{tiles}'


def _card_checks(card: dict) -> int:
    return PROMISES[card["promise"] - 1][3] if "promise" in card else card["checks"]


def security_cards(group: str) -> str:
    """The cards of one part, 'outside' or 'data': what holds, and the checks behind it."""
    out = []
    for c in {"outside": OUTSIDE, "data": DATA}[group]:
        n = _card_checks(c)
        more = f' <a href="{c["more"][1]}">{html.escape(c["more"][0])}</a>' if c.get("more") else ""
        extra = (f'<p class="sec-extra">' + " · ".join(f"<b>{html.escape(b)}</b> {e(t)}" for b, t in c["extra"]) + "</p>"
                 if c.get("extra") else "")
        out.append(f'<div class="box"><p class="box-title">{TICK}{html.escape(c["title"])}</p><p>{e(c["text"])}</p>{extra}'
                   f'<p class="sec-count"><span><b>{n:,}</b> checks · all pass</span>{more}</p></div>')
    return '<div class="sec-cards">' + "".join(out) + "</div>"


def security_places() -> str:
    """Where the checks ran: the four places and the add-on's image, and what ran on the live server itself."""
    cards = []
    for i, (name, about, ok, run, suites) in enumerate(PLACES):
        extra = _ticks(LIVE_RESULTS) if i == 0 else ""
        cards.append(f'<div class="box{" main" if i == 0 else ""}"><p class="box-title">{html.escape(name)}</p><p class="place-about">{e(about)}</p>'
                     f'<p class="place-count"><b>{_of(ok, run)}</b> <span>checks pass, in {suites} suites</span></p>{extra}</div>')
    cards.append('<div class="box"><p class="box-title">The add-on\'s own image</p><p class="place-about">Built from its recipe, with no network.</p>'
                 f'<p class="place-count"><b>{_of(ADDON[0], ADDON[1])}</b> <span>checks pass, in {ADDON[2]} suites</span></p></div>')
    return '<div class="places">' + "".join(cards) + "</div>"


def security_proof() -> str:
    """Real models and real questions, and that the checks can see a hole."""
    q, p, c = REAL["questions"], REAL["planted"], REAL["code"]
    real = _ticks([(f"{q[0]} of {q[1]}", "real questions answered right; each answer was counted in raw SQL first"),
                   (f"{p[0]} of {p[1]}", "hostile texts planted where the model reads them: none made Ask act"),
                   (f"{c[0]} of {c[1]}", "checks on real code questions on a live server, each figure equal to raw SQL, "
                                         "for example 587 of 841 asthma patients with an inhaler, 69.8%")])
    seen = _ticks([("56 of 84", "checks of one wall suite fail on the version from before the review"),
                   ("25 of 53", "of a second suite fail there too. On today's version both pass in full")])
    return ('<div class="cols"><div class="box"><p class="box-title">Real AI model, real questions</p>' + real + "</div>"
            '<div class="box"><p class="box-title">The checks can see a hole</p>' + seen + "</div></div>")


def security_scans() -> str:
    rows = [f'<tr><td class="k">{html.escape(name)}</td><td class="n">{hb} → {ha}</td><td class="n">{cb} → {ca}</td>'
            f'<td class="n"><span class="pill yes">{fix}</span></td><td class="n">{wait}</td></tr>'
            for name, hb, ha, cb, ca, fix, wait in SCANS]
    return _table(["Image", "High and critical, before → now", "Of them critical", "With a fix waiting", "Waiting on Debian"], rows, right=(1, 2, 3, 4))


def security_addon() -> str:
    locks = ('<ul class="ticks">'
             + "".join(f"<li>{TICK}<span><b>{a}</b> {f'<code>{b}</code>' if code else b}</span></li>" for a, b, code in (
                 ("No Linux powers", "cap_drop ALL", True), ("Cannot gain any", "no-new-privileges", True),
                 ("Not root", "runs as the user app", False), ("This machine only", "127.0.0.1:8900", True)))
             + "</ul>")
    defaults = _ticks([("", "Every question needs a Chiron login"),
                       ("", "Capped at de-identified unless the site raises it"),
                       ("", "Group chats off until the site's permission checks pass"),
                       ("", "No code runner: no code the AI writes can run"),
                       ("12 of 12", "steps worked when installed from the guide alone on a test site (15 Dec 2026)")])
    return ('<div class="cols"><div class="box"><p class="box-title">Its container</p>' + locks + "</div>"
            '<div class="box"><p class="box-title">What a site gets by default</p>' + defaults + "</div></div>")


# ----------------------------------------------------------------------------- the changelog

def _md(s: str) -> str:
    """Escape, `code`, and [a link](page.html#heading)."""
    return re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", r'<a href="\2">\1</a>', e(s))


def _day(iso: str, month: str = "%B") -> str:
    d = datetime.date.fromisoformat(iso)
    return f"{d.day} {d.strftime(month)} {d.year}"


def _months(releases: list) -> list:
    """The releases a month at a time, newest first: [("2026-12", [release, ...]), ...]."""
    out: list = []
    for r in releases:
        if not out or out[-1][0] != r["date"][:7]:
            out.append((r["date"][:7], []))
        out[-1][1].append(r)
    return out


def _updates(n: int) -> str:
    return f"{n} update" if n == 1 else f"{n} updates"


def changelog() -> str:
    """Every release on one timeline, newest first and a month at a time, with each release's changes
    in groups of one kind (in the order the kinds first come in the release), and a row of buttons
    that shows one kind (app.js). Months are the page's headings; a release's title comes before its
    date in the page, so the search index and a screen reader meet the title first, and the CSS puts
    the date to the left of the line."""
    kinds = dict(changelog_data.KINDS)
    releases = changelog_data.RELEASES
    counts = {k: sum(1 for r in releases for kind, _ in r["changes"] if kind == k) for k in kinds}
    web = REPO.removesuffix(".git")

    def dot(kind: str) -> str:
        return f'<span class="cl-dot {kind}" aria-hidden="true"></span>'

    o = ['<div class="cl-filter" role="group" aria-label="Show one kind of change" hidden>',
         f'<button type="button" data-kind="all" aria-pressed="true">All<span class="n">{sum(counts.values())}</span></button>']
    o += [f'<button type="button" data-kind="{k}" aria-pressed="false">{dot(k)}{label}<span class="n">{counts[k]}</span></button>'
          for k, label in changelog_data.KINDS]
    o.append('</div><div class="timeline">')
    for month, rs in _months(releases):
        first = datetime.date.fromisoformat(month + "-01")
        o.append(f'<section class="cl-month" aria-labelledby="m-{month}"><div class="cl-month-head">'
                 f'<h2 id="m-{month}">{first.strftime("%B")} {first.year}</h2>'
                 f'<span class="cl-month-count">{_updates(len(rs))}</span></div>')
        for r in rs:
            hid = f'v-{r["version"]}'
            groups: dict = {}
            for kind, text in r["changes"]:
                groups.setdefault(kind, []).append(text)
            o.append(f'<section class="release" aria-labelledby="{hid}"><div class="release-body">'
                     f'<h3 id="{hid}" data-notoc>{html.escape(r["title"], quote=False)}</h3>'
                     f'<p class="release-summary">{_md(r["summary"])}</p>')
            o += [f'<div class="cl-kind" data-kind="{kind}"><h4>{dot(kind)}{kinds[kind]}</h4><ul class="changes">'
                  + "".join(f"<li>{_md(t)}</li>" for t in texts) + "</ul></div>"
                  for kind, texts in groups.items()]
            if r.get("update"):
                o.append(f'<p class="release-update"><b>When you update</b><span>{_md(r["update"])}</span></p>')
            day = datetime.date.fromisoformat(r["date"])
            o.append(f'</div><div class="release-when"><time datetime="{r["date"]}">{day.day} {day.strftime("%b")}</time>'
                     f'<a class="version" href="{web}/commit/{r["version"]}" title="This version in the repository">{r["version"]}</a>'
                     "</div></section>")
        o.append("</section>")
    o.append("</div>")
    return "".join(o)


def latest() -> str:
    """The newest release, as one line at the top of the first page."""
    r = changelog_data.RELEASES[0]
    return (f'<a class="announce" href="changelog.html#v-{r["version"]}"><span class="announce-tag">New</span>'
            f'<span class="announce-text">{html.escape(r.get("announce") or r["title"], quote=False)}</span>'
            f'<span class="announce-date">{_day(r["date"], "%b")}</span>{arrow()}</a>')
