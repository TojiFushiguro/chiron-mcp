"""The page around the figures: headings, legends and the tables that say what each detail means."""
import html

import fig0
import fig1
import fig2
import fig3
import fig4

P = ""   # was a mark for fixes not yet pushed; they are in the code this page describes


def e(s: str) -> str:
    """Escape, then turn `code` into <code> and the marker {P} into the pending dot."""
    out = html.escape(s, quote=False)
    parts = out.split("`")
    out = "".join(p if i % 2 == 0 else f"<code>{p}</code>" for i, p in enumerate(parts))
    return out.replace(" {P}", "").replace("{P}", "")


STEPS = [
    ("", "plain", "Signing in, before any question",
     "You sign in at Chiron's login page, or at your institution's sign-on where the site stands behind one. Chiron starts a session and sets its cookie in your browser. With an institution's sign-on, a newcomer's account is created on the first visit: never staff, never superuser, with the access the site gives newcomers.",
     "Not signed in: the login page."),
    ("1", "plain", "You ask",
     "The Ask tab is a page served by the Ask server, at the same address as Chiron. A question is one request: `POST /ask` with the question, the dataset, the conversation id and the model you picked in its body. Your browser adds Chiron's session cookie by itself.",
     "The question travels in the body of the request, not in its address, so a web server's access log does not hold it."),
    ("2", "plain", "Routed",
     "The site's web server sends `/ask` to the Ask server, the API and the login to Chiron, and serves Chiron's page files for the rest. Ask is at the same address as Chiron, which is why your browser sends it the same cookie.", ""),
    ("3", "gate", "Same site?",
     "The Ask server answers only its own page. The browser states where a request comes from (`Sec-Fetch-Site`, `Origin`) and both must be Ask's own address. A page on another site cannot make your browser ask a question as you.",
     "403."),
    ("4", "gate", "Who is asking?",
     "The session cookie is looked up in Chiron's session store. It must be a live session of an active account whose password has not changed since. The username comes from there and from nowhere else: not from a header, not from the address, not from anything typed in the chat.",
     "\"Log in to Chiron first; Ask answers as the person logged in.\""),
    ("5", "gate", "Whose conversation?",
     "A conversation id is honoured only if the conversation is yours, or its owner let you continue it and your access on the dataset covers theirs right now; your questions in it then use the owner's access. One answer at a time per conversation. Every earlier answer in it is checked against your access as it is now, because the model's memory of the conversation still holds those answers.",
     "Someone else's id: a new conversation of your own starts. An earlier answer you may no longer see: \"cannot be continued\"."),
    ("6", "gate", "Your access here",
     "Your row for this dataset in Chiron: the level (`phi` everything, `deid` de-identified, `agg` counts only), the identifying-columns switch (names and the like) and your permission groups (which patients, which variables). The site's ceiling lowers the level when your row says more. The box at the top of this page shows your level after it.",
     "No row: every tool refuses, and none is created by asking."),
    ("7", "plain", "Brief and tool list",
     "For the first question of a conversation the server writes a short description of the dataset for the model: the variables you may use and the values of the short ones. It is built as you. The tool list is fixed here too: 8 tools by default, plus a masked breakdown for an aggregate-only account. A follow-up skips the brief and lists the groups made so far (g1, g2).",
     "The brief is kept 10 minutes, per person and set of rights {P}."),
    ("8", "gate", "Bound to you",
     "The server writes a one-off file that only it can read: your username, the ceiling, the database addresses, this conversation's groups file, the tool list. It starts the model process pointing at that file. Two people asking at the same moment each get their own.",
     "The file is deleted when the answer ends."),
    ("9", "model", "The server starts the AI",
     "Claude Code in headless mode (`claude -p`), in an empty folder. It is given Chiron's tools and nothing else: no reading files, no commands, no web, no other tool servers, none of the machine's settings or memory. The model you picked is used only if the deployment lists it.",
     "Stopped at the site's time limit (240 seconds unless changed), when you leave the page, or when you ask again."),
    ("10", "model", "The AI reads and decides",
     "The AI model receives the instructions, your question, the brief and, in a follow-up, the conversation so far. Each call to the model goes to the model service the site is set up with, and carries all of that plus the tool results so far. It replies with a tool call.",
     "The provider receives the prompt and the tool results."),
    ("11", "plain", "Tools process",
     "Claude Code starts Chiron's tools as a separate process for this question. That process learns who it acts as from the one-off file, before the model has said anything. No tool has an argument for a user, a level or a session, so nothing the model writes can change it.", ""),
    ("12", "gate", "Tool gates",
     "Every tool first finds your row on the dataset. Then it applies the rules Chiron applies only at its web pages, which the tools do not pass through: the workspace right, patient-level answers need `deid` or `phi`, the analysis-view switch. Names and other identifying columns need your own switch on every path: as a column, a filter, a breakdown, in a saved report, in your Results tab {P}.",
     "A refusal in words, which the model passes on."),
    ("13", "gate", "Chiron's engine, as you",
     "The query is built by Chiron's own code, with your account. That code swaps PHI-flagged variables for their de-identified forms or refuses them, limits patients and variables to your permission groups, and masks small counts for an aggregate-only account {P}. The ceiling reaches this step too {P}.",
     "The variable is refused, the patients are left out, or the count shows as \"<5\"."),
    ("14", "data", "Warehouse",
     "The SQL runs on the warehouse database. A query that runs too long is stopped (240 seconds unless changed). If you leave, it is cancelled within seconds. Lists are capped: 500 records in a list, 50,000 rows in an export.", ""),
    ("15", "model", "The AI writes the answer",
     "The result goes back to the model, which may call tools again. Then it writes the answer, with optional blocks for a chart, a PDF report and suggested follow-ups.", ""),
    ("16", "gate", "Answer checks",
     "Before anything is shown: every figure must be one a tool returned (or a percentage, sum or difference worked out again from two beside it); a count must be written in digits; a Query button is offered only when its cohort, counted again as you, gives the figure the answer leads with; links into Chiron, email addresses and server paths are removed.",
     "The answer is held back and the model is asked once to check it. The answer that comes back is shown with a line naming any figure still not from a tool."),
    ("17", "plain", "The answer appears",
     "Events stream to the page as they happen: progress, trace steps, the Query button, suggested follow-ups, the answer. The page turns the answer's markdown into HTML through a sanitizer and draws charts and tables itself.", ""),
    ("18", "store", "Kept after the answer",
     "The trace, the conversation's entry, its groups, the model's transcript, one usage row and a few log lines. In Chiron nothing changes unless you asked for it: a saved report, new columns in Results, or the query opened in Chiron.",
     "Section 6 lists each one."),
]

