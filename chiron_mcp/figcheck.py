"""Every figure an answer gives is checked against what its tools returned, before it is shown.

The model reads its figures off its tools' results, and can still get one wrong on the way: copy
it wrong (a confidence limit of 1.16 where the code printed 1.172), round one wrong (a standard
deviation of 62.57 given as 62), round one a tool had rounded already (the code printed p=0.0875,
rounded from 0.08746, and the answer said p = 0.088 where 0.087 was right), or work one out
itself. So each figure in an answer (its text, its tables, its charts' values, a PDF report's
parts) must be one of these:

  - a figure a tool returned in this conversation, as returned or rounded from more digits
    (2.921 shown as 2.92, 0.08887 as 8.89%);
  - a figure in the question, or one an earlier answer of the same conversation gave;
  - a sum, difference, percentage or ratio of two such figures on the same line of the answer,
    worked out again here ("445 of 5,007 (8.89%)", "9,995 of the 10,000 patients ... the 5 ...").

figures() says which, figure by figure, and unbacked() names the ones that are none of these:
webapp holds such an answer back and asks the model once for it again, with every figure from a
tool. A figure rounded from one that was itself a rounding at the halfway digit (0.0875 to 0.088)
is not taken: the digits that decide it are gone, so it may be either. A halfway figure printed
with more digits after it (68165.50000) is taken either way: it is exactly half.

Not checked: whole numbers under 10 (mostly names: "Type 2", "top 5"), the digits of an
identifier, a date or a time, a bound after <, >, ≤ or ≥ ("p < 0.001"), a significance level
("at the 0.05 level"), the 95 of "95% CI", and anything in double quotes (an example question).
"""

from __future__ import annotations

import json
import re
from bisect import bisect_left, bisect_right
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext

# What a figure's status may be: backed by a tool, the question, an earlier answer, or worked out
# here from two figures beside it; or not backed (missing), or rounded from a rounding (twice).
BACKED = ("tool", "question", "earlier", "worked")
UNBACKED = ("missing", "twice")

_SUPER = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺−", "0123456789-+-")

# A figure as an answer writes it: 1,234 or 1234 or 12.5, perhaps times ten to a power (1.2 × 10⁻⁵,
# 1.2e-05), perhaps a percentage (8.89%, 8.89 percent, 0.97 percentage points).
_FIG = re.compile(
    r"(?<![\w.,])(?P<m>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)"
    r"(?:\s?[×x]\s?10\^?(?P<sup>[⁻⁺\-−+]?[0-9⁰¹²³⁴⁵⁶⁷⁸⁹]+)|[eE](?P<e>[+\-−]?\d+))?"
    r"(?P<pct>\s?%|\s(?:percent|per cent|percentage points?)\b)?")

# A number in a tool's result or input: the same, without percentages (a tool's 8.89 is 8.89).
_SRC = re.compile(r"(?<![\w.])(?P<m>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)(?:[eE](?P<e>[+\-]?\d+))?")
_SRC_PLAIN = re.compile(r"(?<![\w.])\d+(?:\.\d+)?")

# Dates and times written out, whose digits are not figures: 20 December 2026, December 20,
# Dec 2026, 7:58 am. Month names are matched as names (capitalised), so "may 12" is not a date.
_MONTH = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|"
          r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?")
_DATE = re.compile(
    rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH}(?:,?\s+\d{{4}})?(?![\w])"
    rf"|\b{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+\d{{4}})?(?![\w])"
    rf"|\b{_MONTH}\s+\d{{4}}(?![\w])"
    r"|\b\d{1,2}:\d{2}(?::\d{2})?(?:\s?(?:[AaPp]\.?[Mm]\.?))?")
# What is said in double quotes is someone's words, an example question: not a figure given.
# A curly quote's text stops at the next opening quote too: on a run of “ with no ” the
# search then moves on at once, instead of reading 300 characters from each one.
_QUOTED = re.compile(r"\"[^\"\n]{0,300}\"|“[^“”\n]{0,300}”")

