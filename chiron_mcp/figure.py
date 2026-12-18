"""A chart the code tool made, as numbers for Ask's own page to draw.

An interactive chart comes out of a run as an HTML page (plotly's write_html in Python,
htmlwidgets::saveWidget in R): the chart's figure, as JSON, beside the scripts that draw
it. That page is never shown to anyone, and no part of it is ever sent to a browser. Here
the figure is taken out of it (from_page), cleaned (clean) and kept as JSON, and the Ask
page draws it with its own copy of plotly, under its own settings. So no script a run
wrote runs in anyone's browser: a run's chart is data, as its tables are.

The figure is written by the model's code, from data that can hold planted text, and is
shown to other people where a conversation is shared. So what reaches the page's plotly
is only what a chart needs:

- every piece of text keeps at most plotly's plain marks (bold, italic, sub, sup, line
  break, strike, underline, and a hover label's <extra>), with no attributes. Every other
  "<" is written as &lt;, which plotly shows as "<". No link, no style, no element of any
  kind can come out of a figure's text;
- a picture inside a figure is kept only when the figure carries it itself (a PNG, JPEG,
  GIF or WebP as a data: address); an address to fetch one from is dropped;
- maps are left out: they fetch their tiles and outlines from other sites, which the page
  does not do, and their settings are the one place plotly takes HTML;
- the run's own settings for plotly (its config: links, "edit in Chart Studio", buttons)
  are never used. The page has its own;
- names that mean something to JavaScript itself (__proto__, constructor, prototype) are
  dropped wherever they are;
- a figure too large to draw without freezing a browser is refused, in words the model
  can act on.

clean() is applied when a chart is kept (coderun.py) and again each time it is served
(webapp.py), so a rule added later also covers every chart kept before it. Applying it
twice changes nothing.
"""

from __future__ import annotations

import json
import re

FIGURE_BYTES = 5 * 1024 * 1024   # a cleaned figure, as JSON, that the page will draw
FIGURES_MAX = 6                  # figures taken from one page
DEPTH_MAX = 60                   # how deep a figure may nest
VERSION = 1

SCRIPTS_MAX = 64                 # script elements of one page that are looked at
TRIES_MAX = 24                   # places in one page where a figure is looked for

_WIDGET = re.compile(rb"""type\s*=\s*["']application/json["']""", re.I)
_WIDGET_FOR = re.compile(rb"""data-for\s*=\s*["']htmlwidget-[A-Za-z0-9_-]+["']""", re.I)
_LIBRARY = re.compile(rb"\s*/\*\*?!?\s*(?:\*\s*)?plotly\.js\b")
_NEWPLOT = re.compile(r"Plotly\s?\.\s?(?:newPlot|react|plot)\s?\(\s{0,200}")
_ADDFRAMES = re.compile(r"Plotly\s?\.\s?addFrames\s?\(\s{0,200}")
# the chart's element id, first in the call: a short quoted name, then a comma
_QUOTED = re.compile(r"""(?:"[^"\\<>]{0,200}"|'[^'\\<>]{0,200}')\s{0,200},\s{0,200}""")
_COMMA = re.compile(r"\s{0,200},\s{0,200}")

# Text: plotly's own plain marks, without attributes, are kept as written here. Nothing else
# that starts with "<" is.
_MARK = re.compile(r"<(/?)(b|i|em|sub|sup|s|u|extra)>|<br\s*/?>", re.I)
# what plotly itself would read as a link or a styled span (its rule: "<", an optional "/",
# the name up to a space or ">"): taken out whole, so its markup is not shown as text either
_LINK_OR_SPAN = re.compile(r"<(/?)(?:a|span)(?:\s[^<>]*)?>", re.I)

