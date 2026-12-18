"""No text can freeze the Ask page while it reads an answer.

The pages read questions, answers, chart and report text and the code tool's output with
regular expressions, in the browser of whoever opens the conversation. This is the pages'
half of tests/slow_patterns.py: every pattern in the pages' own scripts is found and timed
on texts made to be slow for it, in node (the pattern engine of Chrome, Edge and Firefox)
and, on a Mac, in Safari's.

The suite itself is tests/page_patterns.mjs (it has to run in a JavaScript engine); this
file starts it, so that it runs wherever the other suites do.

    .venv/bin/python tests/page_patterns.py            # needs node
    .venv/bin/python tests/page_patterns.py -v         # also list every pattern found

Exit code 0 means every check held.
"""

import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
node = shutil.which("node")
if not node:
    print("FAIL  node is on this machine (the pages' patterns can only be timed in a JavaScript engine)  not found")
    print("\n1 FAILED: node is on this machine")
    sys.exit(1)
sys.exit(subprocess.run([node, str(HERE / "page_patterns.mjs"), *sys.argv[1:]]).returncode)