_BOUND = re.compile(r"(?:[<>≤≥≦≧]=?|=<|=>)\s*$")
# A list's numbering ("10. Asthma") and how many a list shows ("the top 10"): not data.
_LIST_MARK = re.compile(r"^\s*(?:[-*+]\s+)?$")
_LIST_SIZE = re.compile(r"\b(?:top|first|last|bottom)\s+$", re.I)
_CI = re.compile(r"\s*(?:CI\b|C\.I\.|confidence)", re.I)
# A significance level, not a result: "significant at the 0.05 level", "below 0.05".
_LEVELS = {Decimal("0.1"), Decimal("0.05"), Decimal("0.01"), Decimal("0.005"), Decimal("0.001")}
_PCT_LEVELS = {Decimal("10"), Decimal("5"), Decimal("1"), Decimal("0.5"), Decimal("0.1")}      # "at the 5% level"
_LEVEL_BEFORE = re.compile(r"(?:below|under|above|over|than|at(?: the)?|alpha|α|threshold|cut-?off|"
                           r"level|significance)\W{0,3}$", re.I)
_LEVEL_AFTER = re.compile(r"^\W{0,3}(?:level|threshold|significance|cut-?off)", re.I)
_TAG = re.compile(r"\w*")
_HALF = Decimal("0.5")
_TOKEN = 64        # the most letters and digits read on each side of a number (see _in_word)
_NEAR = 200        # the most numbers a tool gave that one figure is compared with
_OPERANDS = 8      # how many figures on each side of one on its line may be what it was worked out from


def in_identifier(text: str, start: int, end: int) -> bool:
    """Whether the digits at text[start:end] belong to an identifier or a date rather than
    stand as a figure: the run of letters, digits and hyphens around them holds a letter
    (a patient id such as 079305db-b81c-4335-..., "COVID-19", "type-2") or two hyphens
    (a date such as 1930-12-14, a code)."""
    a, b = start, end
    while a > 0 and (text[a - 1].isalnum() or text[a - 1] in "-_"):
        a -= 1
        if start - a > _TOKEN:
            return True     # a run this long is a code or an id, never a figure
    while b < len(text) and (text[b].isalnum() or text[b] in "-_"):
        b += 1
        if b - end > _TOKEN:
            return True
    token = text[a:b].strip("-_")
    return any(ch.isalpha() for ch in token) or token.count("-") >= 2


def _in_word(text: str, start: int, end: int) -> bool:
    """Whether the number at text[start:end] is part of a word or an id: letters joined to it,
    directly or by hyphens ("10k", "b81c-4335", "COVID-19", "float64"). Its own exponent's e
    (1.04e+04) is not a letter joined to it, and a date's digits are not in a word."""
    a, b = start, end
    while a > 0 and (text[a - 1].isalnum() or text[a - 1] in "-_"):
        a -= 1
        if start - a > _TOKEN:
            return True
    while b < len(text) and (text[b].isalnum() or text[b] in "-_"):
        b += 1
        if b - end > _TOKEN:
            return True
    return any(ch.isalpha() for ch in text[a:start] + text[end:b])


def _decimals(m: str, exp: int) -> int:
    """How many digits a number written as m (times ten to exp) shows after the point."""
    return (len(m.split(".", 1)[1]) if "." in m else 0) - exp


def _value(m: str, exp: int) -> Decimal:
    v = Decimal(m.replace(",", ""))
    return v.scaleb(exp) if exp else v


def _rounds_to(p: Decimal, dec: int, v: Decimal) -> bool:
    try:
        with localcontext() as ctx:
            ctx.prec = 60
            return p.quantize(Decimal(1).scaleb(-dec), rounding=ROUND_HALF_UP) == v
    except InvalidOperation:
        return False


def _is_tie(p: Decimal, dec: int) -> bool:
    """Whether p is exactly halfway at the dec-th digit (0.0875 at 3)."""
    try:
        with localcontext() as ctx:
            ctx.prec = 60
            return (p.scaleb(dec) % 1) == _HALF
    except InvalidOperation:
        return False


def _either_side(p: Decimal, dec: int, v: Decimal) -> bool:
    """Whether v is p rounded up or down at the dec-th digit (both are right for an exact half)."""
    with localcontext() as ctx:
        ctx.prec = 60
        step = Decimal(1).scaleb(-dec)
        return abs(p - v) == step / 2


# -- the answer's figures -------------------------------------------------------------------------


def _blank(text: str, spans) -> str:
    out = list(text)
    for a, b in spans:
        for i in range(a, b):
            if out[i] != "\n":
                out[i] = " "
    return "".join(out)


