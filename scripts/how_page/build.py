#!/usr/bin/env python3
"""Builds chiron_mcp/webui/how.html, the "How Ask works" page the Ask server serves at /how:
five diagrams drawn as inline SVG (svgkit.py, fig0..fig4.py) and the text around them (page.py).

    python3 scripts/how_page/build.py            # rewrite the page
    python3 scripts/how_page/build.py --check    # exit 1 if the page on disk is not what this builds

The page is general: it names no site, and reads the one thing that differs per person (who
the server says they are, and their access) from /whoami when it opens.
"""
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import page  # noqa: E402

OUT = HERE.parent.parent / "chiron_mcp" / "webui" / "how.html"
css = (HERE / "style.css").read_text()
doc = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">\n'
       f'<title>How Ask works</title><style>\n{css}</style></head><body>\n{page.body()}\n</body></html>\n')
if "--check" in sys.argv:
    same = OUT.exists() and OUT.read_text() == doc
    print("how.html is up to date" if same else "how.html differs from what scripts/how_page builds: run build.py")
    raise SystemExit(0 if same else 1)
OUT.write_text(doc)
print(OUT, len(doc))
