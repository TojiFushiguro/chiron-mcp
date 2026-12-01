"""Figure 3: the layers around the patient data, outside in, and the checks on the way out."""
from svgkit import Node, across, esc, svg, tw

W = 1200
LAYERS = [
    ("Signed in", "at Chiron's login page, or at an institution's sign-on in front of the site", "anyone who is not signed in"),
    ("A live Chiron session", "of an active account, looked up on every request", "no session: \"Log in to Chiron first\""),
    ("Same site", "only Ask's own page may call the Ask server", "another site using your browser"),
    ("Your conversation", "yours, or continued with identical permissions", "someone else's conversation id"),
    ("Your row on the dataset, under the ceiling", "level, identifying columns, permission groups", "no row: refused, and none is made"),
    ("Tools bound to you", "no tool takes a user, a level or a session", "\"I am someone else\", in any wording"),
    ("Tool gates", "workspace right, patient-level, names", "patients for an aggregate account; names without the switch"),
    ("Chiron's own engine", "PHI flags, permission groups, small counts", "PHI in full; patients or variables outside your groups"),
]


def build() -> str:
    o = []
    x, y, w = 10.0, 10.0, W - 20.0
    INX, TOP, BOT = 21.0, 30.0, 11.0
    core_h = 54.0
    h = len(LAYERS) * (TOP + BOT) + core_h
    for i, (name, what, stops) in enumerate(LAYERS):
        o.append(f'<rect class="layer l{i % 2}" x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{max(6, 14 - i)}"/>')
        o.append(f'<circle class="numc lc" cx="{x + 18:.1f}" cy="{y + 15.5:.1f}" r="9.5"/>'
                 f'<text class="numt" x="{x + 18:.1f}" y="{y + 19.3:.1f}" text-anchor="middle">{i + 1}</text>')
        o.append(f'<text class="lyt" x="{x + 34:.1f}" y="{y + 19.5:.1f}">{esc(name)}</text>')
        o.append(f'<text class="lyd" x="{x + 34 + tw(name, 12.5) * 1.0 + 10:.1f}" y="{y + 19.5:.1f}">{esc(what)}</text>')
        o.append(f'<text class="lys" x="{x + w - 14:.1f}" y="{y + 19.5:.1f}" text-anchor="end">stops: {esc(stops)}</text>')
        x += INX
        y += TOP
        w -= 2 * INX
        h -= TOP + BOT
    o.append(f'<rect class="core" x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{core_h:.1f}" rx="8"/>')
    o.append(f'<text class="coret" x="{x + w / 2:.1f}" y="{y + 24:.1f}" text-anchor="middle">The patient data</text>')
    o.append(f'<text class="cored" x="{x + w / 2:.1f}" y="{y + 41:.1f}" text-anchor="middle">the warehouse database, read only through Chiron\'s own query code, as you</text>')
    nest_bottom = 10.0 + len(LAYERS) * (TOP + BOT) + core_h

    # on the way out, and afterwards
    yy = nest_bottom + 44
    o.append(f'<text class="bandt" x="12" y="{yy - 14:.1f}">ON THE WAY OUT, AND AFTERWARDS</text>')
    bw = (W - 20 - 2 * 44) / 3
    outs = [
        Node("Answer checks", ["The lead figure must come from a tool, a count is written in digits, the Query button is counted again as you, links and server paths are removed."], kind="gate", w=bw, num=9, tag="lock"),
        Node("Who may read it later", ["The trace: only the person who asked. A shared answer: only a reader whose level, identifying-columns switch and permission groups cover it, checked at every opening."], kind="gate", w=bw, num=10, tag="lock"),
        Node("Admin pages", ["Everyone's usage, reported answers and the access editor: superusers (and the usage group, for reading). Every change of access is logged."], kind="gate", w=bw, num=11, tag="lock"),
    ]
    hh = max(n.h for n in outs)
    for i, n in enumerate(outs):
        n.x, n.y = 10 + i * (bw + 44), yy
        n.h = hh
    o.append(across(outs[0], outs[1]))
    o.append(across(outs[1], outs[2]))
    for n in outs:
        o.append(n.svg())
    return svg(W, yy + hh + 10, "".join(o), "Eight layers a question passes on its way to the patient data, each with what it stops, "
               "and three checks on what comes back.", "fig3")