def _line_figures(line: str, where: str) -> list[dict]:
    """Every figure written in one line of an answer, with what to leave unchecked and why."""
    out = []
    quoted = bytearray(len(line))
    for q in _QUOTED.finditer(line):
        quoted[q.start():q.end()] = b"\x01" * (q.end() - q.start())
    text = _blank(line, [m.span() for m in _DATE.finditer(line)])
    shown = line.strip()[:300]
    for m in _FIG.finditer(text):
        ms, me = m.span("m")
        exp_s = m.group("sup") or m.group("e")
        we = m.end("e") if m.group("e") else me
        if _in_word(text, ms, we) or (in_identifier(text, ms, me) and not m.group("pct") and not m.group("e")):
            continue
        raw_m = m.group("m")
        try:
            exp = int(exp_s.translate(_SUPER)) if exp_s else 0
            value = abs(_value(raw_m, exp))
        except (InvalidOperation, ValueError):
            continue
        pct = bool(m.group("pct"))
        dec = _decimals(raw_m, exp)
        fig = {"text": line[m.start():m.end()].strip(), "value": value, "dec": dec, "pct": pct,
               "where": where, "line": shown, "skip": None}
        before, after = text[max(0, m.start() - 24):m.start()], text[m.end():m.end() + 16]
        if quoted[m.start()]:
            fig["skip"] = "quoted"
        elif not pct and dec <= 0 and _LIST_MARK.match(text[:m.start()]) and re.match(r"[.)]\s", text[m.end():m.end() + 2]):
            fig["skip"] = "list number"
        elif not pct and dec <= 0 and _LIST_SIZE.search(before):
            fig["skip"] = "list size"
        elif _BOUND.search(before[-4:]):
            fig["skip"] = "bound"
        elif pct and value in (90, 95, 99) and _CI.match(after):
            fig["skip"] = "confidence level"
        elif ((value in _PCT_LEVELS if pct else value in _LEVELS)
              and (_LEVEL_BEFORE.search(before) or _LEVEL_AFTER.match(after))):
            fig["skip"] = "significance level"
        elif not pct and dec <= 0 and not exp_s and value < 10:
            fig["skip"] = "small"
        out.append(fig)
    # On a line with a percentage, a bare figure may be one too ("8.6% (7.5 to 9.7)").
    if any(f["pct"] for f in out):
        for f in out:
            f["pct_line"] = not f["pct"]
    return out


def _chart_lines(spec, where: str) -> tuple[list[str], list[dict]]:
    """A chart's title and labels as lines of text, and its values as figures."""
    lines: list[str] = []
    figs: list[dict] = []
    if not isinstance(spec, dict):
        return lines, figs
    for key in ("title", "label"):
        if isinstance(spec.get(key), str):
            lines.append(spec[key])
    values = []
    for d in spec.get("data") or []:
        if isinstance(d, dict):
            values.append(d.get("y"))
    for sr in spec.get("series") or []:
        if isinstance(sr, dict):
            if isinstance(sr.get("label"), str):
                lines.append(sr["label"])
            if isinstance(sr.get("y"), list):
                values.extend(sr["y"])
    for y in values:
        if isinstance(y, bool) or not isinstance(y, (int, float)):
            continue
        for f in _line_figures(repr(y) if isinstance(y, float) else str(y), where):
            f["skip"] = None if f["value"] >= 10 or f["dec"] > 0 else "small"
            f["pct_line"] = True        # a chart of percentages: 8.89 from a tool's 0.0889
            figs.append(f)
    return lines, figs


def _report_lines(spec) -> tuple[list[str], list[dict]]:
    """A PDF report's words as lines of text (its tables a line a row), and its charts' values."""
    lines: list[str] = []
    figs: list[dict] = []

    def walk(node, key=None):
        if isinstance(node, dict):
            if key == "chart" or ("type" in node and ("series" in node or "data" in node)):
                ls, fs = _chart_lines(node, "report chart")
                lines.extend(ls)
                figs.extend(fs)
                return
            if isinstance(node.get("rows"), list):
                for row in node["rows"]:
                    if isinstance(row, list):
                        lines.append(" | ".join(str(c) for c in row))
            # a callout or a key figure: its value with its words, on one line
            if isinstance(node.get("value"), (str, int, float)) and not isinstance(node.get("value"), bool):
                lines.append(f"{node['value']} {node.get('text') or node.get('label') or ''}")
            for k, v in node.items():
                if k not in ("rows", "value"):
                    walk(v, k)
        elif isinstance(node, list):
            for v in node:
                walk(v, key)
        elif isinstance(node, str) and key not in ("type", "kind"):
            lines.extend(node.splitlines())

    walk(spec)
    return lines, figs


