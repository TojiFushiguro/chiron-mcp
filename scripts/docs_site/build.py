#!/usr/bin/env python3
"""Builds the Ask docs site: docs/site/*.html, from the pages in scripts/docs_site/pages/.

    python3 scripts/docs_site/build.py            # rewrite the site
    python3 scripts/docs_site/build.py --check    # exit 1 if the site on disk is not what this builds,
                                                  # or if a link inside it leads nowhere

A page is an HTML fragment with a few lines of front matter (its title and lead).
The builder adds the frame around it (top bar, the list of pages, "on this page", the
previous and next links), turns ```fenced``` blocks into code blocks with a Copy button and
`backticks` into inline code, gives every heading an anchor, fills the {{includes}} (the
diagrams and the tables that come from code: includes.py) and writes the search index.

Every page is also turned into Markdown (markdown.py), and two text files hold the whole site
for AI assistants: llms.txt (a list of the pages) and
llms-full.txt (every page, in reading order). The screenshots in img/ are copied in as they
are; screenshots.mjs takes them again.

The site is plain files: no server, no libraries, nothing loaded from elsewhere. Open
docs/site/index.html in a browser, or serve the folder from anywhere.
"""
from __future__ import annotations

import html
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent
OUT = ROOT / "docs" / "site"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "how_page"))  # the diagrams of the "How Ask works" page

import includes  # noqa: E402
import markdown  # noqa: E402

SITE = "Ask docs"

# The pages, in reading order, under the headings of the list on the left.
NAV = [
    ("Start here", ["index", "what-ask-is", "using-ask", "how-it-works", "accuracy", "security"]),
    ("Bring it to your site", ["before-you-start", "models", "setup", "full-stack"]),
    ("Run it", ["running", "updating", "code-tool", "permissions", "troubleshooting"]),
    ("Reference", ["settings", "words", "changelog"]),
]
ORDER = [slug for _, slugs in NAV for slug in slugs]

ICONS = {
    "search": '<svg viewBox="0 0 20 20" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><circle cx="9" cy="9" r="5.6"/><path d="m13.4 13.4 3.4 3.4"/></svg>',
    "menu": '<svg viewBox="0 0 20 20" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M3.5 6h13M3.5 10h13M3.5 14h13"/></svg>',
    "sun": '<svg class="i-sun" viewBox="0 0 20 20" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true"><circle cx="10" cy="10" r="3.4"/><path d="M10 2.6v1.8M10 15.6v1.8M2.6 10h1.8M15.6 10h1.8M4.8 4.8l1.3 1.3M13.9 13.9l1.3 1.3M4.8 15.2l1.3-1.3M13.9 6.1l1.3-1.3"/></svg>',
    "moon": '<svg class="i-moon" viewBox="0 0 20 20" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M16.2 11.9A6.6 6.6 0 0 1 8.1 3.8a6.6 6.6 0 1 0 8.1 8.1z"/></svg>',
    "arrow": '<svg viewBox="0 0 20 20" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 10h12M11 5l5 5-5 5"/></svg>',
    "back": '<svg viewBox="0 0 20 20" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M16 10H4M9 5l-5 5 5 5"/></svg>',
    "copy": '<svg class="i-copy" viewBox="0 0 20 20" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" aria-hidden="true"><rect x="7" y="7" width="9.500" height="9.500" rx="2"/><path d="M13 7V5.500A1.500 1.500 0 0 0 11.500 4h-6A1.500 1.500 0 0 0 4 5.500v6A1.500 1.500 0 0 0 5.500 13H7"/></svg>',
    "check": '<svg class="i-check" viewBox="0 0 20 20" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m4.500 10.500 3.500 3.500 7.500-8"/></svg>',
}



# ----------------------------------------------------------------------------- one page

def front_matter(text: str) -> tuple[dict, str]:
    if not text.startswith("---\n"):
        raise SystemExit("a page must start with its front matter (--- lines)")
    head, _, body = text[4:].partition("\n---\n")
    meta = {}
    for line in head.splitlines():
        if line.strip():
            key, _, value = line.partition(":")
            meta[key.strip()] = value.strip()
    return meta, body


def slugify(text: str) -> str:
    s = re.sub(r"<[^>]+>", "", text)
    s = html.unescape(s).lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s or "section"


