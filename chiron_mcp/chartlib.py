"""Lighter interactive charts: the big libraries every chart carries, kept once.

An interactive chart the code tool makes (coderun.py) is one HTML file with its libraries
inside it: plotly.js alone is 4.6 MB from Python and 3.7 MB from R (with jQuery,
htmlwidgets, crosstalk and a small polyfill beside it). Five charts made a chat of about
20 MB, sent again every time the chat was opened, and the server kept every copy.

Here a chart's library scripts are taken out when its files are kept, each replaced by a
marker that names it by its SHA-256, and each library is kept once, in a folder of its own.
Only scripts that are byte for byte one of the libraries the code boxes ship (KNOWN) are
ever taken out: a chart's own scripts, and anything a run made, stay where they are.

The Ask page puts them back as it shows a chart (the chart's own small file, and each
library fetched once and cached), and the chart runs in its locked frame as before.
full() puts them back on the server, for a chart shown any other way.

The libraries' folder is CHIRON_MCP_CODE_LIBS (the web server's state folder, code-libs).
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from pathlib import Path

# The library scripts the code boxes put in a chart (sandbox/python, sandbox/r), by the
# SHA-256 of the script's text: what it is, and its length (only scripts that long are hashed).
KNOWN = {
    "6d21266ce1bd7d9e5ab4e115989c70c20de0382fd973a8f26ab58619eba4d603": ("plotly.js 2.35.2 (Python plotly 5.24.1)", 4558696),
    "c32ca5c54fb5978975a7d7f669c8bd40a0acfb8e37c09e92d6126f119f5385e1": ("plotly.js 2.11.1 (R plotly 4.10.4)", 3665833),
    "03378a725b68b791419d83f47f10ff7ca5819c7d9d1dadba9edd26ef2ce588fd": ("jQuery 3.6.1 (R)", 89037),
    "56288752cfa1613e53ced81ac2769ba23674feebf32cbd171ff5f22a747077e9": ("plotly's htmlwidget (R plotly 4.10.4)", 33758),
    "4578d2a0732228ac3381eb2b3dfd81d30dc1d8000beb96a1b20e4f2088b2b9a4": ("htmlwidgets.js (R)", 33190),
    "d95dda2a9a0ac6d74f2a473074b9d613b5a43a83b1dbc8590c247d9da1e22b3b": ("typedarray polyfill (R)", 22444),
    "abd7f07e2e8acbe5ba7aa3dc76712efaece662fb65560fbbcb3e8fb1df66b2e9": ("crosstalk (R)", 18925),
}
LENGTHS = {n for _, n in KNOWN.values()}

# a script element as the HTML parser reads one: its attributes, and its text up to </script>
SCRIPT = re.compile(rb"<script\b([^>]*)>(.*?)</script>", re.S | re.I)
# the marker a library leaves: the script's own attributes, then data-ask-lib="<sha256>"
MARKER = re.compile(rb'<script([^>]*?) data-ask-lib="([0-9a-f]{64})"></script>')
SHA = re.compile(r"[0-9a-f]{64}")


def libs_dir() -> Path | None:
    d = os.environ.get("CHIRON_MCP_CODE_LIBS")
    return Path(d) if d else None


def _keep_lib(folder: Path, sha: str, text: bytes) -> bool:
    """Keep one library in the folder (once), written whole before any chart names it."""
    path = folder / f"{sha}.js"
    try:
        if path.read_bytes() == text:
            return True
    except OSError:
        pass  # not kept yet (or unreadable): written again below
    try:
        folder.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".lib-")
        with os.fdopen(fd, "wb") as f:
            f.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def lean(page: bytes, folder: Path | None = None) -> bytes:
    """The chart without its library scripts: each one KNOWN is kept in the folder (once)
    and replaced by its marker. Anything else is left exactly as it was."""
    folder = folder or libs_dir()
    if folder is None:
        return page

    def swap(m: re.Match) -> bytes:
        attrs, text = m.group(1), m.group(2)
        if len(text) not in LENGTHS:
            return m.group(0)
        sha = hashlib.sha256(text).hexdigest()
        if sha not in KNOWN or not _keep_lib(folder, sha, text):
            return m.group(0)
        return b"<script" + attrs + b' data-ask-lib="' + sha.encode() + b'"></script>'

    return SCRIPT.sub(swap, page)


def lib(sha: str, folder: Path | None = None) -> bytes | None:
    """One kept library, if it is KNOWN and whole."""
    folder = folder or libs_dir()
    if folder is None or not SHA.fullmatch(sha or "") or sha not in KNOWN:
        return None
    try:
        text = (folder / f"{sha}.js").read_bytes()
    except OSError:
        return None
    return text if hashlib.sha256(text).hexdigest() == sha else None


def needs(page: bytes) -> list[str]:
    """The libraries a lean chart names, in order, once each."""
    out: list[str] = []
    for m in MARKER.finditer(page):
        sha = m.group(2).decode()
        if sha not in out:
            out.append(sha)
    return out


def full(page: bytes, folder: Path | None = None) -> bytes:
    """The chart with its libraries back in place, as the code made it."""
    folder = folder or libs_dir()

    def back(m: re.Match) -> bytes:
        text = lib(m.group(2).decode(), folder)
        return m.group(0) if text is None else b"<script" + m.group(1) + b">" + text + b"</script>"

    return MARKER.sub(back, page)