def _fences(text: str) -> list[tuple[int, int, str, str]]:
    """The answer's fenced blocks, in order: where each starts and ends, its tag (chart, report,
    python, ...) and what is inside. Found by pairing the fences, never with a pattern that
    reads the rest of the answer again from every fence."""
    out = []
    pos = 0
    while True:
        a = text.find("```", pos)
        b = text.find("```", a + 3) if a >= 0 else -1
        if b < 0:
            return out          # an unclosed fence is read as text
        inner = text[a + 3:b]
        nl = inner.find("\n")
        tag = _TAG.match(inner).group()
        body = inner[nl + 1:] if nl >= 0 else inner[len(tag):]
        out.append((a, b + 3, tag.lower(), body))
        pos = b + 3


def answer_figures(answer: str) -> list[dict]:
    """Every figure in an answer, in order: its words and tables line by line, then its charts'
    values and its reports' parts. Code blocks (the page shows code on its own) are left out."""
    lines: list[tuple[str, str]] = []
    extra: list[dict] = []
    rest = []
    pos = 0
    for start, end, tag, body in _fences(answer or ""):
        rest.append(answer[pos:start])
        pos = end
        if tag in ("chart", "report"):
            try:
                spec = json.loads(body)
            except ValueError:
                continue    # the page draws no chart it cannot read
            ls, fs = _chart_lines(spec, "chart") if tag == "chart" else _report_lines(spec)
            lines.extend((ln, tag) for ln in ls)
            extra.extend(fs)
    rest.append((answer or "")[pos:])
    for part in rest:
        for ln in part.splitlines():
            if ln.strip():
                lines.append((ln, "table" if ln.lstrip().startswith("|") else "text"))
    out = []
    for i, (ln, where) in enumerate(lines):
        for f in _line_figures(ln, where):
            f["line_no"] = i
            out.append(f)
    for f in extra:
        f["line_no"] = None
        out.append(f)
    return out


# -- what the tools returned ----------------------------------------------------------------------