COMMENT_LANGS = {"bash", "sh", "env", "nginx", "apache", "caddy", "yaml", "python", "powershell", "text-comments"}


def code_block(lang: str, title: str, body: str) -> str:
    """A fenced block as a code block with a label and a Copy button; comments are dimmed and,
    in a settings file, the names stand out."""
    lines = []
    for raw in body.split("\n"):
        line = html.escape(raw, quote=False)
        if lang in COMMENT_LANGS and re.match(r"\s*#", raw):
            line = f'<span class="c">{line}</span>'
        elif lang == "env":
            m = re.match(r"([A-Z][A-Z0-9_]*)(=)(.*)$", raw)
            if m:
                line = f'<span class="k">{m.group(1)}</span>=<span class="v">{html.escape(m.group(3), quote=False)}</span>'
        elif lang in ("bash", "sh") and " # " in raw and not raw.lstrip().startswith("#"):
            a, _, b = raw.partition(" # ")
            line = f'{html.escape(a, quote=False)} <span class="c"># {html.escape(b, quote=False)}</span>'
        lines.append(line)
    label = title or {"bash": "Terminal", "sh": "Terminal", "env": ".env", "text": "", "tsx": "TypeScript", "js": "Browser console",
                      "python": "Python", "yaml": "YAML", "nginx": "nginx", "apache": "Apache", "caddy": "Caddy", "prompt": "Prompt",
                      "powershell": "PowerShell", "log": "Log"}.get(lang, lang)
    cls = " wrap" if lang in ("prompt", "log") else ""
    return (f'<div class="code{cls}" data-lang="{html.escape(lang)}"><div class="code-head"><span class="code-label">{html.escape(label)}</span>'
            f'<button class="copy" type="button" aria-label="Copy this block">{ICONS["copy"]}{ICONS["check"]}<span class="label">Copy</span></button></div>'
            f'<pre><code>{chr(10).join(lines)}</code></pre></div>')


FENCE = re.compile(r"^[ \t]*```([\w.-]*)(?:[ \t]+title=\"([^\"]*)\")?[ \t]*\n(.*?)\n[ \t]*```[ \t]*$", re.M | re.S)
INLINE = re.compile(r"`([^`\n]+)`")
INCLUDE = re.compile(r"\{\{([a-z0-9_]+)(?::([^}]*))?\}\}")
HEADING = re.compile(r"<h([23])((?:\s[^>]*)?)>(.*?)</h\1>", re.S)


def dedent(block: str) -> str:
    lines = block.split("\n")
    pad = min((len(l) - len(l.lstrip()) for l in lines if l.strip()), default=0)
    return "\n".join(l[pad:] for l in lines)


def render(body: str, slug: str) -> tuple[str, list]:
    blocks: list[str] = []
    # a piece shared by several pages: pages/_name.html, read in before anything else
    body = re.sub(r"\{\{partial:([a-z0-9_-]+)\}\}", lambda m: (HERE / "pages" / f"_{m.group(1)}.html").read_text(), body)

    def keep(m):
        blocks.append(code_block(m.group(1) or "text", m.group(2) or "", dedent(m.group(3))))
        return f"\x00{len(blocks) - 1}\x00"

    body = FENCE.sub(keep, body)
    body = INLINE.sub(lambda m: f"<code>{html.escape(m.group(1), quote=False)}</code>", body)
    body = re.sub(r"\x00(\d+)\x00", lambda m: blocks[int(m.group(1))], body)

    def fill(m):
        name, arg = m.group(1), m.group(2)
        fn = getattr(includes, name, None)
        if fn is None:
            raise SystemExit(f"{slug}: no include named {name}")
        return fn(arg) if arg is not None else fn()

    body = INCLUDE.sub(fill, body)

    # a row of figures with a long one ("235 of 236") stacks on a phone, where two columns would
    # break it over two lines; rows of short figures keep their two columns
    def facts(m):
        figures = re.findall(r'<div class="fact"><b>([^<]*)</b>', m.group(0))
        return m.group(0).replace('<div class="facts">', '<div class="facts long">', 1) if max(map(len, figures), default=0) > 5 else m.group(0)
    body = re.sub(r'<div class="facts">.*?\n</div>', facts, body, flags=re.S)

    # short inline code (a flag, a file name) never breaks inside itself: "--dataset" stays whole
    body = "".join(part if part.startswith("<pre") else re.sub(r"<code>([^<\s]{1,32})</code>", r'<code class="nb">\1</code>', part)
                   for part in re.split(r"(<pre[\s\S]*?</pre>)", body))

    toc: list[tuple[int, str, str]] = []
    seen: set[str] = set()

    def head(m):
        level, attrs, inner = int(m.group(1)), m.group(2) or "", m.group(3)
        idm = re.search(r'\bid="([^"]+)"', attrs)
        hid = idm.group(1) if idm else slugify(inner)
        base, n = hid, 2
        while hid in seen:
            hid, n = f"{base}-{n}", n + 1
        seen.add(hid)
        if not idm:
            attrs += f' id="{hid}"'
        plain = re.sub(r"<[^>]+>", "", inner).strip()
        if "data-notoc" not in attrs:
            toc.append((level, hid, plain))
        return (f'<h{level}{attrs}>{inner}<a class="anchor" href="#{hid}" aria-label="Link to this section: {html.escape(plain, quote=True)}">#</a>'
                f'</h{level}>')

    body = HEADING.sub(head, body)
    return body, toc


