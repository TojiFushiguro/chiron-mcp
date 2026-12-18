"""Figure 1: one question, step by step, across six lanes."""
from svgkit import Node, across, down, esc, path, svg, _label

W = 1200
LANE_W, GAP, X0 = 190, 8, 10
NODE_W = 176
LANES = [
    ("Your browser", "Chiron's page, on the Ask tab"),
    ("The edge", "sign-on, web server"),
    ("Ask server", "one process, serves everyone"),
    ("The AI model", "picks a tool, writes the answer"),
    ("Chiron tools", "one process per question"),
    ("Chiron and the data", "accounts, access, patients"),
]


def lane_x(i: int) -> float:
    return X0 + i * (LANE_W + GAP)


def N(lane, title, body=(), kind="plain", num=None, no=None, tag=None):
    n = Node(title, body, kind=kind, w=NODE_W, num=num, no=no, tag=tag)
    n.lane = lane
    n.x = lane_x(lane) + (LANE_W - NODE_W) / 2
    return n


def build() -> str:
    a0 = N(0, "You open Chiron", ["Any page of this Chiron site."])
    b0 = N(1, "Sign-on", ["Chiron's own login page, or your institution's sign-on standing in front of the site."], kind="gate", tag="gate")
    c0 = N(5, "Chiron signs you in", ["Starts a session and sets its cookie in your browser. With an institution's sign-on, a newcomer's account is made here: never staff."])

    s1 = N(0, "You ask", ["POST /ask: the question, the dataset, the conversation, the model picked, in its body. The browser adds Chiron's session cookie."], num=1)
    s2 = N(1, "Routed", ["The site's web server passes /ask to the Ask server. Ask is at the same address as Chiron, so the browser sends it the same cookie."], num=2)
    s3 = N(2, "Same site?", ["Only Ask's own page may call: the browser's Sec-Fetch-Site and Origin say where a request comes from."], kind="gate", num=3, tag="gate", no="403 for any other site")
    s4 = N(2, "Who is asking?", ["Only the session cookie says. No header, no address field, nothing typed in the chat."], kind="gate", num=4, tag="gate", no="\"Log in to Chiron first\"")
    k4 = N(5, "Sessions", ["A live session of an active account? Password unchanged since?"], kind="data")
    s5 = N(2, "Whose conversation?", ["Yours, or one you may continue (at its owner's access). One answer at a time. Earlier answers are checked against your access now."], kind="gate", num=5, tag="gate", no="a new conversation starts, or \"cannot be continued\"")
    s6 = N(2, "Your access here", ["Level: phi, deid or agg, never above the ceiling this site sets. Identifying-columns switch. Permission groups."], kind="gate", num=6, tag="gate", no="no row: every tool refuses")
    k6 = N(5, "Your row on this dataset", ["Level, switches and permission groups. Set by an admin, never by asking."], kind="data")
    s7 = N(2, "Brief and tool list", ["First question: a short description of the dataset, built as you. A short list of tools, with one more for an aggregate-only account."], num=7)
    k7 = N(5, "Dictionary", ["Variables, their kinds, PHI flags, common values."], kind="data")
    s8 = N(2, "Bound to you", ["A one-off file only the server reads: your username, the ceiling, the tool list. Deleted after the answer."], kind="gate", num=8, tag="gate")
    s9 = N(3, "The server starts the AI", ["claude -p, in an empty folder. Chiron's tools only: no files, shell or web, no other servers, no settings. Stopped at the site's time limit."], kind="model", num=9)
    s10 = N(3, "Reads and decides", ["Gets the instructions, your question, the brief and, in a follow-up, the conversation so far. Replies with a tool call."], kind="model", num=10, tag="ai")
    s11 = N(4, "Tools process", ["Started for this question, already bound to your username. No tool takes a user, a level or a session."], num=11)
    pv = N(3, "Model provider", ["The model service this site is set up with. Each model call carries the prompt and the tool results so far."], kind="out")
    s12 = N(4, "Tool gates", ["Your row (never created here). Workspace right. Patient-level needs deid or phi. Names need your own switch."], kind="gate", num=12, tag="gate", no="a refusal in words")
    k12 = N(5, "Your row, read again", ["By the tools themselves, at every call."], kind="data")
    s13 = N(4, "Chiron's engine, as you", ["PHI-flagged variables: de-identified form or refused. Permission groups: which patients, which variables. Small counts masked."], kind="gate", num=13, tag="gate")
    k13 = N(5, "Dictionary and groups", ["What Chiron's own code decides from."], kind="data")
    s14 = N(5, "Warehouse", ["Postgres. A slow query is stopped, and one you walked away from is cancelled. Lists and exports are capped."], kind="data", num=14)
    s15 = N(3, "Writes the answer", ["May call tools again first. Then text, with optional chart, report and follow-up blocks."], kind="model", num=15, tag="ai")
    s16 = N(2, "Answer checks", ["Lead figure came from a tool? Count in digits? Query button counted again as you. Links, emails, server paths removed."], kind="gate", num=16, tag="gate", no="held back; the model is asked once to check")
    s17 = N(0, "The answer appears", ["Streamed as it happens: progress, trace steps, Query button, follow-ups, answer. Markdown passes a sanitizer. Charts and tables are drawn in the page."], num=17)
    s18 = Node("Kept after the answer", kind="store", w=lane_x(5) + LANE_W - lane_x(2) - (LANE_W - NODE_W), num=18, cols=[
        ("Ask's own folder", ["Trace: every step, with tool inputs and outputs", "Conversation registry", "Groups (g1, g2): filters, no patients", "The model's transcript"]),
        ("Usage and logs", ["One usage row: who, dataset, model, tokens, cost, time", "Call-log lines: no question text, no values"]),
        ("In Chiron", ["Nothing, unless you asked for it: a saved report, your Results tab, the query builder"]),
        ("In your browser", ["A copy of your conversations on this dataset"]),
    ])
    s18.x = lane_x(2) + (LANE_W - NODE_W) / 2

    rows = [[a0, b0, c0], [s1], [s2], [s3], [s4, k4], [s5], [s6, k6], [s7, k7], [s8], [s9], [s10, s11],
            [pv, s12, k12], [s13, k13], [s14], [s15], [s16], [s17, s18]]
    HEAD = 62
    y = HEAD + 34
    band_y = {}
    ROW_GAP = 34
    labelled = {1, 2, 8, 12, 13, 14, 15}   # rows whose outgoing arrow turns a corner and carries a label
    for i, row in enumerate(rows):
        if i == 0:
            band_y["before"] = y - 12
        if i == 1:
            y += 20
            band_y["one"] = y - 12
            y += 4
        h = max(n.h for n in row)
        for n in row:
            n.y = y
        last_gap = ROW_GAP if i in labelled else 30 if i in (0, 10) else 22
        y += h + last_gap
    height = y - last_gap + 16

    o = []
    # lanes
    for i, (title, sub) in enumerate(LANES):
        x = lane_x(i)
        o.append(f'<rect class="lane" x="{x}" y="0" width="{LANE_W}" height="{height:.0f}" rx="10"/>')
        o.append(f'<text class="lt" x="{x + LANE_W / 2}" y="26" text-anchor="middle">{esc(title)}</text>')
        o.append(f'<text class="ls" x="{x + LANE_W / 2}" y="43" text-anchor="middle">{esc(sub)}</text>')
    # bands
    for key, text in (("before", "BEFORE THE FIRST QUESTION, ONCE PER VISIT"), ("one", "ONE QUESTION")):
        by = band_y[key]
        o.append(f'<line class="band" x1="{X0}" y1="{by - 4:.1f}" x2="{W - X0}" y2="{by - 4:.1f}"/>')
        tw_ = len(text) * 6.4 + 16
        o.append(f'<rect class="bandbg" x="{X0 + 10}" y="{by - 12:.1f}" width="{tw_:.0f}" height="16" rx="3"/>')
        o.append(f'<text class="bandt" x="{X0 + 18}" y="{by:.1f}">{esc(text)}</text>')

    e = []
    # sign-in row
    e.append(across(a0, b0))
    e.append(across(b0, c0, "who you are", lx=(b0.right + lane_x(3)) / 2 + 60))
    # main flow
    e.append(down(s1, s2, "question + cookie"))
    e.append(down(s2, s3, "same address as Chiron"))
    for a, b in ((s3, s4), (s4, s5), (s5, s6), (s6, s7), (s7, s8)):
        e.append(down(a, b))
    e.append(down(s8, s9, "starts"))
    e.append(down(s9, s10))
    e.append(across(s10, s11, None, y=s10.y + 24))
    # the provider, a two-way link straight below step 10
    e.append(path([(s10.cx, s10.bottom + 1.5), (pv.cx, pv.top - 1.5)], "edge e-model", "a-model", start=True))
    e.append(_label(s10.cx + 8, (s10.bottom + pv.top) / 2 + 4, "prompt, reply", "el", "start"))
    e.append(down(s11, s12))
    e.append(down(s12, s13))
    e.append(down(s13, s14, "SQL, built by Chiron's code"))
    e.append(down(s14, s15, "rows and counts, back through the tools", lx=(lane_x(4) + lane_x(5) + LANE_W) / 2 - 30))
    e.append(down(s15, s16, "answer text"))
    e.append(down(s16, s17, "events, as they happen", ymid=s16.bottom + 15, ax=s16.cx - 30))
    e.append(down(s16, s18, None, ax=s16.cx + 30, bx=s16.cx + 30))
    # lookups in Chiron's database
    for a, b, text in ((s4, k4, "looks the cookie up"), (s6, k6, "reads"), (s7, k7, "reads, as you"),
                       (s12, k12, None), (s13, k13, None)):
        e.append(across(a, b, text, cls="edge e-soft", marker="a-soft", both=True, y=b.y + min(b.h, a.h) / 2,
                        lx=None if text is None else (lane_x(3) + lane_x(4) + LANE_W) / 2))
    o.extend(e)
    for row in rows:
        for n in row:
            o.append(n.svg())
    return svg(W, height, "".join(o), "The path of one question through Ask: from the browser, through the sign-on and the "
               "web server, the Ask server's checks, the model, the Chiron tools and the database, and back.", "fig1")


if __name__ == "__main__":
    print(len(build()))