_PICTURE = re.compile(r"data:image/(?:png|jpe?g|gif|webp);base64,[A-Za-z0-9+/]+={0,2}")
_UNSAFE_NAMES = {"__proto__", "constructor", "prototype"}
_SEGMENT = re.compile(r"[.\[\]]+")
_MAP_KEY = re.compile(r"(?:mapbox|map|geo)\d*", re.I)
_TYPE = re.compile(r"[a-z][a-z0-9]{0,39}")
MAP_TYPES = {"scattermapbox", "choroplethmapbox", "densitymapbox", "scattermap", "choroplethmap",
             "densitymap", "scattergeo", "choropleth"}
# keys that name an address to fetch (a string under one is kept only as a picture the
# figure carries itself)
_FETCHED = {"source", "sources", "sourceattribution", "geojson", "url", "href", "src", "tiles",
            "topojsonurl", "plotlyserverurl"}


class NotAFigure(ValueError):
    """Why a page is not a chart Ask can draw, in words for the model and the person."""


def _text(s: str) -> str:
    """A piece of a figure's text with nothing in it but words and plotly's plain marks."""
    if "<" not in s:
        return s
    while True:  # a link inside a broken link: until none is left
        cut = _LINK_OR_SPAN.sub("", s)
        if cut == s:
            break
        s = cut
    out, at = [], 0
    while True:
        i = s.find("<", at)
        if i < 0:
            out.append(s[at:])
            break
        out.append(s[at:i])
        m = _MARK.match(s, i)
        if m:
            out.append(f"<{m.group(1)}{m.group(2).lower()}>" if m.group(2) else "<br>")
            at = m.end()
        else:
            out.append("&lt;")
            at = i + 1
    return "".join(out)


def _leaf(key: str) -> str:
    """The last name in a key: "source" for "images[0].source" (plotly's buttons and sliders
    name what they change with such paths)."""
    parts = [p for p in _SEGMENT.split(key) if p and not p.isdigit()]
    return parts[-1].lower() if parts else ""


def _key_ok(key) -> bool:
    if not isinstance(key, str) or len(key) > 200 or "<" in key or ">" in key:
        return False
    parts = [p for p in _SEGMENT.split(key) if p]
    if any(p in _UNSAFE_NAMES for p in parts) or not parts:
        return False
    return not _MAP_KEY.fullmatch(parts[0])  # a map's settings (layout.mapbox, "geo2.center")


class _Cleaner:
    def __init__(self):
        self.left_out: list[str] = []

    def note(self, what: str) -> None:
        if what not in self.left_out and len(self.left_out) < 12:
            self.left_out.append(what)

    def value(self, v, depth: int, fetched: bool):
        if depth > DEPTH_MAX:
            return None
        if isinstance(v, str):
            if fetched:
                if _PICTURE.fullmatch(v):
                    return v
                self.note("a picture or file named by an address (only a picture the chart carries itself is drawn)")
                return None
            return _text(v)
        if isinstance(v, bool) or v is None:
            return v
        if isinstance(v, (int, float)):
            # NaN and the infinities are not JSON: plotly's own files write null for them
            return v if isinstance(v, int) or (v == v and abs(v) != float("inf")) else None
        if isinstance(v, list):
            return [self.value(x, depth + 1, fetched) for x in v]
        if isinstance(v, dict):
            out = {}
            for k, x in v.items():
                if not _key_ok(k):
                    continue
                out[k] = self.value(x, depth + 1, fetched or _leaf(k) in _FETCHED)
            return out
        return None

    def traces(self, data) -> list:
        out = []
        for t in data if isinstance(data, list) else []:
            if not isinstance(t, dict):
                continue
            kind = t.get("type", "scatter")
            if not isinstance(kind, str) or not _TYPE.fullmatch(kind):
                self.note("a part of the chart with no usable type")
                continue
            if kind in MAP_TYPES:
                self.note(f"a map ({kind}): maps are not drawn here")
                continue
            out.append(self.value(t, 1, False))
        return out

    def figure(self, fig: dict) -> dict:
        data = self.traces(fig.get("data"))
        layout = fig.get("layout") if isinstance(fig.get("layout"), dict) else {}
        out = {"data": data, "layout": self.value(layout, 1, False)}
        frames = []
        for f in fig.get("frames") if isinstance(fig.get("frames"), list) else []:
            if not isinstance(f, dict):
                continue
            g = {k: self.value(f[k], 1, False) for k in ("name", "group", "traces", "baseframe") if k in f}
            if "data" in f:
                g["data"] = self.traces(f["data"])
            if isinstance(f.get("layout"), dict):
                g["layout"] = self.value(f["layout"], 1, False)
            frames.append(g)
        if frames:
            out["frames"] = frames
        return out