def text_of(fragment: str) -> str:
    s = re.sub(r"<(script|style|svg)\b.*?</\1>", " ", fragment, flags=re.S)
    s = re.sub(r'<button class="copy".*?</button>', " ", s, flags=re.S)
    s = re.sub(r'<a class="anchor".*?</a>', " ", s, flags=re.S)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def sections(slug: str, title: str, lead: str, body: str) -> list[dict]:
    """The page cut at its headings, for the search index."""
    out = [{"p": slug, "t": title, "h": "", "a": "", "x": lead}]
    parts = re.split(r'(<h[23][^>]*\bid="[^"]+"[^>]*>.*?</h[23]>)', body, flags=re.S)
    out[0]["x"] = (lead + " " + text_of(parts[0])).strip()
    for i in range(1, len(parts), 2):
        hid = re.search(r'\bid="([^"]+)"', parts[i]).group(1)
        out.append({"p": slug, "t": title, "h": text_of(parts[i]), "a": hid, "x": text_of(parts[i + 1]) if i + 1 < len(parts) else ""})
    return out


# ----------------------------------------------------------------------------- the frame

def nav_html(pages: dict, current: str) -> str:
    o = []
    for group, slugs in NAV:
        o.append(f'<div class="nav-group"><p class="nav-title">{html.escape(group)}</p><ul>')
        for slug in slugs:
            p = pages[slug]
            cur = ' aria-current="page"' if slug == current else ""
            o.append(f'<li><a href="{slug}.html"{cur}>{html.escape(p["meta"].get("nav") or p["meta"]["title"])}</a></li>')
        o.append("</ul></div>")
    return "".join(o)


def toc_html(toc: list) -> str:
    if len([t for t in toc if t[0] == 2]) < 2:
        return ""
    o = ['<nav class="toc" aria-label="On this page"><p class="toc-title">On this page</p><ul>']
    for level, hid, text in toc:
        o.append(f'<li class="l{level}"><a href="#{hid}">{html.escape(text)}</a></li>')
    o.append("</ul></nav>")
    return "".join(o)


def pager(pages: dict, slug: str) -> str:
    i = ORDER.index(slug)
    prev = ORDER[i - 1] if i > 0 else None
    nxt = ORDER[i + 1] if i + 1 < len(ORDER) else None
    o = ['<nav class="pager" aria-label="Previous and next page">']
    o.append(f'<a class="prev" href="{prev}.html"><span>{ICONS["back"]}Previous</span><b>{html.escape(pages[prev]["meta"]["title"])}</b></a>' if prev else "<span></span>")
    o.append(f'<a class="next" href="{nxt}.html"><span>Next{ICONS["arrow"]}</span><b>{html.escape(pages[nxt]["meta"]["title"])}</b></a>' if nxt else "<span></span>")
    o.append("</nav>")
    return "".join(o)


THEME_BOOT = ("<script>(function(){try{var q=new URLSearchParams(location.search).get('theme');var t=q||localStorage.getItem('ask-docs-theme');"
              "if(t==='dark'||t==='light')document.documentElement.setAttribute('data-theme',t);}catch(e){}})();</script>")


