"""Each page as Markdown: what the "Copy for AI" button copies, and what llms-full.txt holds.

The builder hands over a page's rendered body (the HTML between the page head and the
pager) and its front matter; this turns it into plain Markdown an AI assistant reads well:
headings, paragraphs, lists, tables, code blocks with their language, callouts as quotes,
tabs and folds under a bold label, cards as a list of links. A diagram becomes one line
that describes it (its aria-label) and its caption; a screenshot, its alt text and caption.
Buttons, icons, the legend of a diagram and anything hidden are left out.

Standard library only: a small tree from html.parser, then a walk over it.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
SKIP_TAGS = {"script", "style", "button", "template", "noscript", "input", "select", "textarea", "svg", "defs"}
# parts of a page that are furniture, not content
SKIP_CLASSES = {"anchor", "keys", "zoom-btn", "copy", "code-head", "sw", "cl-filter", "cl-dot", "go", "mock-actions",
                "release-when", "prompt-copy", "check-bar", "announce-tag", "announce-date"}
BLOCK_TAGS = {"p", "div", "section", "article", "aside", "header", "footer", "nav", "main", "figure", "figcaption",
              "blockquote", "ul", "ol", "li", "dl", "dt", "dd", "table", "thead", "tbody", "tfoot", "tr", "td", "th",
              "pre", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "details", "summary", "form", "fieldset"}


class El:
    __slots__ = ("tag", "attrs", "kids", "parent")

    def __init__(self, tag: str, attrs, parent):
        self.tag, self.attrs, self.kids, self.parent = tag, dict(attrs), [], parent

    @property
    def classes(self) -> set[str]:
        return set((self.attrs.get("class") or "").split())

    def has(self, *names: str) -> bool:
        return bool(self.classes & set(names))

    def find(self, pred) -> "El | None":
        for k in self.kids:
            if isinstance(k, El):
                if pred(k):
                    return k
                hit = k.find(pred)
                if hit is not None:
                    return hit
        return None

    def find_all(self, pred) -> list["El"]:
        out = []
        for k in self.kids:
            if isinstance(k, El):
                if pred(k):
                    out.append(k)
                out += k.find_all(pred)
        return out


class _Tree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = El("root", [], None)
        self.cur = self.root

    def handle_starttag(self, tag, attrs):
        el = El(tag, attrs, self.cur)
        self.cur.kids.append(el)
        if tag not in VOID:
            self.cur = el

    def handle_startendtag(self, tag, attrs):
        self.cur.kids.append(El(tag, attrs, self.cur))

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        n = self.cur
        while n is not self.root and n.tag != tag:
            n = n.parent
        if n is not self.root:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.kids.append(data)


def parse(fragment: str) -> El:
    t = _Tree()
    t.feed(fragment)
    t.close()
    return t.root


# ----------------------------------------------------------------------------- text

def skipped(el: El) -> bool:
    return (el.tag in SKIP_TAGS or "hidden" in el.attrs or el.attrs.get("aria-hidden") == "true"
            or bool(el.classes & SKIP_CLASSES))


def text(el) -> str:
    """Everything written inside, as it stands (white space kept)."""
    if isinstance(el, str):
        return el
    if el.tag in ("script", "style"):
        return ""
    return "".join(text(k) for k in el.kids)


def squash(s: str) -> str:
    return re.sub(r"[ \t\r\n\f\v]+", " ", s).strip()


def words(el: El) -> str:
    """What an element says, as inline Markdown, with no link or bold of its own around it."""
    return squash("".join(inline(k) for k in el.kids))


def plain(el: El) -> str:
    return squash(text(el))


def is_block(el: El) -> bool:
    return el.tag in BLOCK_TAGS


def inline(el) -> str:
    """One element's content as inline Markdown (white space not yet squashed)."""
    if isinstance(el, str):
        return el
    if skipped(el):
        return ""
    tag = el.tag
    inner = lambda: "".join(inline(k) for k in el.kids)  # noqa: E731
    if tag == "br":
        return "\n"
    if tag == "img":
        alt = el.attrs.get("alt") or ""
        return f"![{alt}]({el.attrs.get('src', '')})" if alt else ""
    if tag in ("code", "kbd", "samp"):
        t = squash(text(el))
        if not t:
            return ""
        tick = "``" if "`" in t else "`"
        pad = " " if tick == "``" else ""
        return f"{tick}{pad}{t}{pad}{tick}"
    if tag in ("b", "strong"):
        t = squash(inner())
        return f"**{t}**" if t else ""
    if tag in ("em", "i"):
        t = squash(inner())
        return f"*{t}*" if t else ""
    if tag == "sup":
        t = squash(inner())
        return f"[{t}]" if t else ""
    if tag == "a":
        t = squash(inner())
        href = el.attrs.get("href") or ""
        if not t:
            return ""
        if not href or href == t:
            return t
        return f"[{t}]({href})"
    if el.has("num"):
        t = squash(inner())
        return f"{t}. " if t else ""
    if tag == "time":
        return inner()
    return inner()


