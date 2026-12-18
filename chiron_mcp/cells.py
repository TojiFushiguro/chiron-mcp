"""Table files that are safe to open in a spreadsheet.

A spreadsheet runs a cell that starts with = (or +, -, @) as a formula, and a formula can
send what is in the sheet to another computer, or start a program after a prompt people
click through. The cells of a table Ask hands out come from the data and from code a model
wrote, so a cell can be made to start that way by whoever can put text into either.

Ask therefore hands out every table file (a code run's .csv or .tsv, the usage figures) with
an apostrophe put before each cell a spreadsheet would run: the cell is then shown as the
text it is. A number stays a number (-12.5, +3, -1,200, 1e-5, -5%), and so do the ways
programs write "no number" (-inf, NA, -). Nothing else of the file is changed.
"""

from __future__ import annotations

import re

# what a cell holds when it starts with + or - and is still not a formula
_NUMBER = re.compile(r"[+-]?(?:\d[\d,]*(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?%?|[+-]?(?:inf|infinity|nan|na|n/a)", re.I)
_STARTS = "=@\t\r"
MARK = "'"
TABLES = (".csv", ".tsv")


def runs_as_formula(cell: str) -> bool:
    """Whether a spreadsheet would take this cell's text as a formula."""
    if not cell:
        return False
    first = cell[0]
    if first in _STARTS:
        return True
    if first in "+-":
        rest = cell.strip()
        return not (_NUMBER.fullmatch(rest) or not rest.strip("+- "))
    return False


def safe_cell(value):
    """`value` as it goes into a table file: text a spreadsheet would run is marked as text."""
    return MARK + value if isinstance(value, str) and runs_as_formula(value) else value


_END = {".tsv": re.compile(r"[\t\r\n]+"), ".csv": re.compile(r"[,;\r\n]+")}


def safe_table(data: bytes, ext: str) -> bytes:
    """A .csv or .tsv file's bytes with every cell a spreadsheet would run marked as text.

    Read as a spreadsheet reads it, cell by cell, without taking the file apart: a cell starts
    after a comma (or a semicolon, which is what separates cells where the comma is the
    decimal mark) or a tab in a .tsv, and after a line break; a cell in double quotes runs
    to its closing quote. Everything that is not such a cell's first character is passed
    through as it is, so a file that is not really a table comes out unchanged too."""
    text = data.decode("utf-8", "surrogateescape")
    end = _END[".tsv" if ext.lower() == ".tsv" else ".csv"]
    out: list[str] = []
    i, n = 0, len(text)
    if text.startswith("\ufeff"):      # a byte-order mark is dropped by the spreadsheet before it reads the first cell
        out.append("\ufeff")
        i = 1
    while i < n:
        # one cell: from i to its end
        if text[i] == '"':
            j = i + 1
            while True:
                j = text.find('"', j)
                if j < 0:
                    j = n
                    break
                if j + 1 < n and text[j + 1] == '"':
                    j += 2
                    continue
                break
            inner = text[i + 1:j]
            out.append('"' + (MARK if runs_as_formula(inner.replace('""', '"')) else "") + inner)
            i = j
        else:
            m = end.search(text, i)
            k = m.start() if m else n
            cell = text[i:k]
            out.append((MARK if runs_as_formula(cell) else "") + cell)
            i = m.end() if m else n
            if m:
                out.append(m.group(0))  # the separators and line breaks (empty cells between them): a cell starts after
            continue
        # after a quoted cell: its closing quote and whatever is written up to the separator
        m = end.search(text, i)
        out.append(text[i:m.end() if m else n])
        i = m.end() if m else n
    return "".join(out).encode("utf-8", "surrogateescape")