def frame(pages: dict, slug: str) -> str:
    p = pages[slug]
    meta, body, toc = p["meta"], p["body"], p["toc"]
    title = meta["title"]
    home = slug == "index"
    doc_title = SITE if home else f"{title} · {SITE}"
    desc = html.escape(meta.get("lead", ""), quote=True)
    lead = INLINE.sub(lambda m: "<code>" + html.escape(m.group(1), quote=False) + "</code>", meta.get("lead", ""))
    # a page opens with its title and its lead, nothing above them (no group label, no buttons)
    head = "" if home else ('<header class="page-head">'
                            f'<h1>{html.escape(title)}</h1>'
                            + (f'<p class="lead">{lead}</p>' if lead else "") + "</header>")
    wide = meta.get("layout") == "wide"
    toc_block = "" if home or wide else toc_html(toc)
    if wide and len([t for t in toc if t[0] == 2]) > 1:
        head += ('<nav class="toc-inline" aria-label="On this page"><p class="toc-title">On this page</p><ol>'
                 + "".join(f'<li><a href="#{hid}">{html.escape(text)}</a></li>' for level, hid, text in toc if level == 2) + "</ol></nav>")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(doc_title)}</title>
<meta name="description" content="{desc}">
{THEME_BOOT}
<link rel="stylesheet" href="assets/docs.css">
</head>
<body class="{'home' if home else 'page'}{'' if toc_block else ' no-toc'}{' wide' if wide else ''}" data-page="{slug}">
<a class="skip" href="#content">Skip to the page</a>
<header class="top">
  <button class="icon-btn nav-toggle" type="button" aria-label="Show the list of pages" aria-expanded="false">{ICONS['menu']}</button>
  <button class="search-open" type="button" aria-label="Search the docs">{ICONS['search']}<span>Search the docs</span><kbd class="search-key">&#8984;K</kbd></button>
  <div class="top-right">
    <a class="top-link" href="how-it-works.html"{' aria-current="page"' if slug == "how-it-works" else ""}>How it works</a>
    <a class="top-link" href="setup.html"{' aria-current="page"' if slug == "setup" else ""}>Set it up</a>
    <a class="top-link" href="changelog.html"{' aria-current="page"' if slug == "changelog" else ""}>Changelog</a>
    <button class="icon-btn theme-toggle" type="button" aria-label="Switch between light and dark">{ICONS['sun']}{ICONS['moon']}</button>
  </div>
</header>
<div class="shell">
  <nav class="side" aria-label="All pages">{nav_html(pages, slug)}</nav>
  <main id="content" class="content">
    <article>
{head}
{body}
    </article>
{pager(pages, slug)}
    <footer class="foot"><p>Ask is an add-on for Chiron. These pages are built from <code>scripts/docs_site</code> in the chiron-mcp repository and describe the code they ship with.</p><p class="foot-links"><a href="changelog.html">Changelog</a><a href="security.html">Security</a><a href="#content">Back to top</a></p></footer>
  </main>
  {toc_block}
</div>
<div class="scrim" hidden></div>
<div class="search" role="dialog" aria-modal="true" aria-label="Search the docs" hidden>
  <div class="search-box">
    <label class="search-field">{ICONS['search']}<input type="search" placeholder="Search the docs" autocomplete="off" spellcheck="false" aria-label="Search the docs"><kbd>esc</kbd></label>
    <div class="search-results" role="listbox" aria-label="Results"></div>
    <p class="search-hint"><span><kbd>&uarr;</kbd><kbd>&darr;</kbd> to move</span><span><kbd>enter</kbd> to open</span><span><kbd class="search-key">&#8984;K</kbd> or <kbd>/</kbd> opens search on any page</span></p>
  </div>