# ----------------------------------------------------------------------------- blocks

def blocks(el: El, leave_out: "El | None" = None) -> list[str]:
    """An element's children as Markdown blocks: runs of inline content become paragraphs."""
    out: list[str] = []
    buf: list[str] = []

    def flush():
        t = squash_keep_breaks("".join(buf))
        buf.clear()
        if t:
            out.append(t)

    for k in el.kids:
        if isinstance(k, str):
            buf.append(k)
        elif k is leave_out or skipped(k):
            continue
        elif is_block(k) or special(k):
            flush()
            out.extend(block(k))
        else:
            buf.append(inline(k))
    flush()
    return out


def squash_keep_breaks(s: str) -> str:
    lines = [squash(line) for line in s.split("\n")]
    return "\n".join(line for line in lines if line).strip()


SPECIAL = {"callout", "cards", "card-link", "facts", "tabs", "box", "cols", "mock", "timeline", "release",
           "cl-month", "cl-kind", "announce", "actions", "checklist", "steps", "words", "table-wrap", "verdict"}


def special(el: El) -> bool:
    return bool(el.classes & SPECIAL)


def block(el: El) -> list[str]:
    tag, c = el.tag, el.classes
    if m := re.fullmatch(r"h([1-6])", tag):
        t = squash(inline(el))
        if tag == "h1":  # the page's own title is the Markdown's first line; page() leaves out a body h1 that repeats it
            return [f"**{plain(el)}**"] if t else []
        return [f"{'#' * int(m.group(1))} {t}"] if t else []
    if tag == "p":
        t = squash_keep_breaks(inline(el))
        return [t] if t else []
    if tag == "hr":
        return ["---"]
    if tag == "pre":
        return [fence("", text(el))]
    if "code" in c and tag == "div":
        code = el.find(lambda e: e.tag == "pre")
        lang = el.attrs.get("data-lang") or ""
        return [fence({"prompt": "text", "log": "text", "text-comments": "text"}.get(lang, lang), text(code) if code else "")]
    if tag == "figure" and "figure" in c:
        svg = el.find(lambda e: e.tag == "svg")
        label = squash(svg.attrs.get("aria-label", "")) if svg else ""
        cap = el.find(lambda e: e.tag == "figcaption")
        out = [f"*Diagram: {label}*"] if label else []
        if cap is not None:
            out += blocks(cap)
        return out
    if tag == "figure" and "shot" in c:
        img = el.find(lambda e: e.tag == "img")
        alt = squash(img.attrs.get("alt", "")) if img else ""
        cap = el.find(lambda e: e.tag == "figcaption")
        out = [f"*Screenshot: {alt}*"] if alt else []
        if cap is not None:
            out += blocks(cap)
        return out
    if "mock" in c:
        note = el.find(lambda e: e.has("mock-note"))
        return ["*An illustration of the Ask page" + (f": {squash(inline(note)).rstrip('.')}." if note else ".") + "*"]
    if "callout" in c:
        title = el.find(lambda e: e.has("callout-title"))
        parts = ([f"**{plain(title)}**"] if title is not None else []) + blocks(el, leave_out=title)
        return [quote("\n\n".join(parts))]
    if "cards" in c:
        items = []
        for a in el.find_all(lambda e: e.tag == "a" and e.has("card-link")):
            b = a.find(lambda e: e.tag == "b")
            spans = [k for k in a.kids if isinstance(k, El) and k.tag == "span" and not skipped(k)]
            name = plain(b) if b else ""
            what = squash(inline(spans[0])) if spans else ""
            items.append(f"- [{name}]({a.attrs.get('href', '')})" + (f": {what}" if what else ""))
        return ["\n".join(items)] if items else []
    if "card-link" in c:
        b = el.find(lambda e: e.tag == "b")
        return [f"- [{plain(b) if b else ''}]({el.attrs.get('href', '')})"]
    if "verdict" in c:  # the Security page's verdicts: "**Ask: Secure on every check**", then the rest
        head = el.find(lambda e: e.has("v-head"))
        name = el.find(lambda e: e.has("v-name"))
        word = el.find(lambda e: e.has("v-word"))
        lead = f"**{plain(name)}: {plain(word)}**" if name is not None and word is not None else ""
        return ([lead] if lead else []) + blocks(el, leave_out=head)
    if "facts" in c:
        items = []
        for f in el.find_all(lambda e: e.has("fact")):
            b = f.find(lambda e: e.tag == "b")
            s = f.find(lambda e: e.tag == "span")
            items.append(f"- **{plain(b) if b else ''}** {words(s) if s else ''}".rstrip())
        return ["\n".join(items)] if items else []
    if "actions" in c:
        links = [f"[{words(a)}]({a.attrs.get('href', '')})" for a in el.find_all(lambda e: e.tag == "a")]
        return [" · ".join(links)] if links else []
    if "announce" in c:
        t = words(el)
        return [f"New: [{t}]({el.attrs.get('href', '')})"] if t else []
    if "tabs" in c:
        out = []
        for p in el.find_all(lambda e: e.has("tab-panel")):
            label = p.attrs.get("data-label") or p.attrs.get("data-tab") or ""
            out.append(f"**{label}**")
            out += blocks(p)
        return out
    if "box" in c:
        title = el.find(lambda e: e.has("box-title"))
        return ([f"**{plain(title)}**"] if title is not None else []) + blocks(el, leave_out=title)
    if "timeline" in c:
        out = []
        for month in el.find_all(lambda e: e.has("cl-month")):
            h = month.find(lambda e: e.tag == "h2")
            out.append(f"## {squash(inline(h))}" if h else "")
            for r in month.find_all(lambda e: e.has("release")):
                out += release(r)
        return [b for b in out if b]
    if "checklist" in c:
        items = []
        for label in el.find_all(lambda e: e.tag == "label"):
            items.append("- [ ] " + squash(inline(label)))
        return ["\n".join(items)] if items else blocks(el)
    if tag in ("ul", "ol"):
        return [listing(el)]
    if tag == "dl":
        rows = []
        term = None
        for k in el.kids:
            if not isinstance(k, El) or skipped(k):
                continue
            if k.tag == "dt":
                term = squash(inline(k))
            elif k.tag == "dd":
                rows.append(f"- **{term}**: {squash(inline(k))}" if term else f"- {squash(inline(k))}")
                term = None
            elif k.tag == "div":  # <div><dt/><dd/></div>
                dt = k.find(lambda e: e.tag == "dt")
                dd = k.find(lambda e: e.tag == "dd")
                if dt is not None and dd is not None:
                    rows.append(f"- **{squash(inline(dt))}**: {squash(inline(dd))}")
        return ["\n".join(rows)] if rows else []
    if tag == "table":
        return [table(el)]
    if tag == "details":
        summary = el.find(lambda e: e.tag == "summary")
        head = ""
        if summary is not None:
            small = summary.find(lambda e: e.tag == "small")
            main = squash("".join(inline(k) for k in summary.kids if k is not small))
            head = f"**{main}**" + (f" ({squash(inline(small))})" if small is not None and squash(inline(small)) else "")
        return ([head] if head else []) + blocks(el, leave_out=summary)
    if tag == "blockquote":
        return [quote("\n\n".join(blocks(el)))]
    return blocks(el)