def clean(doc: dict) -> dict:
    """What from_page or a kept chart holds, with every rule above applied: {"v", "figures":
    [{"data", "layout", "frames"?}], "left_out": [...]}. Raises NotAFigure when nothing that
    can be drawn is left, or when it is too large."""
    c = _Cleaner()
    for note in doc.get("left_out") if isinstance(doc.get("left_out"), list) else []:
        if isinstance(note, str):
            c.note(_text(note)[:200])
    figures = []
    for fig in (doc.get("figures") if isinstance(doc.get("figures"), list) else [])[:FIGURES_MAX]:
        if isinstance(fig, dict):
            try:
                one = c.figure(fig)
            except RecursionError:
                raise NotAFigure("the chart nests too deeply to read") from None
            if one["data"]:
                figures.append(one)
    if not figures:
        if any(n.startswith("a map") for n in c.left_out):
            raise NotAFigure("it is a map, and maps are not drawn here (they fetch their tiles and outlines from "
                             "other sites); show the same numbers as a bar chart or a table by place")
        raise NotAFigure("it holds no chart that can be drawn")
    out = {"v": VERSION, "figures": figures, "left_out": c.left_out}
    size = len(dumps(out))
    if size > FIGURE_BYTES:
        raise NotAFigure(f"it is too large to draw ({size / 1e6:.1f} MB of points; the most is "
                         f"{FIGURE_BYTES / 1e6:.0f} MB): plot fewer points (bins, a summary, or a sample)")
    return out


