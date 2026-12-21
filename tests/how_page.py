"""The "How Ask works" page: built by scripts/how_page, served at /how, linked from the new
chat area, and general (it names no site and loads nothing from elsewhere).

Offline: no database, no model.

    .venv/bin/python tests/how_page.py

Exit code 0 means every check held.
"""

import os
import re
import subprocess
import sys
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)
os.environ.setdefault("CHIRON_MCP_USERNAME", "tester")
os.environ["CHIRON_MCP_STATE_DIR"] = tempfile.mkdtemp(prefix="how-page-")

from chiron_mcp import webapp as W  # noqa: E402

fails: list[str] = []


def check(label: str, cond: bool, detail: str = "") -> None:
    print(f"{'PASS' if cond else 'FAIL'}  {label}  {str(detail)[:160]}")
    if not cond:
        fails.append(label)


page = (W.WEBUI / "how.html").read_text()
built = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "how_page", "build.py"), "--check"],
                       capture_output=True, text=True)
check("the page on disk is what scripts/how_page builds", built.returncode == 0, built.stdout.strip() or built.stderr.strip())
check("it opens with the answer to the main question", "Permissions are checked by code. The AI checks nothing." in page)
ids = ["one", "map", "layers", "model", "gates", "stores", "after", "words", "follows", "tokens"]
check("every section is there", all(f'id="{i}"' in page for i in ids), [i for i in ids if f'id="{i}"' not in page])
check("with its five diagrams", page.count("<svg ") == 5, page.count("<svg "))
named = re.findall(r"(?i)genoquery|pcgc|oblix|apache|\bmy mac\b", page)
check("it names no site", not named, named[:5])
outside = re.findall(r"""(?i)<(?:script|link|img|iframe)[^>]+(?:src|href)=["']https?:""", page)
check("it loads nothing from elsewhere", not outside, outside[:3])
check("the reader's own access comes from /whoami, escaped before it is shown",
      "fetch('whoami'" in page and "esc(u.name || u.username)" in page and "esc(d.name)" in page)

srv = ThreadingHTTPServer(("127.0.0.1", 0), W.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
try:
    with urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/how", timeout=10) as resp:
        body, ctype, cache = resp.read().decode(), resp.headers.get("Content-Type", ""), resp.headers.get("Cache-Control", "")
    check("the Ask server serves it at /how", resp.status == 200 and body == page and ctype.startswith("text/html"), ctype)
    check("never from a browser's old copy", "no-store" in cache, cache)
finally:
    srv.shutdown()

index = (W.WEBUI / "index.html").read_text()
link = re.search(r'<a href="docs/" target="_blank" rel="noopener">Learn more about Ask</a>', index)
check("the new chat area's 'Learn more about Ask' opens Ask's docs, in a new tab (this page stays at /how)",
      bool(link) and "const how = el('p', 'how');" in index)
# (the line sits under the Try box, with the group line, since the 20 Dec redesign)
line = index[index.index("const how = el('p', 'how');"):index.index("lines.appendChild(how);")]
check("in one short, plain line", "Curious how it works?" in line and "not the AI" not in line and len(re.sub(r"<[^>]+>", "", line)) < 400)

print(f"\n{'ALL PASS' if not fails else str(len(fails)) + ' FAILED: ' + ', '.join(fails)}")
sys.exit(1 if fails else 0)