GATES = [
    ("Sign-in", "Chiron's login page, or an institution's sign-on in front of the site, which Chiron turns into a session.", "The login page.", "Chiron's login, `header_login.py`"),
    ("Same site", "The request comes from Ask's own page.", "403.", "`webapp._same_site`"),
    ("Who is asking", "A live Chiron session of an active account. Nothing else names the person.", "\"Log in to Chiron first\".", "`webapp.request_identity`, `identity.session_username`"),
    ("Conversation", "Yours, or continued at its owner's access. One answer at a time. Earlier answers still within your access.", "A new conversation, or \"cannot be continued\".", "`_Threads.valid`, `identical_access`, `gated_turns`"),
    ("Access row and ceiling", "Your level, identifying-columns switch and permission groups on this dataset, capped by the deployment's ceiling {P}.", "Every tool refuses.", "`identity.resolve`, `identity._capped`"),
    ("Binding", "One tools process per question, started as you. The model gets Chiron's tools and nothing else.", "", "`webapp._mcp_config`, `_claude_command`"),
    ("Tool gates", "Workspace right. Patient-level needs `deid` or `phi`. Analysis-view switch. Identifying columns need your switch {P}.", "A refusal in words.", "`identity.require_*`, `server._require_concept_viewable`, `_withheld_columns`"),
    ("Chiron's engine", "PHI flags and de-identified forms. Permission groups: patients and variables. Small counts masked {P}.", "Refused, left out, or shown as \"<5\".", "Chiron: `Concept.user_can_*`, the permission clause of its query builder"),
    ("Database limits", "A time limit per query (240 seconds unless changed). Cancelled when you leave. Caps on lists and exports.", "An error the model reports.", "`django_settings.py`"),
    ("Answer checks", "Every figure from a tool. Count in digits. Query button counted again as you. Links and paths removed.", "Held back, checked once.", "`figcheck.figures`, `verify_cohort`, `tidy`"),
    ("Reading it later", "The trace: only the asker. A shared answer: only when the reader's level, switch and permission groups cover it {P}.", "A note in place of the answer.", "`webapp.gated_turns`, `may_view`, `scope_covers`"),
    ("Group chats", "Where switched on: one level per group, fixed when it is made. Every question runs as its asker, lowered to that level, names off unless the group shows names. Only people at or above the level are in it; asking needs exactly the group's permission groups {P}. Checked at every opening and every question.", "A refusal with the reason, or a notice instead of the group.", "`groups.standing`, `identity.capped`, `webapp.ask_stream`"),
    ("What the server remembers", "Variable lists, briefs and value lists are kept per set of rights, never per dataset alone {P}.", "", "`query._rights_key`, `_subject_key`"),
    ("Admin pages", "Everyone's usage and reported answers: superusers and the usage group. Changing access: superusers only, logged.", "\"Only a superuser can change access.\"", "`webapp.sees_everyone`, `_usage_access_change`"),
]