def dumps(doc: dict) -> bytes:
    return json.dumps(doc, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def loads(blob: bytes) -> dict:
    """A kept chart (what dumps wrote) as it will be served: read, and cleaned again."""
    try:
        doc = _JSON.decode(blob.decode("utf-8"))
    except (ValueError, RecursionError):
        raise NotAFigure("the kept chart cannot be read") from None
    if not isinstance(doc, dict):
        raise NotAFigure("the kept chart cannot be read")
    return clean(doc)


_JSON = json.JSONDecoder(parse_constant=lambda _name: None)


def _decode(text: str, at: int):
    """One JSON value at `at`: (value, where it ends), or (None, None)."""
    try:
        return _JSON.raw_decode(text, at)
    except (ValueError, RecursionError):
        return None, None


def _from_newplot(text: str, tries: list[int]) -> list[dict]:
    """The figures of every Plotly.newPlot("id", data, layout, config) call in a script, as
    plotly's write_html writes them: the values are JSON, read as JSON and never run.
    `tries` counts the places looked at in the whole page, so a page made of a million
    look-alike calls costs no more than an honest one."""
    found = []
    for m in _NEWPLOT.finditer(text):
        q = _QUOTED.match(text, m.end())
        if not q:
            continue
        if tries[0] >= TRIES_MAX:
            break
        tries[0] += 1
        data, end = _decode(text, q.end())
        if not isinstance(data, list):
            continue
        fig = {"data": data, "layout": {}}
        c = _COMMA.match(text, end)
        if c:
            layout, end2 = _decode(text, c.end())
            if isinstance(layout, dict):
                fig["layout"], end = layout, end2
        found.append((m.start(), end, fig))
    # an animation's frames: .then(function(){ Plotly.addFrames('id', [...]) }), after its plot
    for m in _ADDFRAMES.finditer(text) if found else ():
        q = _QUOTED.match(text, m.end())
        if not q:
            continue
        if tries[0] >= TRIES_MAX:
            break
        tries[0] += 1
        frames, _ = _decode(text, q.end())
        if not isinstance(frames, list):
            continue
        before = [f for f in found if f[1] <= m.start()]
        if before:
            before[-1][2]["frames"] = frames
    return [f[2] for f in found]


def _from_widget(text: str) -> dict | None:
    """The figure of an R htmlwidget's JSON: {"x": {"data", "layout", "frames"}, "evals": [...]}.
    `evals` lists the values R marked as JavaScript to be run (htmlwidgets::JS): each is
    emptied, and none is ever run."""
    doc, _ = _decode(text, len(text) - len(text.lstrip()))
    x = doc.get("x") if isinstance(doc, dict) else None
    if not isinstance(x, dict) or not isinstance(x.get("data"), list):
        return None
    for path in doc.get("evals") if isinstance(doc.get("evals"), list) else []:
        node, parts = x, str(path).split(".")
        for i, p in enumerate(parts):
            last = i == len(parts) - 1
            if isinstance(node, list) and p.isdigit() and int(p) < len(node):
                if last:
                    node[int(p)] = None
                else:
                    node = node[int(p)]
            elif isinstance(node, dict) and p in node:
                if last:
                    node[p] = None
                else:
                    node = node[p]
            else:
                break
    fig = {"data": x["data"], "layout": x.get("layout") if isinstance(x.get("layout"), dict) else {}}
    if isinstance(x.get("frames"), list) and x["frames"]:
        fig["frames"] = x["frames"]
    return fig


def _scripts(page: bytes):
    """Each script element of a page, as an HTML parser reads one: (attributes, text up to
    </script>). One pass over the page, whatever it holds: a page of unclosed script tags
    is read once, not once per tag."""
    low = page.lower()
    at, n = 0, 0
    while n < SCRIPTS_MAX:
        i = low.find(b"<script", at)
        if i < 0:
            return
        after = low[i + 7:i + 8]
        if after not in (b">", b" ", b"\t", b"\n", b"\r", b"\f", b"/"):
            at = i + 7
            continue
        j = low.find(b">", i + 7)
        if j < 0:
            return
        k = low.find(b"</script", j + 1)
        if k < 0:
            return  # never closed: nothing after it closes either
        yield page[i + 7:j], page[j + 1:k]
        at, n = k + 8, n + 1


def from_page(page: bytes) -> dict:
    """The chart inside a page a run made, cleaned: {"v", "figures", "left_out"}. Raises
    NotAFigure, saying why, when the page is not a plotly chart or cannot be drawn."""
    figures: list[dict] = []
    tries = [0]
    for attrs, body in _scripts(page):
        if len(figures) >= FIGURES_MAX:
            break
        if b"data-ask-lib" in attrs or re.search(rb"\bsrc\s*=", attrs, re.I):
            continue  # a library, kept apart or named by an address: not the chart
        if _WIDGET.search(attrs):
            if _WIDGET_FOR.search(attrs) and tries[0] < TRIES_MAX:
                tries[0] += 1
                fig = _from_widget(body.decode("utf-8", "replace"))
                if fig:
                    figures.append(fig)
            continue
        if re.search(rb"\btype\s*=", attrs, re.I) and not re.search(rb"javascript|module", attrs, re.I):
            continue  # some other data block
        if b"Plotly" not in body or _LIBRARY.match(body[:400]):
            continue  # plotly.js itself, or a script with no chart in it
        figures.extend(_from_newplot(body.decode("utf-8", "replace"), tries))
    if not figures:
        raise NotAFigure("it is a web page of the code's own, not a plotly chart. Ask draws charts itself from a "
                         "plotly figure (fig.write_html('name.html') in Python, htmlwidgets::saveWidget(p, "
                         "'name.html') in R), and shows pictures saved as PNG; no other page a run writes is shown")
    return clean({"figures": figures[:FIGURES_MAX]})


def summary(doc: dict) -> dict:
    """What a kept chart is, for the answer's file list: how many charts and traces."""
    figs = doc.get("figures") or []
    return {"charts": len(figs), "traces": sum(len(f.get("data") or []) for f in figs)}
