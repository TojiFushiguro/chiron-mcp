# Ask's code boxes

Ask's code tool (`chiron_run_code`) runs Python or R on a person's own data. This folder
builds the two boxes the code runs in. The plan behind it is in the code tool plan; this is
how the pieces fit.

| Part | File | What it does |
|---|---|---|
| The tool | `chiron_mcp/coderun.py` | Checks who may run code, builds the data through Chiron's own rules, sends it to the runner, keeps the files with the answer |
| The runner | `chiron_mcp/runner.py` | The only part that starts boxes, with settings fixed in its code |
| The boxes | `sandbox/python`, `sandbox/r`, `sandbox/run.sh` | The images, and the trusted start of every box |
| The charts | `chiron_mcp/figure.py` | Takes a chart's figure (its numbers and layout) out of the file a run wrote, and cleans it |
| The tables | `chiron_mcp/cells.py` | Marks any cell of a downloaded table that a spreadsheet would run as a formula |
| The page | `chiron_mcp/webapp.py` (`/code-file`, `/code-figure`), `webui/index.html` | Shows the code, output, charts and files under the answer, under the answer's own checks |
| The checks | `tests/code_tool.py`, `tests/figures.py`, `tests/table_cells.py` | The walls, the data rules, the lab accounts, who may open files, what a chart or a table may carry |

## Build the boxes

    docker build -f sandbox/python/Dockerfile -t ask-sandbox-python:1 sandbox
    docker build -f sandbox/r/Dockerfile -t ask-sandbox-r:1 sandbox

Python: pandas, numpy, scipy, statsmodels, scikit-learn, lifelines, matplotlib, seaborn,
plotly, pyarrow, openpyxl (pinned; `/opt/packages.txt` in the image lists every version).
R: survival, ggplot2, plotly, htmlwidgets, dplyr, tidyr, broom, readr, jsonlite (Debian's
builds, except plotly: CRAN's 4.10.4, because Debian's build carries plotly.js 1.31 from 2017,
which R plotly cannot drive, and every R chart came out blank). Nothing can be installed
while code runs: the boxes have no network.

Every chart is interactive by default (plotly, in Python and R). A run writes it as an HTML
file, and that file is never shown to anyone:
- Ask takes the chart's figure out of it (the numbers and the layout, as JSON), cleans it, and
  keeps only that. The Ask page draws it itself, with its own pinned copy of plotly and its
  own settings. No script a run wrote ever runs in a browser, so a chart cannot send what it
  shows anywhere.
- A figure's text keeps plotly's plain marks only (bold, italic, sub, sup, line break). Links
  are shown as plain text, pictures must be inside the figure itself, and maps are not drawn
  (they fetch their tiles from other sites).
- A chart written by hand as a web page, without plotly, has no figure to take and is not
  shown. Static pictures (PNG) and tables are kept as files.
- A table offered for download (.csv, .tsv) gets an apostrophe in front of any cell that a
  spreadsheet would run as a formula. The kept file is not changed: the marked copy is made
  once, when the run's files are kept, and lies beside it. A download reads that copy.

## Run

    python -m chiron_mcp.runner          # Docker must be running; socket ~/.chiron-mcp/runner/runner.sock
    CHIRON_MCP_CODE=1 python -m chiron_mcp.webapp

Ask offers the tool only with `CHIRON_MCP_CODE=1`, only in a person's own conversation,
only to an account that sees patient rows (never aggregate-only), and only to the people in
`CHIRON_MCP_CODE_USERS` when that list is set. Elsewhere the tool is not even listed.

## What every box gets

- No network at all, not even to the computer it runs on.
- Read-only system files; 320 MB of working space and 128 MB of scratch space, in memory.
- The user nobody, no Linux capabilities, no way to gain privileges.
- 60 seconds, 768 MB of memory, 1 CPU, 128 processes; one box at a time.
- Docker keeps no log of its output. The box is deleted when the run ends.
- gVisor around it where the server has it (`CHIRON_RUNNER_RUNTIME=runsc`).

## What the data is

- Only patients and fields this person may see, read through Chiron's query builder with
  the permission clause and Chiron's display rules.
- Never a field that identifies people: names, ids, addresses, postcodes, or anything the
  dictionary marks as PHI (a birth date, a city). `age` and `died` are worked out for each
  patient instead, at the account's own view of the dates.
- Each patient is a number of the run's own (1 to N), never an id.
- Tables and text files the code makes keep at most 500 rows (Ask's records limit).

## Check

    source ../ask-permission-check/dev-env.sh && .venv/bin/python tests/code_tool.py
    source ../ask-permission-check/lab-env.sh && CODE_LAB=1 CODE_PARTS=3 .venv/bin/python tests/code_tool.py
