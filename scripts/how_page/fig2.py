"""Figure 2: where everything runs and where each thing is kept."""
from svgkit import Node, across, down, esc, path, svg, _label

W = 1200


def zone(x, y, w, h, title, cls="zone", sub=None, title_right=False) -> str:
    tx = x + w - 12 if title_right else x + 12
    anchor = "end" if title_right else "start"
    s = f'<rect class="{cls}" x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="12"/>'
    s += f'<text class="zt" x="{tx:.1f}" y="{y + 19:.1f}" text-anchor="{anchor}">{esc(title)}</text>'
    if sub:
        s += f'<text class="zs" x="{tx:.1f}" y="{y + 33:.1f}" text-anchor="{anchor}">{esc(sub)}</text>'
    return s


def stack(nodes, x, y, gap=10):
    for n in nodes:
        n.x, n.y = x, y
        y += n.h + gap
    return y - gap


def build() -> str:
    o, e = [], []
    # ---- left column: outside the server
    LX, LW = 10, 210
    a1 = Node("Chiron in your browser", ["The Ask tab is a page from the Ask server, at the same address as Chiron."], w=LW - 24)
    a2 = Node("Cookie", ["Chiron's session key. Page scripts cannot read it. Sent only to this site."], kind="store", w=LW - 24)
    a3 = Node("Browser storage", ["A copy of your conversations on this dataset, your model choice, the starter questions already shown."], kind="store", w=LW - 24)
    z1y = 10
    z1b = stack([a1, a2, a3], LX + 12, z1y + 30) + 12
    b1 = Node("Login", ["Chiron's own login page, or the institution's sign-on in front of the site. An institution's gateway is not part of this code."], kind="gate", w=LW - 24, tag="lock")
    z2y = z1b + 34
    z2b = stack([b1], LX + 12, z2y + 30) + 12

    # ---- the server
    SX, SY, SW = 232, 10, 778
    DX, DY, DW = 440, 44, 555           # the Docker stack
    dj = Node("chiron (Django)", ["Login and sessions, and sign-on by header where an institution uses one. Chiron's API and admin."], w=144)
    web = Node("web (Caddy)", ["/ask goes to the Ask server. /api, /accounts and /admin go to Chiron. The rest are Chiron's page files."], w=144)
    dj.x, dj.y = DX + 15, DY + 58
    web.x, web.y = DX + 171, DY + 58
    # the ask container: three boxes stacked
    AX, AY, AW = DX + 366, DY + 34, 176
    ask = Node("Ask server", ["One process for everyone. Decides who is asking. Starts one model run per answer."], w=AW - 20)
    run = Node("Model run", ["claude -p, one per answer. Chiron's tools only."], kind="model", w=AW - 20)
    tools = Node("Tools process", ["chiron-mcp, one per question, bound to one person."], w=AW - 20)
    ab = stack([ask, run, tools], AX + 10, AY + 28, gap=26) + 12
    # the database container
    BX, BW = DX + 15, 322
    BY = max(dj.bottom, web.bottom) + 46
    meta = Node("chiron_meta", ["Accounts and sessions. Your access row on each dataset, permission groups. The dictionary and its PHI flags. Saved reports. Your query builder and Results tab, with their history."], kind="data", w=BW - 24)
    wh = Node("chiron", ["The warehouse: the patient data. Read by the tools process only."], kind="data", w=BW - 24)
    bb = stack([meta, wh], BX + 12, BY + 30) + 12
    # the Ask server's own folder
    VX, VW = DX + 15, DW - 30
    VY = max(bb, ab) + 44
    sw = (VW - 24 - 2 * 10) / 3
    stores = [
        Node("threads.json", ["Each conversation: owner, dataset, title, who it is shared with, who may continue it."], kind="store", w=sw),
        Node("traces/", ["One file per answer: every step, tool inputs and outputs. Can hold patient-level rows."], kind="store", w=sw),
        Node("groups/", ["The groups a conversation made (g1, g2): filters and counts, no patients."], kind="store", w=sw),
        Node("Model transcripts", ["The model's memory of each conversation, tool results included."], kind="store", w=sw),
        Node("usage.sqlite", ["One row per answer, without the question. Answers reported as wrong, with their text. Access changes."], kind="store", w=sw),
        Node("questions.sqlite", ["Saved and team questions: words only, never an answer."], kind="store", w=sw),
        Node("Value lists", ["Values of short variables, lab ranges, units. Never names or PHI-flagged variables."], kind="store", w=sw),
    ]
    yy = VY + 46
    for r in range(0, len(stores), 3):
        row = stores[r:r + 3]
        for i, n in enumerate(row):
            n.x, n.y = VX + 12 + i * (sw + 10), yy
        yy += max(n.h for n in row) + 10
    vb = yy - 10 + 12
    DH = vb + 14 - DY
    # Apache and the logs, left inside the server
    ap = Node("Front web server, if any", ["An institution may put its own web server or sign-on gateway in front. It passes requests on to the web container."], w=180)
    ap.x, ap.y = SX + 15, b1.y
    alog = Node("Web server log", ["Where a web server keeps an access log, it holds the address of every request. A question is not in it: it travels in the request's body."], kind="store", w=180)
    dlog = Node("Ask server log", ["One line per model call and per Chiron call: who, dataset, model, tokens, time. No question text, no values."], kind="store", w=180)
    tmpf = Node("One-off tool file", ["A temporary file of the Ask server, one per question: username, ceiling, tool list. Deleted when the answer ends."], kind="store", w=180)
    stack([alog, dlog, tmpf], SX + 15, ap.bottom + 26, gap=12)
    SH = max(DY + DH, tmpf.bottom) + 16 - SY

    # ---- the model provider, outside on the right
    PX, PW = 1022, 168
    pv = Node("Model service", ["Amazon Bedrock, Anthropic, or a model server the site runs itself: whichever this site chose. Gets every prompt: instructions, question, brief, tool results."], kind="out", w=PW - 20)
    pv.x, pv.y = PX + 10, run.cy - 30 - 28 + 28
    pzy = pv.y - 30

    # zones
    o.append(zone(LX, z1y, LW, z1b - z1y, "Your computer"))
    o.append(zone(LX, z2y, LW, z2b - z2y, "Sign-on"))
    o.append(zone(SX, SY, SW, SH, "The site's server", sub="one machine, in the Docker bundle"))
    o.append(zone(DX, DY, DW, DH, "The Docker bundle: four containers on a network of their own", cls="zone z-dash"))
    o.append(zone(AX, AY, AW, ab - AY, "ask", cls="zone z-in"))
    o.append(zone(BX, BY, BW, bb - BY, "db (Postgres 17)", cls="zone z-in"))
    o.append(zone(VX, VY, VW, vb - VY, "Ask's own folder", cls="zone z-store",
                  sub="on a Docker volume, read by the Ask process only (folder mode 700)"))
    o.append(zone(PX, pzy, PW, pv.bottom + 12 - pzy, "Model provider", cls="zone z-out"))

    # arrows: the request path
    e.append(down(a1, b1, None, ax=a1.left - 0 + 20, bx=b1.left + 20) if False else "")
    e.append(path([(LX + LW / 2, z1b), (LX + LW / 2, z2y + 0)], "edge", "a-ink"))
    e.append(_label(LX + LW / 2 + 8, (z1b + z2y) / 2 + 4, "https", "el onpaper", "start"))
    e.append(across(b1, ap, None, y=b1.y + 22))
    top = DY + 40
    e.append(path([(ap.cx, ap.top), (ap.cx, top), (web.cx, top), (web.cx, web.top - 1.5)], "edge", "a-ink"))
    e.append(_label((ap.cx + DX) / 2 + 4, top - 6, "every request", "el"))
    e.append(across(web, dj, None, y=web.y + 22))
    e.append(across(web, ask, "/ask", y=ask.y + 18, lx=(web.right + ask.left) / 2 - 2))
    e.append(down(ask, run, "starts"))
    e.append(down(run, tools, "tool calls"))
    # the one hop that leaves the server
    e.append(path([(run.right + 1.5, run.cy), (pv.left - 1.5, run.cy)], "edge e-model", "a-model", start=True))
    e.append(_label((AX + AW + PX) / 2, run.cy - 6, "", "el onpaper"))
    # database access
    e.append(down(dj, meta, None, bx=dj.cx, ax=dj.cx) if False else path([(dj.cx, dj.bottom), (dj.cx, BY - 1.5)], "edge e-soft", "a-soft"))
    c2 = (BX + BW + AX) / 2 + 6 - 16   # a lane between the web box and the ask container
    e.append(path([(ask.left, ask.bottom - 14), (c2, ask.bottom - 14), (c2, BY - 1.5)], "edge e-soft", "a-soft"))
    e.append(path([(tools.left, tools.cy), (BX + BW + 1.5, tools.cy)], "edge e-soft", "a-soft"))
    # what the Ask container writes
    e.append(path([(AX + AW / 2 + 40, ab), (AX + AW / 2 + 40, VY - 1.5)], "edge e-store", "a-store"))
    e.append(_label(AX + AW / 2 + 48, (ab + VY) / 2 + 4, "writes", "el onpaper", "start"))

    o.extend(e)
    for n in (a1, a2, a3, b1, dj, web, ask, run, tools, meta, wh, ap, alog, dlog, tmpf, pv, *stores):
        o.append(n.svg())
    height = SY + SH + 10
    return svg(W, height, "".join(o), "A map of where Ask runs and where each thing is kept: your computer, the sign-on, "
               "the site's server with its web, Chiron, Ask and database containers and the Ask server's own folder, and the "
               "model provider outside it.", "fig2")


if __name__ == "__main__":
    print(len(build()))
