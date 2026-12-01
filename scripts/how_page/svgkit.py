"""Small helpers for the hand-laid diagrams of the "How Ask works" sketch: boxes that size
themselves to their text, lanes, and orthogonal arrows with rounded corners. Output is plain
inline SVG styled by the page's stylesheet (no script, no style inside the SVG)."""
import html

NARROW = set("iljt.,:;'|!()[]{} ")
MID = set("frsI-/\"*`")
WIDE = set("mwMW@%")


def tw(s: str, size: float) -> float:
    """Estimated width in px of `s` in the page's sans stack at `size` px (a little generous)."""
    w = 0.0
    for ch in s:
        if ch in NARROW:
            w += 0.29
        elif ch in MID:
            w += 0.37
        elif ch in WIDE:
            w += 0.86
        elif ch.isupper():
            w += 0.67
        elif ch.isdigit():
            w += 0.58
        else:
            w += 0.54
    return w * size * 1.085


def wrap(text: str, width: float, size: float) -> list[str]:
    out: list[str] = []
    for para in str(text).split("\n"):
        cur = ""
        for word in para.split(" "):
            trial = (cur + " " + word).strip()
            if cur and tw(trial, size) > width:
                out.append(cur)
                cur = word
            else:
                cur = trial
        out.append(cur)
    return out


def esc(s) -> str:
    return html.escape(str(s), quote=False)


class Node:
    """A titled box. kind: plain | gate | model | store | out | data. Height follows the text."""
    PAD = 10
    TITLE, BODY, SMALL = 12.5, 11.5, 10.5
    LH = 14.6
    TLH, TBASE = 16, 11.5   # a title line's height, and where its first baseline sits
    CLS = ""                # an extra class on the group (the big boxes of the overview)

    def __init__(self, title, body=(), kind="plain", w=172, num=None, no=None, tag=None, x=0.0, y=0.0, cols=None):
        self.title, self.kind, self.w, self.num, self.tag = title, kind, w, num, tag
        self.x, self.y = x, y
        inner = w - 2 * self.PAD
        # bold runs a little wider than the estimate; a lock (a gate) takes the top right corner
        self.title_lines = wrap(title, (inner - (24 if num is not None else 0) - (28 if tag == "ai" else 46 if tag == "code" else 18 if tag else 0)) / 1.04, self.TITLE)
        self.cols = cols  # optional list of (heading, [lines]) laid side by side (wide store boxes)
        if cols:
            cw = (inner - 14 * (len(cols) - 1)) / len(cols)
            self.col_w = cw
            self.col_lines = [(h, [l for b in bs for l in wrap(b, cw, self.BODY)]) for h, bs in cols]
            self.body_lines = []
            body_h = max(16 + len(ls) * self.LH for _, ls in self.col_lines)
        else:
            self.body_lines = [l for b in (body if isinstance(body, (list, tuple)) else [body]) for l in wrap(b, inner, self.BODY)]
            body_h = len(self.body_lines) * self.LH
        self.no_lines = [l for l in wrap(no, inner - 14, self.SMALL)] if no else []
        self.h = (self.PAD + len(self.title_lines) * self.TLH + (3 if body_h else 0) + body_h
                  + (5 + len(self.no_lines) * 13.5 if self.no_lines else 0) + self.PAD - 3)

    # geometry
    @property
    def cx(self): return self.x + self.w / 2
    @property
    def cy(self): return self.y + self.h / 2
    @property
    def top(self): return self.y
    @property
    def bottom(self): return self.y + self.h
    @property
    def left(self): return self.x
    @property
    def right(self): return self.x + self.w

    def svg(self) -> str:
        x, y, w, h, P = self.x, self.y, self.w, self.h, self.PAD
        o = [f'<g class="node k-{self.kind} {self.CLS}">', f'<rect class="nr" x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="8"/>']
        tx = x + P
        if self.num is not None:
            o.append(f'<circle class="numc" cx="{x + P + 8:.1f}" cy="{y + P + 7:.1f}" r="9.5"/>'
                     f'<text class="numt" x="{x + P + 8:.1f}" y="{y + P + 10.8:.1f}" text-anchor="middle">{esc(self.num)}</text>')
            tx += 24
        ty = y + P + self.TBASE
        for i, line in enumerate(self.title_lines):
            o.append(f'<text class="nt" x="{tx if i == 0 else x + P:.1f}" y="{ty:.1f}">{esc(line)}</text>')
            ty += self.TLH
        if self.tag == "code":  # checked by code
            o.append(f'<rect class="codeb" x="{x + w - P - 40:.1f}" y="{y + P - 1:.1f}" width="40" height="16" rx="8"/>'
                     f'<text class="ait" x="{x + w - P - 20:.1f}" y="{y + P + 10.3:.1f}" text-anchor="middle">CODE</text>')
        elif self.tag == "ai":  # the only places where the AI itself acts
            o.append(f'<rect class="aib" x="{x + w - P - 22:.1f}" y="{y + P - 2:.1f}" width="22" height="15" rx="7.5"/>'
                     f'<text class="ait" x="{x + w - P - 11:.1f}" y="{y + P + 9:.1f}" text-anchor="middle">AI</text>')
        elif self.tag:  # a small padlock: this box is a gate, checked by code
            lx, ly = x + w - P - 11, y + P - 2.5
            o.append(f'<path class="locks" d="M{lx + 2.6:.1f},{ly + 6:.1f} v-2.4 a2.9,2.9 0 0 1 5.8,0 v2.4"/>'
                     f'<rect class="lockb" x="{lx:.1f}" y="{ly + 5.6:.1f}" width="11" height="8" rx="1.8"/>'
                     f'<circle class="lockk" cx="{lx + 5.5:.1f}" cy="{ly + 9.4:.1f}" r="1.15"/>')
        ty += 1.5
        if self.cols:
            cx0 = x + P
            for head, lines in self.col_lines:
                yy = ty
                o.append(f'<text class="nh" x="{cx0:.1f}" y="{yy:.1f}">{esc(head)}</text>')
                yy += 16
                for line in lines:
                    o.append(f'<text class="nb" x="{cx0:.1f}" y="{yy:.1f}">{esc(line)}</text>')
                    yy += self.LH
                cx0 += self.col_w + 14
            ty += max(16 + len(ls) * self.LH for _, ls in self.col_lines)
        for line in self.body_lines:
            o.append(f'<text class="nb" x="{x + P:.1f}" y="{ty:.1f}">{esc(line)}</text>')
            ty += self.LH
        if self.no_lines:
            ty += 4
            o.append(f'<text class="nx" x="{x + P:.1f}" y="{ty:.1f}">✕</text>')
            for line in self.no_lines:
                o.append(f'<text class="no" x="{x + P + 14:.1f}" y="{ty:.1f}">{esc(line)}</text>')
                ty += 13.5
        o.append("</g>")
        return "".join(o)