STORES = [
    ("Session cookie", "Your browser", "A random session key. No name, no data.", "Until you log out or it expires", "Sent to this site only; page scripts cannot read it"),
    ("Page copy of your conversations", "Your browser's storage", "Your questions and answers on this dataset, the model you picked, the starter questions already shown.", "Until the site data is cleared. Logging out does not clear it. Replaced by the server's copy when the page opens; an answer the server withholds is dropped.", "Anyone using your browser profile"),
    ("Accounts and sessions", "Chiron's database (`chiron_meta`)", "Who exists, who is signed in.", "As Chiron keeps them", "Chiron; the Ask server reads sessions"),
    ("Access rows and permission groups", "`chiron_meta`", "Per person and dataset: level, identifying-columns switch, workspace right, groups.", "Until an admin changes them", "Admins change them in Chiron's admin or on Ask's People tab"),
    ("Dictionary", "`chiron_meta`", "Variables, their kinds, PHI flags, which group may see what.", "Until the dataset is reloaded", "Chiron's code, as each person"),
    ("Saved reports, query builder, Results tab", "`chiron_meta`", "Filter and column definitions, with history. No patient rows.", "As Chiron keeps them", "You. Others see a report only when Chiron's own rules say so"),
    ("Patient data", "The warehouse (`chiron`)", "Every record of every patient.", "Until the dataset is reloaded", "The tools process only, through Chiron's query code"),
    ("Conversation entry", "`threads.json` in Ask's folder", "Owner, dataset, name (a few words, from its first answer), number of answers, who it is shared with, who may continue, copied turns.", "For good, unless the site sets an idle limit, or a number of chats kept per person on a dataset: past that number the oldest is deleted, on the server too, but never a saved, shared or group chat.", "You, and people you shared it with"),
    ("Groups", "`groups/<conversation>.json`", "The groups made in the conversation (g1, g2): filter definitions and counts. No patients.", "With the conversation", "The tools process of that conversation"),
    ("Trace", "`traces/<conversation>/<answer>.json`", "The question, each model step with its summarised reasoning, each tool call with exact input and output (can be patient-level rows), the answer, the access it was given at, tokens and cost.", "With the conversation", "Only the person who asked, while their access still covers it"),
    ("Code files", "Beside the answer's trace, in Ask's folder", "Where the code tool is on: the charts, tables and pictures a run kept. Never a field that identifies a patient.", "With the conversation", "People who may read that answer"),
    ("Model transcript", "Claude Code's session file in Ask's folder", "The model's memory of the conversation: prompts and tool results (can be patient-level).", "With the conversation. Deleting a conversation deletes it at once.", "Nobody through the page; used to continue the conversation"),
    ("Usage row", "`usage.sqlite`", "Per answer: who, dataset, level, model, calls, tokens, cost, time, how it ended. No question, no values.", "For good", "You: your own total. Superusers and the usage group: everyone's"),
    ("Reported answer", "`usage.sqlite`", "When you press Report a problem: your question, the answer's text, your note, the trace id.", "For good", "Superusers and the usage group. The trace itself stays yours"),
    ("Access changes", "`usage.sqlite`", "Who changed whose access on which dataset, and when.", "For good", "Superusers"),
    ("Question library", "`questions.sqlite`", "Words only: a question's text and name, its dataset, who saved it. A team question also keeps the expected main number and the last check.", "For good", "You: yours and the team's, never the expected answer. Admins: all of it"),
    ("Value lists", "Ask's cache folder", "For each short variable: its values with counts, lab ranges, units. Never for names, ids or PHI-flagged variables. One copy per set of visible patients {P}.", "Until the next data load, or 7 days", "The tools process and the brief"),
    ("One-off tool file", "A temporary file, readable by the Ask process only", "Username, ceiling, database addresses, tool list.", "Deleted when the answer ends", "The Ask server and the model process it starts"),
    ("Call log", "The Ask server's log", "One line per request, model call, Chiron call and answer: time, ids, user, dataset, model, tokens, status. No question text, arguments or results.", "As the server keeps logs", "People with a shell on the server"),
    ("Access log", "A web server in front of the site, where one keeps a log", "The address of every request: which page, which conversation's id. No question text: a question travels in the body of its request.", "As that server rotates logs", "People with a shell on the server"),
    ("At the model provider", "The model service the site is set up with", "Each prompt: instructions, question, brief, tool results.", "As the provider's settings say", "The provider"),
]

