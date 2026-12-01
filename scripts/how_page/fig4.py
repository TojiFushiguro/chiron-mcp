"""Figure 4: the model. What goes in, what can come out, what it cannot do, where it runs."""
from svgkit import Node, across, esc, path, svg, _label

W = 1200


def build() -> str:
    o, e = [], []
    IW, MW = 330, 250
    ix, mx, ox = 10, (W - MW) / 2, W - 10 - IW
    ins = [
        Node("Tool results", ["What each tool returned, as you: counts, rows, refusals. Nothing else from the database reaches the model."], w=IW),
        Node("Instructions", ["One fixed text. Every figure must come from a tool. How to phrase a query, what to show, how to write charts and reports. Never write links."], w=IW),
        Node("Your question", ["As you typed it. A follow-up also carries the groups made so far in the conversation (g1, g2)."], w=IW),
        Node("Dataset brief", ["The variables you may use and the values of the short ones, built as you. Sent with the first question only."], w=IW),
        Node("The conversation so far", ["In a follow-up: the model's own transcript of the earlier turns, tool results included."], w=IW),
    ]
    y = 64
    for n in ins:
        n.x, n.y = ix, y
        y += n.h + 12
    in_bottom = y - 12
    outs = [
        Node("Tool calls", ["Only the tools on the site's list. By default: chiron_query, chiron_datasets, chiron_results, chiron_update_results and the four saved-report tools. An aggregate-only account also gets chiron_breakdown. No call can name a user."], w=IW, kind="gate", tag="lock"),
        Node("The answer", ["Text, with optional blocks the page turns into charts, tables, PDF reports and suggested follow-ups. Checked before it is shown (step 16)."], w=IW),
    ]
    outs[0].x, outs[0].y = ox, 64
    outs[1].x, outs[1].y = ox, outs[0].bottom + 36
    model = Node("The AI model", ["Claude, run by Claude Code in headless mode (claude -p).", "One run per answer, stopped at the site's time limit.", "Started in an empty folder with no settings.", "It decides which tool to call and writes the answer.", "It checks no permission and never decides who is asking: code does both."],
                 kind="model", w=MW)
    model.x, model.y = mx, 64
    model.h = max(model.h, in_bottom - 64)

    for n in ins:
        e.append(path([(n.right, n.cy), (model.left - 1.5, n.cy)], "edge", "a-ink"))
    e.append(path([(model.right, outs[0].cy), (outs[0].left - 1.5, outs[0].cy)], "edge", "a-ink"))
    e.append(path([(model.right, outs[1].cy), (outs[1].left - 1.5, outs[1].cy)], "edge", "a-ink"))
    # the loop: a tool call is run by the tools process, as you, and its result comes back in
    ly = 30
    e.append(path([(outs[0].cx, outs[0].top), (outs[0].cx, ly), (ins[0].cx, ly), (ins[0].cx, ins[0].top - 1.5)], "edge e-soft", "a-soft"))
    e.append(_label(W / 2, ly - 6, "each call is run by the Chiron tools process, as you, and its result comes back", "el onpaper"))

    by = max(in_bottom, outs[1].bottom, model.bottom) + 34
    cw = (W - 20 - 20) / 2
    cannot = Node("What it cannot do", ["Read files, run commands or browse the web: it has no built-in tools.", "Reach any other tool server, or see the server's settings or memory.", "Name a user, a level or a session in a tool call.", "Run as a model the deployment does not list."], kind="gate", w=cw, tag="lock")
    where = Node("Where it runs", ["At the model service this site is set up with: Amazon Bedrock, Anthropic, or a model server the site runs itself.", "The page shows a model switch when the site lists several models. Haiku is the default when it is listed.", "If the service refuses a model, Ask stops offering it and the next one answers."], kind="out", w=cw)
    cannot.x, cannot.y = 10, by
    where.x, where.y = 10 + cw + 20, by
    hh = max(cannot.h, where.h)
    cannot.h = where.h = hh
    o.extend(e)
    for n in (*ins, *outs, model, cannot, where):
        o.append(n.svg())
    return svg(W, by + hh + 10, "".join(o), "What goes into the model, what can come out of it, what it cannot do and where it runs.", "fig4")