def _label(x, y, text, cls="el", anchor="middle"):
    return f'<text class="{cls}" x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}">{esc(text)}</text>' if text else ""


def path(points, cls="edge", marker="a-ink", start=False, r=7.0) -> str:
    """An orthogonal polyline through `points` with rounded corners and an arrowhead."""
    pts = [(float(px), float(py)) for px, py in points]
    d = [f"M{pts[0][0]:.1f},{pts[0][1]:.1f}"]
    for i in range(1, len(pts) - 1):
        (x0, y0), (x1, y1), (x2, y2) = pts[i - 1], pts[i], pts[i + 1]
        def toward(ax, ay, bx, by, dist):
            dx, dy = bx - ax, by - ay
            ln = max((dx * dx + dy * dy) ** 0.5, 0.001)
            k = min(dist, ln / 2) / ln
            return ax + dx * k, ay + dy * k
        ex, ey = toward(x1, y1, x0, y0, r)
        fx, fy = toward(x1, y1, x2, y2, r)
        d.append(f"L{ex:.1f},{ey:.1f} Q{x1:.1f},{y1:.1f} {fx:.1f},{fy:.1f}")
    d.append(f"L{pts[-1][0]:.1f},{pts[-1][1]:.1f}")
    ms = f' marker-start="url(#{marker}-s)"' if start else ""
    return f'<path class="{cls}" d="{" ".join(d)}" marker-end="url(#{marker})"{ms}/>'


def down(a: Node, b: Node, label=None, cls="edge", marker="a-ink", ymid=None, ax=None, bx=None, lx=None) -> str:
    """From the bottom of `a` to the top of `b`: straight when aligned, else an elbow through
    the gap between their rows."""
    x1 = a.cx if ax is None else ax
    x2 = b.cx if bx is None else bx
    y1, y2 = a.bottom, b.top - 1.5
    if abs(x1 - x2) < 1:
        s = path([(x1, y1), (x2, y2)], cls, marker)
        return s + _label(x1 + 7, (y1 + y2) / 2 + 4, label, anchor="start")
    ym = (y1 + b.top) / 2 if ymid is None else ymid
    s = path([(x1, y1), (x1, ym), (x2, ym), (x2, y2)], cls, marker)
    return s + _label((x1 + x2) / 2 if lx is None else lx, ym - 5, label)


def across(a: Node, b: Node, label=None, cls="edge", marker="a-ink", y=None, both=False, lx=None) -> str:
    """A horizontal link between the facing sides of two boxes in different lanes."""
    yy = (max(a.top, b.top) + min(a.bottom, b.bottom)) / 2 if y is None else y
    if a.cx < b.cx:
        x1, x2 = a.right, b.left - 1.5
    else:
        x1, x2 = a.left, b.right + 1.5
    s = path([(x1 + (1.5 if both and a.cx < b.cx else -1.5 if both else 0), yy), (x2, yy)], cls, marker, start=both)
    return s + _label((x1 + x2) / 2 if lx is None else lx, yy - 5, label)


DEFS = """<defs>
<marker id="a-ink" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path class="mk-ink" d="M0,0.8 L10,5 L0,9.2 z"/></marker>
<marker id="a-ink-s" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path class="mk-ink" d="M10,0.8 L0,5 L10,9.2 z"/></marker>
<marker id="a-soft" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse"><path class="mk-soft" d="M0,0.8 L10,5 L0,9.2 z"/></marker>
<marker id="a-soft-s" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto"><path class="mk-soft" d="M10,0.8 L0,5 L10,9.2 z"/></marker>
<marker id="a-store" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse"><path class="mk-store" d="M0,0.8 L10,5 L0,9.2 z"/></marker>
<marker id="a-model" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path class="mk-model" d="M0,0.8 L10,5 L0,9.2 z"/></marker>
<marker id="a-model-s" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path class="mk-model" d="M10,0.8 L0,5 L10,9.2 z"/></marker>
</defs>"""


def svg(width, height, body, label, cls="") -> str:
    return (f'<svg class="fig {cls}" viewBox="0 0 {width:.0f} {height:.0f}" width="{width:.0f}" height="{height:.0f}" role="img" '
            f'aria-label="{html.escape(label, quote=True)}" xmlns="http://www.w3.org/2000/svg">{DEFS}{body}</svg>')