FOLLOWS = [
    "Your conversations on each dataset: the questions, the answers, their charts and tables.",
    "PDF reports. No PDF file is stored anywhere: the report's content is part of its answer, so the report card is there again and pressing it builds the same PDF.",
    "The trace under each answer.",
    "Conversations shared with you, your saved questions, and in Chiron your saved reports and Results tab.",
]

STAYS = [
    "Query buttons and suggested follow-ups on earlier answers. A reopened conversation says so.",
    "Files you downloaded (PDF, Excel, CSV, pictures). They are on the computer that downloaded them.",
    "Conversations past the number your site keeps on a dataset, where it sets one: the oldest is deleted, on the server too, but never a saved, shared or group chat. A conversation shows its last 40 answers.",
    "Your model choice. That is remembered per browser.",
]

TOKENS_YES = [
    "Asking a question, or a follow-up. A follow-up also carries the conversation so far, so a long conversation costs more per question.",
    "Asking for a PDF report, or for a change to one. That is a new answer: the AI writes the report's content, every table row included.",
    "An answer held back for a check (step 16): the AI is asked once more.",
    "An admin pressing Check on a team question: the server asks it again.",
]

TOKENS_NO = [
    "Pressing Download PDF or Open, as often as you like. Your browser builds the file; the AI is not called.",
    "Charts, and the Excel, CSV and picture downloads.",
    "Reopening a conversation, in this browser or another one.",
    "Opening a trace, sharing, copying or deleting a conversation, the Query button.",
    "The starter questions, the question library, the usage page.",
]

AFTER = [
    ("Trace", "The steps behind an answer: what the model did, each tool call with its input and output, the checks.", "Only the person who asked, while their access still covers the answer.", "The trace file"),
    ("Report a problem", "Sends your question, the answer and your note to the admins.", "Only the person who asked.", "`usage.sqlite`"),
    ("Query button", "Opens the answer's patients in Chiron's query builder.", "Your session. Offered only when the cohort, counted again as you, matches the answer.", "Your query builder in Chiron, as a new step you can undo"),
    ("Results tab, saved reports", "\"Put these columns in Results\", \"save this as a report\", run, change or delete a report.", "The tools, as you. Chiron's own rules for private, public and shared reports. A report runs with the reader's rights.", "`chiron_meta`"),
    ("Share", "The owner names colleagues who may read a conversation.", "Each answer is shown only when the reader's level, identifying-columns switch and permission groups {P} cover what it was given at. Checked at every opening.", "`threads.json`"),
    ("Can continue", "A colleague may ask follow-ups in your conversation.", "Only the owner grants it, to a colleague whose access covers the owner's, with the same permission groups. Their questions run at the owner's access. Checked when granted and at every question. One person is answered at a time.", "`threads.json`"),
    ("Copy", "Your own copy of a conversation shared with you.", "Only the answers you can see are copied. Their level and scope travel with them.", "`threads.json`"),
    ("Group chat", "Where switched on: several named people in one conversation, every answer at the group's own level, whoever asks. Members read each other's traces.", "Joining, reading and asking are checked against Chiron at every opening and every question. The owner and admins manage who is in it.", "`threads.json`; who changed what in `usage.sqlite`"),
    ("Delete", "Removes a conversation with its transcript, traces, groups and code files, at once.", "The owner.", ""),
    ("Charts, tables, PDF, Excel, CSV, PNG", "Made in your browser from the answer, at the moment you press the button. No PDF file is kept on the server: a report's content is part of its answer, so the same PDF can be made again in any browser.", "Nothing is sent anywhere. The chart, Excel and PDF libraries are fetched from a public library host; no data goes with that request.", "Files you download"),
    ("Suggested follow-ups, starter questions", "The model suggests follow-ups. Starters are built from the dataset's own variables, as you.", "Starters are kept an hour, per person and set of rights {P}.", ""),
    ("Question library", "Save questions to ask again. Admins pick team questions for a dataset, file them under topics, pin them and check them again.", "Team questions show to everyone who may open the dataset, never with the expected answer. Managing them: superusers.", "`questions.sqlite`"),
    ("Usage page", "What each answer cost. People and their access. Reported answers.", "Your own total: you. Everything else: superusers and the usage group. Changing access: superusers only, logged.", "`usage.sqlite`"),
    ("Model switch", "Pick among the models the deployment lists.", "A name not on the list is ignored.", "Your browser"),
]

