"""Figure 0: the whole thing in five boxes. The AI sits between two pieces of code."""
from svgkit import Node, across, esc, path, svg, _label

W = 1200


class Big(Node):
    PAD = 14
    TITLE, BODY, SMALL = 15.5, 12.5, 11
    LH = 16.5
    TLH, TBASE = 20, 13.5
    CLS = "big"


def build() -> str:
    BW = 190
    gap = (W - 20 - 5 * BW) / 4
    nodes = [
        Big("You", ["Ask a question in Chiron."], w=BW),
        Big("Ask server", ["Code checks who you are, from your Chiron login."], kind="gate", w=BW, tag="code"),
        Big("The AI", ["Picks a tool to call. Writes the answer."], kind="model", w=BW, tag="ai"),
        Big("Chiron's tools", ["Code checks what you may see, with Chiron's own rules."], kind="gate", w=BW, tag="code"),
        Big("Patient data", ["The database."], kind="data", w=BW),
    ]
    h = max(n.h for n in nodes)
    y = 12
    for i, n in enumerate(nodes):
        n.x, n.y, n.h = 10 + i * (BW + gap), y, h
    o = []
    for a, b, word in zip(nodes, nodes[1:], ("asks", "starts", "calls", "reads")):
        o.append(across(a, b, None, y=y + h / 2))
        o.append(_label((a.right + b.left) / 2, y + h / 2 - 8, word, "el onpaper big"))
    # the way back, under the row
    by = y + h + 30
    first, last = nodes[0], nodes[-1]
    o.append(path([(last.cx, last.bottom), (last.cx, by), (first.cx, by), (first.cx, first.bottom + 1.5)], "edge", "a-ink"))
    o.append(_label(W / 2, by - 8, "the answer comes back the same way, and code checks it before you see it", "el onpaper big"))
    for n in nodes:
        o.append(n.svg())
    return svg(W, by + 14, "".join(o), "You ask; the Ask server's code checks who you are; the AI picks a tool and writes the answer; "
               "the Chiron tools' code checks what you may see; only then is the patient data read.", "fig0")