def release(r: El) -> list[str]:
    """One release of the changelog: its title with the date and version, the summary, the changes."""
    h = r.find(lambda e: e.tag == "h3")
    when = r.find(lambda e: e.tag == "time")
    ver = r.find(lambda e: e.has("version"))
    out = [f"### {squash(inline(h)) if h else ''}"
           + (f" ({squash(text(when))}" if when is not None else "")
           + (f", version {squash(text(ver))})" if ver is not None else (")" if when is not None else ""))]
    summary = r.find(lambda e: e.has("release-summary"))
    if summary is not None:
        out.append(squash(inline(summary)))
    for kind in r.find_all(lambda e: e.has("cl-kind")):
        h4 = kind.find(lambda e: e.tag == "h4")
        ul = kind.find(lambda e: e.tag == "ul")
        out.append(f"**{plain(h4) if h4 else ''}**")
        if ul is not None:
            out.append(listing(ul))
    upd = r.find(lambda e: e.has("release-update"))
    if upd is not None:
        b = upd.find(lambda e: e.tag == "b")
        rest = squash("".join(inline(k) for k in upd.kids if k is not b))
        out.append(f"**{plain(b) if b else ''}:** {rest}")
    return [b for b in out if b]


def listing(el: El) -> str:
    """A list, with what an item holds below its first line indented under it."""
    items = []
    n = 0
    for li in el.kids:
        if not isinstance(li, El) or li.tag != "li" or skipped(li):
            continue
        parts = blocks(li)
        if not parts:
            continue
        n += 1
        mark = f"{n}." if el.tag == "ol" else "-"
        pad = " " * (len(mark) + 1)
        first = f"{mark} " + parts[0].replace("\n", "\n" + pad)
        items.append("\n\n".join([first] + ["\n".join(pad + line if line else "" for line in b.split("\n")) for b in parts[1:]]))
    return ("\n\n" if any("\n\n" in it for it in items) else "\n").join(items)