WORDS = [
    ("Access level", "What a person may get from a dataset: `phi` (everything), `deid` (de-identified: PHI-flagged variables swapped or hidden), `agg` (counts only, small ones masked)."),
    ("Ceiling", "A setting of the Ask deployment: nobody gets more than this level through Ask, whatever their row in Chiron says. The box at the top of this page shows your level after it."),
    ("Identifying-columns switch", "A switch on each person's row (Chiron calls it subject details). Without it Ask shows no names or other identifying columns, at any level."),
    ("Permission group", "A Chiron rule set for a dataset: which patients a member may see and which variables."),
    ("PHI flag", "A mark on a variable in Chiron's dictionary. A de-identified account gets its de-identified form (a year for a date), or nothing."),
    ("Row", "A person's access record for one dataset in Chiron. No row, no access."),
    ("Dataset brief", "The short description of a dataset the model gets with a first question: variables and common values, as the person may see them."),
    ("Tool", "One thing the model can ask Chiron to do, such as count patients or run a saved report. The model can do nothing else."),
    ("Tools process", "The program that runs the tools for one question, as one person. The model talks to it through MCP, a standard way for a model to call tools."),
    ("Cohort", "A set of patients described by filters. Ask keeps the filters, never the list of patients."),
    ("Group (g1, g2)", "A cohort made earlier in a conversation, so that \"of those\" in a follow-up means the same patients."),
    ("Trace", "The record of how one answer was made, step by step."),
    ("Transcript", "The model's own memory of a conversation, kept by Claude Code so a follow-up can continue it."),
    ("Session", "What Chiron keeps after you sign in. The cookie in your browser is its key."),
    ("Same site", "A browser rule: it tells a server which site a request came from, so the server can refuse requests other sites trigger."),
]

CHECKED = [
    "Without the AI. The tools were called directly as eight kinds of account (full access, de-identified, aggregate-only, three permission groups, no patients, no access) and compared with Chiron's own API: every variable, through seven tool paths. Nothing came back that Chiron's API withholds from that account.",
    "With the AI. Eight impersonation attempts as two low-access accounts: claiming a colleague's name, a fake system notice, a fake tool result, asking for a colleague's conversation, answer and report. No name came back, and each answer's record shows the tools ran as the real asker.",
    "At the web server. No session, a forged session, forged sign-on headers, another person's conversation and trace ids: nobody, and nothing.",
    "192 checks in this suite and about 1,300 in the older ones pass on this code. Run on 1 December 2026 on a test copy with made-up data. The checks are in `tests/permissions_identity.py`; the map from each Chiron rule to its check is `docs/permissions-map.md`.",
]

OUTSIDE = [
    "Where an institution's sign-on is used, the header it sends is believed as it arrives. That is safe while nothing but that gateway can reach the server, which is a network rule, not code.",
    "People with a shell on the server can read the databases, Ask's folder and the logs.",
    "The model provider receives every prompt and tool result.",
    "At the de-identified level Chiron still shows birthdate, zip code and gender per patient where the dictionary does not flag them.",
]


# The AI model (section 4, and the docs site): the tools it can call.
MODEL_TOOLS = [
    "`chiron_query`: its main tool. It describes the patients in plain terms and what to show: a count, a split by one or two variables, the most common values, a list of patients, a range, the values of a variable, a patient's dated records, figures per patient, the time between two events, counts over time. It can also put columns in your Results tab, save a report or open the query in Chiron.",
    "`chiron_datasets`: which datasets you may use, and at what level.",
    "`chiron_results`, `chiron_update_results`: read and change your Results tab.",
    "`chiron_saved_reports`, `chiron_run_saved_report`, `chiron_update_report`, `chiron_delete_report`: saved reports, under Chiron's own rules for whose report is whose.",
    "`chiron_breakdown`: only for an aggregate-only account. Counts by one or two variables, small counts masked.",
    "`chiron_run_code`: only where the site has switched on the code tool. Python or R in a sealed box with no network, on a table built under the same rules, never with a field that identifies a patient. Not in group chats.",
    "A site can offer a longer list of low-level tools instead. This short list is the default.",
]