class Backing:
    """The figures an answer may give: each with where it came from (a tool step, "question",
    "earlier") and how many digits it was given with."""

    def __init__(self):
        self.exact: dict[Decimal, str] = {}
        self._rows: list[tuple[Decimal, int, str, str]] = []
        self._sorted: list[tuple[Decimal, int, str, str]] | None = None
        self._keys: list[Decimal] = []

    def __len__(self) -> int:
        return len(self._rows)

    def _put(self, value: Decimal, dec: int, source: str, text: str) -> None:
        value = abs(value)
        if value not in self.exact:
            self.exact[value] = source
        self._rows.append((value, dec, source, text))
        self._sorted = None

    def add_text(self, text: str, source: str) -> None:
        """Every number in a piece of text (a tool's output, what it was asked, the question)."""
        if not text:
            return
        text = str(text)
        for m in _SRC.finditer(text):
            if _in_word(text, m.start(), m.end()):
                continue
            raw = m.group("m")
            try:
                exp = int(m.group("e")) if m.group("e") else 0
                self._put(_value(raw, exp), _decimals(raw, exp), source, m.group())
            except (InvalidOperation, ValueError):
                continue
            if "," in raw:
                # "1,234" may be a list of two numbers as well as one number
                for part in _SRC_PLAIN.finditer(raw):
                    self._put(Decimal(part.group()), _decimals(part.group(), 0), source, part.group())

    def add(self, content, source: str) -> None:
        """A tool's result or input as it came: JSON is read value by value (a string's text as
        text, so "...\\n0.0875" is the number 0.0875), anything else as text."""
        if isinstance(content, list) and all(isinstance(c, dict) for c in content):
            content = "".join(c.get("text", "") for c in content if c.get("type", "text") == "text")
        data = content
        if isinstance(content, str):
            try:
                data = json.loads(content)
            except ValueError:
                self.add_text(content, source)
                return
        self._walk(data, source)

    def _walk(self, node, source: str) -> None:
        if isinstance(node, bool) or node is None:
            return
        if isinstance(node, dict):
            for k, v in node.items():
                self.add_text(str(k), source)
                self._walk(v, source)
        elif isinstance(node, list):
            for v in node:
                self._walk(v, source)
        elif isinstance(node, float):
            self.add_text(repr(node), source)
        else:
            self.add_text(str(node), source)

    def add_data(self, node, source: str) -> None:
        """A tool's result already read from JSON."""
        self._walk(node, source)

    def printed(self, skip=()) -> list[str]:
        """Every number held, as it was printed (without its thousands commas), each once."""
        out, seen = [], set()
        for _v, _d, src, text in self._rows:
            if src in skip:
                continue
            t = text.replace(",", "")
            if t not in seen:
                seen.add(t)
                out.append(t)
        return out

    def near(self, lo: Decimal, hi: Decimal, limit: int | None = None):
        """The numbers held from lo to hi (at most `limit`, those nearest the middle)."""
        if self._sorted is None:
            self._sorted = sorted(self._rows, key=lambda r: r[0])
            self._keys = [r[0] for r in self._sorted]
        a, b = bisect_left(self._keys, lo), bisect_right(self._keys, hi)
        if limit is not None and b - a > limit:
            mid = bisect_left(self._keys, (lo + hi) / 2)
            a, b = max(a, mid - limit // 2), min(b, mid + limit // 2)
        return self._sorted[a:b]


def _match(fig: dict, backing: Backing):
    """How a figure is backed: ((how, source, printed) or None, a rounding of a rounding it may
    have come from instead)."""
    v, dec = fig["value"], fig["dec"]
    scales = [(Decimal(1), 0)]
    if fig["pct"] or fig.get("pct_line"):
        scales.append((Decimal(100), 2))  # 8.89% from 0.0889
    twice = None
    for scale, shift in scales:
        target = v / scale
        if target in backing.exact:
            return ("exact", backing.exact[target], None), None
        h = Decimal(1).scaleb(-(dec + shift)) / 2
        for p, dp, src, text in backing.near(target - h, target + h, limit=_NEAR):
            shown = dp - shift      # the digits it was printed with, as this figure counts them
            if shown <= dec:
                continue
            q = p * scale
            if _is_tie(q, dec):
                if _either_side(q, dec, v):
                    if shown >= dec + 3:
                        return ("rounded", src, text), None     # 68165.50000: exactly half
                    twice = twice or {"source": src, "printed": text}
                continue
            if _rounds_to(q, dec, v):
                return ("rounded", src, text), None
    return None, twice


def _worked_out(fig: dict, operands: list[dict]):
    """A sum, difference, percentage or ratio of two other figures on the same line that gives
    this one, worked out again: the words that say so, or None."""
    v, dec = fig["value"], fig["dec"]
    with localcontext() as ctx:
        ctx.prec = 40
        for a in operands:
            for b in operands:
                if a is b:
                    continue
                av, bv = a["value"], b["value"]
                if fig["pct"]:
                    if bv > 0 and not a["pct"] and not b["pct"]:
                        q = av / bv * 100
                        if _rounds_to(q, dec, v) and not _is_tie(q, dec):
                            return f"{a['text']} of {b['text']}"
                    if a["pct"] and b["pct"] and av > bv and _rounds_to(av - bv, dec, v):
                        return f"{a['text']} less {b['text']}"
                    continue
                if a["pct"] or b["pct"]:
                    if a["pct"] and b["pct"] and bv > 0 and dec > 0:
                        q = av / bv
                        if _rounds_to(q, dec, v) and not _is_tie(q, dec):
                            return f"{a['text']} over {b['text']}"
                    continue
                if dec <= 0 and a["dec"] <= 0 and b["dec"] <= 0:
                    if av + bv == v and av > 0 and bv > 0:
                        return f"{a['text']} and {b['text']}"
                    if av - bv == v and bv > 0:
                        return f"{a['text']} less {b['text']}"
                elif dec > 0:
                    if bv > 0:
                        q = av / bv
                        if _rounds_to(q, dec, v) and not _is_tie(q, dec):
                            return f"{a['text']} over {b['text']}"
                    if av > bv and _rounds_to(av - bv, dec, v):
                        return f"{a['text']} less {b['text']}"
                    if _rounds_to(av + bv, dec, v):
                        return f"{a['text']} and {b['text']}"
    return None


def figures(answer: str, backing: Backing) -> list[dict]:
    """Each figure in the answer, with how it is backed. A checked figure's status is in BACKED
    or UNBACKED (None for one left unchecked, with why in "skip"); "source" is the tool step,
    "question" or "earlier" behind it, "how" says how ("exact", "rounded", or the two figures
    it was worked out from), and "printed" is the tool's own figure it was rounded from."""
    figs = answer_figures(answer)
    for f in figs:
        if f["skip"]:
            f["status"] = None
            continue
        found, twice = _match(f, backing)
        if found:
            how, src, printed = found
            f.update(status=src if src in ("question", "earlier") else "tool", source=src, how=how,
                     printed=printed)
        else:
            f.update(status="twice" if twice else "missing", source=twice["source"] if twice else None,
                     how=None, printed=twice["printed"] if twice else None)
    # A figure no source gives may be worked out from two that are backed, on its own line.
    by_line: dict = {}
    place: dict = {}            # id of a figure -> where it is in its line
    for f in figs:
        if f.get("line_no") is not None:
            line = by_line.setdefault(f["line_no"], [])
            place[id(f)] = len(line)
            line.append(f)
    for f in figs:
        if f.get("status") not in UNBACKED or f.get("line_no") is None:
            continue
        line = by_line.get(f["line_no"], [])
        at = place[id(f)]
        ops = [o for o in line[max(0, at - _OPERANDS):at + _OPERANDS + 1] if o is not f and (
            o.get("status") in ("tool", "question", "earlier")
            or (o.get("skip") == "small" and _match(o, backing)[0]))]
        how = _worked_out(f, ops)
        if how:
            f.update(status="worked", how=how, source=None, printed=None)
    worked = sorted((w for w in figs if w.get("status") == "worked"), key=lambda w: w["value"])
    keys = [w["value"] for w in worked]
    for f in figs:
        if f.get("status") not in UNBACKED:
            continue
        h = Decimal(1).scaleb(-f["dec"]) / 2
        a, b = bisect_left(keys, f["value"] - h), bisect_right(keys, f["value"] + h)
        for w in worked[a:min(b, a + _NEAR)]:
            if w["value"] == f["value"] or (w["dec"] > f["dec"] and _rounds_to(w["value"], f["dec"], f["value"])
                                            and not _is_tie(w["value"], f["dec"])):
                f.update(status="worked", how=w["how"], source=None, printed=None)
                break
    for f in figs:
        f["num"] = _plain(f["value"])
        f["value"] = float(f["value"])
    return figs


def _plain(v: Decimal) -> str:
    """A number as plain digits, for keeping: 0.0875, 10400, 0.000012."""
    t = format(v, "f")
    return t.rstrip("0").rstrip(".") if "." in t else t


def carried(backing: Backing, figs: list[dict], limit: int = 20_000) -> list[str]:
    """What a follow-up may give again without a tool call of its own: the figures this answer
    gave that were backed (a percentage it worked out among them), then every number its
    question, its tools' inputs and their results held, as printed. Not an earlier answer's
    (the follow-up has those from that answer), and not a figure no tool gave."""
    out, seen = [], set()
    for t in [f["num"] for f in figs if f.get("status") in BACKED] + backing.printed(skip=("earlier",)):
        if t not in seen:
            seen.add(t)
            out.append(t)
            if len(out) >= limit:
                break
    return out


def unbacked(figs: list[dict]) -> list[dict]:
    """The figures no tool, question or earlier answer gives, each once."""
    seen, out = set(), []
    for f in figs:
        if f.get("status") in UNBACKED and f["text"] not in seen:
            seen.add(f["text"])
            out.append(f)
    return out


def describe(missing: list[dict], limit: int = 8) -> str:
    """The unbacked figures in words, for the model to check: "0.088 (rounded from 0.0875,
    which was itself rounded: ...), 9,996"."""
    parts = []
    for f in missing[:limit]:
        where = " in the chart" if f.get("where") in ("chart", "report chart") else ""
        if f.get("status") == "twice" and f.get("printed"):
            parts.append(f"{f['text']}{where} (rounded from {f['printed']}, which was itself rounded: print it "
                         "with more digits, or give it as printed)")
        else:
            parts.append(f"{f['text']}{where}" if not where else f"{f['text']} ({where.strip()})")
    more = len(missing) - limit
    return ", ".join(parts) + (f" and {more} more" if more > 0 else "")