def quote(s: str) -> str:
    return "\n".join("> " + line if line else ">" for line in s.split("\n"))


def table(el: El) -> str:
    rows = []
    for tr in el.find_all(lambda e: e.tag == "tr"):
        cells = [k for k in tr.kids if isinstance(k, El) and k.tag in ("td", "th")]
        rows.append(([squash(cell_text(c)).replace("|", "\\|") for c in cells], all(c.tag == "th" for c in cells)))
    if not rows:
        return ""
    width = max(len(r) for r, _ in rows)
    head, body = (rows[0][0], rows[1:]) if rows[0][1] else ([""] * width, rows)
    head = head + [""] * (width - len(head))
    out = ["| " + " | ".join(head) + " |", "|" + "|".join(" --- " for _ in head) + "|"]
    for r, _ in body:
        r = r + [""] * (width - len(r))
        out.append("| " + " | ".join(r) + " |")
    return "\n".join(out)


def cell_text(el: El) -> str:
    """A table cell on one line: its paragraphs and list items joined."""
    parts = []
    for b in blocks(el):
        parts.append(b.replace("\n", "; "))
    return " ".join(parts)


def fence(lang: str, code: str) -> str:
    code = code.strip("\n")
    ticks = "````" if "```" in code else "```"
    return f"{ticks}{lang}\n{code}\n{ticks}"


# ----------------------------------------------------------------------------- a page

def page(meta: dict, body: str, url: str = "") -> str:
    """A whole page: its title, lead, then the body."""
    out = [f"# {meta['title']}"]
    if meta.get("lead"):
        out.append(re.sub(r"\s+", " ", meta["lead"]).strip())
    if url:
        out.append(f"Page: {url}")
    out += [b for b in blocks(parse(body)) if b != f"**{meta['title']}**"]
    text_ = "\n\n".join(b for b in out if b.strip())
    text_ = re.sub(r"\n{3,}", "\n\n", text_)
    return text_.strip() + "\n"