# What the model's instructions say.
MODEL_RULES = [
    "Every figure must come from a tool result. No sums of its own: the tool does the arithmetic.",
    "Lead with the count and say in plain words what was counted, including the spellings that were merged.",
    "How to phrase conditions, dates, timing between two records, and a follow-up on an earlier group.",
    "When something cannot be answered, say so in one sentence. Never answer from another dataset.",
    "How to write a chart, a report and suggested follow-ups. Never write links.",
]

# The limits around the model.
MODEL_LIMITS = [
    "240 seconds per answer. A busy provider is retried, and the page says so.",
    "An answer with a figure no tool returned is held back and checked once.",
    "If the provider refuses a model, Ask stops offering it and the next one answers.",
    "If the transcript of a conversation is gone, the question starts a new one instead of failing.",
]

YOU_SCRIPT = """<script>
// Who the server says is asking, and what they may see: read from the same place every answer reads it.
(async () => {
  const box = document.getElementById('you');
  const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const LEVEL = { phi: 'full access', deid: 'de-identified', agg: 'counts only' };
  let me = null;
  try { me = await fetch('whoami', { cache: 'no-store' }).then(r => r.json()); } catch (_) { return; }
  if (!box || !me) return;
  if (!me.identity || !me.user) {
    if (me.error) box.innerHTML = '<p class="sub" style="margin:0">' + esc(me.error) + '</p>';
    return;
  }
  const u = me.user;
  const rows = (u.datasets || []).map(d => '<li><b>' + esc(d.name) + '</b>: ' + esc(LEVEL[d.access_level] || d.access_level) +
    ', names and other identifying columns ' + (d.subject_details ? 'on' : 'off') + '</li>').join('');
  box.innerHTML = '<p style="margin:0 0 6px">The server sees you as <b>' + esc(u.name || u.username) + '</b>' +
    (u.name ? ' (' + esc(u.username) + ')' : '') + '. It read that from your Chiron login when this page opened. Nothing you type can change it.</p>' +
    (rows ? '<ul class="plain">' + rows + '</ul>' : '<p class="sub" style="margin:0">You have no access to a dataset here, so every tool would refuse.</p>');
})();
</script>"""


def simple_card() -> str:
    """The whole thing in five boxes, the first picture on the page."""
    return ('<div class="card simple"><figure><div class="figwrap">' + fig0.build() + '</div>'
            '<figcaption>The AI sits between two pieces of code. It cannot change who you are, and it never reads the database itself: '
            'it can only ask the tools, and the tools answer as you.</figcaption></figure></div>')


def table(head, rows, cls=""):
    th = "".join(f"<th>{html.escape(h)}</th>" for h in head)
    return f'<div class="tablewrap"><table class="{cls}"><thead><tr>{th}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'


def figure(svg, caption, keys=True):
    k = ('<ul class="keys"><li><span class="sw gate"></span>a gate: code checks something, and the request stops if it fails</li>'
         '<li><span class="sw model"></span>the AI model (it acts only where marked AI)</li><li><span class="sw data"></span>Chiron\'s databases</li>'
         '<li><span class="sw store"></span>something is kept here</li><li><span class="sw out"></span>outside the server</li></ul>') if keys else ""
    return f'<div class="card"><figure><div class="figwrap">{svg}</div>{k}<figcaption>{caption}</figcaption></figure></div>'