</div>
<div class="zoom" role="dialog" aria-modal="true" aria-label="At full size" hidden><button class="zoom-close" type="button" aria-label="Close">Close</button><div class="zoom-body"></div></div>
<script src="assets/docs.js"></script>
</body>
</html>
"""


# ----------------------------------------------------------------------------- the site

def load_pages() -> dict:
    """Every page: its front matter, its body as HTML, its headings, and itself as Markdown."""
    pages: dict = {}
    for slug in ORDER:
        src = HERE / "pages" / f"{slug}.html"
        meta, raw = front_matter(src.read_text())
        body, toc = render(raw, slug)
        pages[slug] = {"meta": meta, "body": body, "toc": toc, "md": markdown.page(meta, body)}
    return pages


def build() -> dict[str, str | bytes]:
    pages = load_pages()
    files: dict[str, str | bytes] = {}
    index: list[dict] = []
    for slug in ORDER:
        files[f"{slug}.html"] = frame(pages, slug)
        index += sections(slug, pages[slug]["meta"]["title"], pages[slug]["meta"].get("lead", ""), pages[slug]["body"])
    files["assets/docs.css"] = (HERE / "theme.css").read_text()
    files["assets/docs.js"] = (HERE / "app.js").read_text()
    files["assets/search-index.js"] = "window.ASK_DOCS_INDEX = " + json.dumps(index, ensure_ascii=False, separators=(",", ":")) + ";\n"
    for picture in sorted((HERE / "img").glob("*.webp")):
        files[f"img/{picture.name}"] = picture.read_bytes()
    files["llms.txt"], files["llms-full.txt"] = for_ai(pages)
    return files


def for_ai(pages: dict) -> tuple[str, str]:
    """llms.txt, the list of pages for an AI assistant, and llms-full.txt, every page as Markdown in reading order."""
    about = pages["index"]["meta"]["lead"]
    short = ["# Ask docs", "",
             f"> {about}", "",
             "Ask is an add-on for Chiron: people ask about a dataset in plain words and get answers built by Chiron's own "
             "query engine, with their own permissions. Every page below is HTML; llms-full.txt holds them all as Markdown.", ""]
    for group, slugs in NAV:
        short += [f"## {group}", ""]
        short += [f"- [{pages[s]['meta'].get('nav') or pages[s]['meta']['title']}]({s}.html): {pages[s]['meta'].get('lead', '')}" for s in slugs]
        short.append("")
    short += ["## Optional", "", "- [Every page in one file](llms-full.txt): the whole of these docs as Markdown, in reading order.", ""]
    full = ["# Ask docs: every page in one file", "",
            f"> {about}", "",
            "The pages of the Ask docs, in reading order, as Markdown: " + ", ".join(
                pages[s]["meta"].get("nav") or pages[s]["meta"]["title"] for s in ORDER) + ".", ""]
    for s in ORDER:
        full += ["---", "", pages[s]["md"].rstrip(), ""]
    return "\n".join(short), "\n".join(full)


def broken_links(files: dict) -> list[str]:
    """Links inside the site that lead to no page, no heading on it or no file, and pictures that are not there."""
    ids = {name: set(re.findall(r'\bid="([^"]+)"', text)) for name, text in files.items() if name.endswith(".html")}
    bad = []
    for name, text in files.items():
        if not name.endswith(".html"):
            continue
        for href in re.findall(r'\bhref="([^"]+)"', text):
            if re.match(r"(https?:|mailto:|assets/)", href):
                continue
            target, _, anchor = href.partition("#")
            target = target or name
            if target in files and target not in ids and not anchor:
                continue  # a file of the site that is not a page (llms-full.txt)
            if target not in ids:
                bad.append(f"{name}: {href} (no such page)")
            elif anchor and anchor not in ids[target]:
                bad.append(f"{name}: {href} (no such heading)")
        for src in re.findall(r'\bsrc="([^"]+)"', text):
            if not re.match(r"(https?:|data:)", src) and src not in files:
                bad.append(f"{name}: {src} (no such file)")
    return bad


def main() -> int:
    files = build()
    bad = broken_links(files)
    if "--check" in sys.argv:
        def same(n, content):
            path = OUT / n
            return path.exists() and (path.read_bytes() == content if isinstance(content, bytes) else path.read_text() == content)
        stale = [n for n, content in files.items() if not same(n, content)]
        extra = [str(p.relative_to(OUT)) for p in OUT.rglob("*") if p.is_file() and str(p.relative_to(OUT)) not in files] if OUT.exists() else []
        for line in bad:
            print("broken link:", line)
        print("docs/site is up to date" if not stale and not extra else f"docs/site differs from what scripts/docs_site builds ({', '.join(stale + extra)}): run build.py")
        return 0 if not stale and not extra and not bad else 1
    for name, content in files.items():
        path = OUT / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content)
    for line in bad:
        print("broken link:", line)
    print(f"{OUT}: {len([n for n in files if n.endswith('.html')])} pages, {sum(len(t) for t in files.values()) // 1024} KB")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