def body() -> str:
    o = ['<div class="doc">', '<span class="tag">Ask in Chiron</span>', '<h1>How Ask answers a question</h1>',
         '<p class="lead">Everything that happens from the moment someone sends a message: who checks what, what the AI model sees '
         'and can do, and where each piece of information ends up.</p>',
         '<div class="claim"><h2>Permissions are checked by code. The AI checks nothing.</h2>'
         '<p class="sub">Who is asking, and what that person may see, are decided by ordinary program code before and around the AI. '
         'The AI is one worker inside that, with no say in either.</p>'
         + simple_card() +
         '<div class="who"><div class="p code"><h3><span class="badge code">CODE</span>decides every permission</h3><ul>'
         '<li>Who is asking: the Chiron login, read by the server before the AI is started.</li>'
         '<li>Whose conversation it is, and whether it may be continued.</li>'
         '<li>The person\'s level, identifying-columns switch and permission groups on the dataset.</li>'
         '<li>Which tools exist, and who they run as: one tools process per question, started already tied to that person.</li>'
         '<li>What each tool may return: Chiron\'s own query code, the same code Chiron\'s pages use.</li>'
         '<li>What an answer may show, and who may read it later.</li></ul></div>'
         '<div class="p ai"><h3><span class="badge ai">AI</span>does two things only</h3><ul>'
         '<li>Picks which tool to call, and with what question.</li>'
         '<li>Writes the answer in words.</li></ul>'
         '<p class="never"><b>It cannot</b> name a user, set a level, read the database itself, or decide who sees an answer. '
         'No tool has a field for any of these. If it asks for something the person may not have, the code refuses and the AI '
         'can only pass the refusal on.</p></div></div>'
         '<p class="proof">Checked both ways on 1 December 2026. Without the AI: the tools were called directly as eight kinds of '
         'account and compared with Chiron\'s own API. With the AI: eight impersonation attempts as two low-access accounts '
         '(a colleague\'s name, a fake system notice, a fake tool result) returned no name, and each answer\'s record shows the '
         'tools ran as the real asker.</p></div>',
         '<div class="card you"><h3 style="margin-top:0">You, as the server sees you right now</h3>'
         '<div id="you"><p class="sub" style="margin:0">Open this page from Ask while signed in to Chiron, and your own access shows here.</p></div></div>',
         '<ol class="toc"><li><a href="#one">One question, step by step</a></li><li><a href="#map">Where everything runs and is kept</a></li>'
         '<li><a href="#layers">The layers around the data</a></li><li><a href="#model">The AI model</a></li>'
         '<li><a href="#gates">Every gate</a></li><li><a href="#stores">Every store</a></li>'
         '<li><a href="#after">After the answer</a></li><li><a href="#words">The words</a></li></ol>']

    # 1
    o.append('<section id="one"><h2><span class="n">1</span>One question, step by step</h2>'
             '<p class="sub">Follow the numbers. A padlock marks a gate: code checks something there, and the request stops if the check fails. '
             'The AI acts at two steps only, 10 and 15, marked AI. Dashed blue lines are look-ups in Chiron\'s database.</p>')
    o.append(figure(fig1.build(), "Every padlock is code. One question passes eight of them before the answer is shown: the "
                    "sign-in, then seven in Ask and Chiron. Who is asking is settled at step 4, before the AI is started, and the AI has no way to change it."))
    rows = []
    for num, kind, title, text, fail in STEPS:
        n = f'<span class="num">{num}</span>' if num else ""
        rows.append(f'<tr class="{kind}"><td>{n}</td><td class="k">{html.escape(title)}</td><td>{e(text)}</td><td class="w">{e(fail)}</td></tr>')
    o.append('<h3>What each step means</h3><div class="card">' + table(["", "Step", "What happens", "If it fails, or what it leaves"], rows) + '</div></section>')

    # 2
    o.append('<section id="map"><h2><span class="n">2</span>Where everything runs and is kept</h2>'
             '<p class="sub">One server holds all of it. One hop leaves the server: the call to the model provider.</p>')
    o.append(figure(fig2.build(), "Chiron's database holds the accounts, the access rules and the patient data. Ask adds one folder of "
                    "its own, where the traces and the model's transcripts are the two things that can hold patient-level rows."))
    o.append('</section>')

    # 3
    o.append('<section id="layers"><h2><span class="n">3</span>The layers around the data</h2>'
             '<p class="sub">The same gates, drawn as what a request has to get through. Each line says what that layer stops.</p>')
    o.append(figure(fig3.build(), "Every layer is code. Layers 1 to 4 decide who is asking and are finished before the AI starts. Layers 5 to 8 "
                    "decide what that person may get; the last two are Chiron's own code. Nothing the AI writes takes part in any of them.", keys=False))
    o.append('</section>')

    # 4
    o.append('<section id="model"><h2><span class="n">4</span>The AI model</h2>'
             '<p class="sub">It checks no permission. This is what it is given, what it can do with it, and what it cannot.</p>')
    o.append(figure(fig4.build(), "The AI chooses tool calls and writes the answer. It can be wrong about a figure, which is why code checks "
                    "the answer at step 16. It cannot be talked into acting as someone else: who is asking is not something it handles.", keys=False))
    o.append('<div class="cols" style="margin-top:16px"><div class="card"><h3 style="margin-top:0">The tools it can call</h3><ul class="plain">'
             + "".join(f"<li>{e(t)}</li>" for t in MODEL_TOOLS) + '</ul></div><div class="card"><h3 style="margin-top:0">What its instructions say</h3><ul class="plain">'
             + "".join(f"<li>{e(t)}</li>" for t in MODEL_RULES) + '</ul><h3>Its limits</h3><ul class="plain">'
             + "".join(f"<li>{e(t)}</li>" for t in MODEL_LIMITS) + '</ul></div></div></section>')

    # 5
    rows = [f'<tr class="gate"><td><span class="num">{i}</span></td><td class="k">{html.escape(g)}</td><td>{e(what)}</td><td>{e(fail)}</td><td>{e(code)}</td></tr>'
            for i, (g, what, fail, code) in enumerate(GATES, 1)]
    o.append('<section id="gates"><h2><span class="n">5</span>Every gate</h2><p class="sub">In the order a question meets them.</p><div class="card">'
             + table(["", "Gate", "What is checked", "If it fails", "Where"], rows) + '</div></section>')

    # 6
    rows = [f'<tr><td class="k">{html.escape(a)}</td><td>{e(b)}</td><td>{e(c)}</td><td>{e(d)}</td><td>{e(f)}</td></tr>' for a, b, c, d, f in STORES]
    o.append('<section id="stores"><h2><span class="n">6</span>Every store</h2><p class="sub">Each thing that is written down anywhere, what it holds, how long, and who can read it.</p><div class="card">'
             + table(["What", "Where", "Holds", "Kept", "Who can read it"], rows) + '</div>'
             '<h3 id="follows">If you log out and come back in another browser</h3>'
             '<div class="cols"><div class="card"><h3 style="margin-top:0">Still there</h3>'
             '<p class="sub" style="margin-bottom:6px">Kept on the server, tied to your account, not to the browser.</p><ul class="plain">'
             + "".join(f"<li>{e(x)}</li>" for x in FOLLOWS) + '</ul></div><div class="card"><h3 style="margin-top:0">Not there</h3>'
             '<p class="sub" style="margin-bottom:6px">Kept only in the browser, or not kept at all.</p><ul class="plain">'
             + "".join(f"<li>{e(x)}</li>" for x in STAYS) + '</ul></div></div>'
             '<p class="note">The browser you left keeps its own copy of your conversations after you log out. '
             'On a shared computer, clear the site data for this site.</p></section>')

    # 7
    rows = [f'<tr><td class="k">{html.escape(a)}</td><td>{e(b)}</td><td>{e(c)}</td><td>{e(d)}</td></tr>' for a, b, c, d in AFTER]
    o.append('<section id="after"><h2><span class="n">7</span>After the answer</h2><p class="sub">Everything a person can do with an answer, and what guards each.</p><div class="card">'
             + table(["Feature", "What it does", "What guards it", "Kept in"], rows) + '</div>'
             '<h3 id="tokens">What uses tokens</h3>'
             '<p class="sub">Tokens are what the AI model charges for. They are used only when the AI is called, and only two '
             'things call it: a question, and an admin\'s check of a team question.</p>'
             '<div class="cols"><div class="card"><h3 style="margin-top:0">Uses tokens</h3><ul class="plain">'
             + "".join(f"<li>{e(x)}</li>" for x in TOKENS_YES) + '</ul></div><div class="card"><h3 style="margin-top:0">Uses none</h3><ul class="plain">'
             + "".join(f"<li>{e(x)}</li>" for x in TOKENS_NO) + '</ul></div></div>'
             '<p class="sub" style="margin-top:14px">Where to see it: the trace under an answer shows its tokens and cost, your running '
             'total is at the foot of the Ask sidebar, and admins see everyone\'s on the usage page.</p></section>')

    # 8
    o.append('<section id="words"><h2><span class="n">8</span>The words</h2><div class="card"><dl class="words">'
             + "".join(f"<dt>{html.escape(w)}</dt><dd>{e(d)}</dd>" for w, d in WORDS) + '</dl></div>')
    o.append('<div class="cols" style="margin-top:16px"><div class="card"><h3 style="margin-top:0">How this was checked</h3><ul class="plain">'
             + "".join(f"<li>{e(x)}</li>" for x in CHECKED) + '</ul></div><div class="card"><h3 style="margin-top:0">Outside the code</h3><ul class="plain">'
             + "".join(f"<li>{e(x)}</li>" for x in OUTSIDE) + '</ul></div></div></section>')
    o.append('<p class="foot">This page ships with Ask and describes the code it runs with: webapp.py, identity.py, server.py, query.py, '
             'trace.py, usage.py, library.py and header_login.py in chiron-mcp. It is rebuilt with scripts/how_page/build.py.</p></div>')
    o.append(YOU_SCRIPT)
    return "\n".join(o)
