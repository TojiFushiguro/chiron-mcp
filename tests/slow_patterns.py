"""No text can make Ask spend minutes matching a pattern.

Ask reads questions, answers, tool results and chart text with regular expressions. Python
tries such a pattern from every position of the text, and a pattern written carelessly reads
the rest of the text again from each of them: a question or an answer made of one long run
of the same character then takes time that grows with the square of its length (or worse),
and while one answer is being read that way nobody else is served (Python runs one thing at
a time).

This suite takes every pattern in Ask's own code, as the code has it:

  - every pattern kept in a module (re.compile at the top of a file), from the module itself;
  - every pattern written where it is used (re.sub("...", ...) and the like), from the code,
    including those put together from the module's own constants;
  - the few put together from a value that is only known when the code runs (a dataset's
    name) are listed by hand below, each with why its text is short.

and times each the way the code uses it (from the start only where the code only matches
from the start) on texts made to be slow for it: long runs of every character and pair a
text can be made of, and, from the pattern's own shape, every beginning of something it
matches, repeated, and followed by long runs. A pattern passes when the longest text Ask
lets in (LONGEST characters: the longest answer, far more than the longest question) is read
in under a second.

    .venv/bin/python tests/slow_patterns.py            # every module that loads here
    .venv/bin/python tests/slow_patterns.py -v         # also list what was checked

Exit code 0 means every check held.
"""

import ast
import importlib
import re
import sys
import time
from pathlib import Path

try:
    import re._parser as sre_parse          # Python 3.11 and later
    import re._constants as sre_constants
except ImportError:                          # pragma: no cover
    import sre_constants
    import sre_parse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
VERBOSE = "-v" in sys.argv
fails: list[str] = []
notes: list[str] = []


def check(name: str, ok: bool, detail="") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {str(detail)[:300 if ok else 3000]}", flush=True)
    if not ok:
        fails.append(name)


def note(text: str) -> None:
    print(f"NOTE  {text}", flush=True)
    notes.append(text)


MODULES = sorted(p.stem for p in (ROOT / "chiron_mcp").glob("*.py") if p.stem != "__init__")
SLOW_SECONDS = 1.0          # the most LONGEST characters may take
# (characters, the most seconds they may take): a pattern that is over at a small size is
# over at LONGEST even if its time only grows as fast as the text does, and is not run on
# more (a careless pattern would take hours there)
LADDER = [(24, 0.02), (32, 0.02), (40, 0.02), (48, 0.02), (64, 0.02), (100, 0.02), (200, 0.02), (3_000, 0.03), (12_000, 0.06),
          (50_000, 0.25)]
QUICK_AT_12K = 0.003        # this quick on 12,000 characters: under SLOW_SECONDS at LONGEST even if the time grew with the square

# Patterns put together, where they are used, from a value only known when the code runs.
# Each is listed with why the text it reads is short; one that is not listed fails the suite.
BUILT_OK = {
    ("webapp", "title_without_dataset"): "reads the name the model gave a conversation, which clean_title has kept to 48 "
                                         "characters; the dataset's name in it is escaped",
    ("dictionary", "value_words"): "a known abbreviation between word edges: plain letters, read once",
}

ATOMS = list("a1 \n\t-_.,@/\\[](){}<>*#|`\"':=+!?%&;~^$é") + [
    "a ", "a.", "a-", "a_", "1,", "1.", "1 ", "a@", "a/", "/a", "[a", "(a", "<a", "a>", "* ", "- ", "| ", "\n\n", " \n", "a\n", "\n ", "\n- ",
    "\n# ", "\n|", "http://a", "https://a.b/", "```", "**", "__", "[a](", "](", "$1,", "1,000 ", "a: ", "a=", "{\"a\":", "\"a\",", "<b>", "</b>",
    "<a href=", "&lt;", "\\n", "a b", ". ", ", ", "; ", "a'", "' ", "@a.", "a@a", ".a", "%20", "\r\n", "\u2060", "a\u2060", "é ", "a1", "1a",
    "A", "Aa", "A ", "0", "0.", "-1", "1-", "1/", "1:", "#1", "x ", " x", "  x", "\tx", "a|", "|a|", "a\t", "(a)", "[a]", "{a}", "<a>", "a,b",
    "```a", "```a\n", "a```", "` ", "``", "a\n```", "\\", "\\\\", "\\\"", "a\\", "\"\\",
]
# what a long run is made of after a beginning of something the pattern matches
PUMPS = [" ", "\n", "a", "1", "_", ".", "-", "\t", "`", "\"", "<", "[", "\\"]
TAILS = ["", "!"]
MOST_HEADS = 40


# ---- texts made from a pattern's own shape ---------------------------------------------------
def _in_category(cat, ch: str) -> bool:
    c = sre_constants
    word = ch.isalnum() or ch == "_"
    return {c.CATEGORY_DIGIT: ch.isdigit(), c.CATEGORY_NOT_DIGIT: not ch.isdigit(),
            c.CATEGORY_SPACE: ch.isspace(), c.CATEGORY_NOT_SPACE: not ch.isspace(),
            c.CATEGORY_WORD: word, c.CATEGORY_NOT_WORD: not word}.get(cat, False)


def _in_set(ch: str, items) -> bool:
    c = sre_constants
    negate = hit = False
    for op, av in items:
        if op is c.NEGATE:
            negate = True
        elif op is c.LITERAL:
            hit = hit or ord(ch) == av
        elif op is c.RANGE:
            hit = hit or av[0] <= ord(ch) <= av[1]
        elif op is c.CATEGORY:
            hit = hit or _in_category(av, ch)
    return hit != negate


CANDIDATES = ["a", "1", " ", "_", "-", ".", "\n", "é", "<", "[", "@", "\"", "/", ":", "`", "\\", ",", "{", "x"]


def _ways(items, most: int = 10) -> list[list[str]]:
    """Some texts the sequence `items` of a parsed pattern matches, each as its pieces in
    order: every alternative of every choice is taken at least once."""
    c = sre_constants
    out: list[list[str]] = [[]]
    for op, av in items:
        if op is c.LITERAL:
            alts = [[chr(av)]]
        elif op is c.NOT_LITERAL:
            alts = [["a" if chr(av) != "a" else "b"]]
        elif op is c.ANY:
            alts = [["a"]]
        elif op is c.IN:
            members = [chr(a) for o, a in av if o is c.LITERAL]
            picks = [ch for ch in members + CANDIDATES if _in_set(ch, av)]
            picks = list(dict.fromkeys(picks))[:2]
            alts = [[p] for p in picks] or [[]]
        elif op is c.CATEGORY:
            alts = [[next((ch for ch in CANDIDATES if _in_category(av, ch)), "")]]
        elif op in (c.MAX_REPEAT, c.MIN_REPEAT) or getattr(c, "POSSESSIVE_REPEAT", None) is op:
            lo, _hi, sub = av
            alts = [["".join(w) * max(1, min(lo, 3))] for w in _ways(sub, 3)] + ([[]] if lo == 0 else [])
        elif op is c.SUBPATTERN:
            alts = _ways(av[3], 4)
        elif getattr(c, "ATOMIC_GROUP", None) is op:
            alts = _ways(av, 4)
        elif op is c.BRANCH:
            alts = [w for branch in av[1] for w in _ways(branch, 2)]
        else:                       # an edge, a look ahead or behind, a reference back: no text of its own
            alts = [[]]
        # keep every alternative of this item in play, and the list short
        keep, taken = [], set()
        for a in alts:
            for w in out:
                if len(keep) < most or tuple(a) not in taken:
                    keep.append(w + a)
                    taken.add(tuple(a))
        out = keep
    return out


def beginnings(pattern, flags: int) -> list[str]:
    """Beginnings of something the pattern matches, as far as each piece of it: every one
    along the first way through the pattern, then those of the other ways _ways takes, up
    to MOST_HEADS."""
    text = pattern if isinstance(pattern, str) else pattern.decode("latin-1")
    try:
        tree = sre_parse.parse(text, flags & ~re.UNICODE if isinstance(pattern, bytes) else flags)
    except Exception:  # noqa: BLE001
        return []
    per_way = []
    for way in _ways(list(tree)):
        so_far, mine = "", []
        for piece in way:
            so_far += piece
            if piece and len(so_far) <= 60:
                mine.append(so_far)
        per_way.append(mine)
    out: dict[str, None] = {}
    for mine in per_way[:1]:
        out.update(dict.fromkeys(mine))
    depth = 0
    while len(out) < MOST_HEADS and any(depth < len(m) for m in per_way[1:]):
        for mine in per_way[1:]:
            # from the end backwards: the ways differ most where they have gone furthest
            if depth < len(mine) and len(out) < MOST_HEADS:
                out[mine[-1 - depth]] = None
        depth += 1
    return list(out)


# ---- timing --------------------------------------------------------------------------------
def timed(rx, how: str, text) -> float:
    t = time.perf_counter()
    try:
        if how == "match":
            rx.match(text)
        elif how == "fullmatch":
            rx.fullmatch(text)
        else:
            rx.search(text)
            for _m in rx.finditer(text):
                pass
    except RecursionError:
        pass
    return time.perf_counter() - t


def slow_on(rx, how: str, made) -> tuple[int, float] | None:
    """(characters, seconds) at the first size this text is too slow at, else None. `made`
    gives the text of a size. A time over the limit is taken again twice: the least counts."""
    def least(size: int, limit: float) -> float:
        text = made(size)
        took = timed(rx, how, text)
        for _ in range(2):
            if took <= limit:
                break
            took = min(took, timed(rx, how, text))
        return took

    for size, limit in LADDER:
        took = least(size, limit)
        if took > limit:
            return size, took
        if size == 12_000 and took <= QUICK_AT_12K:
            return None
    took = least(LONGEST, SLOW_SECONDS)
    return (LONGEST, took) if took > SLOW_SECONDS else None


def texts_for(pattern, flags: int):
    """(what it is, a function giving the text of a size) for every text a pattern is tried on."""
    as_bytes = isinstance(pattern, bytes)

    def maker(head: str, unit: str, tail: str):
        def made(size: int):
            text = head + unit * max(1, (size - len(head) - len(tail)) // len(unit)) + tail
            return text.encode("utf-8", "replace") if as_bytes else text
        return made

    for unit in ATOMS:
        for tail in TAILS:
            yield f"runs of {unit!r}" + (f" then {tail!r}" if tail else ""), maker("", unit, tail)
    for head in beginnings(pattern, flags):
        for tail in TAILS:
            yield f"runs of {head!r}" + (f" then {tail!r}" if tail else ""), maker("", head, tail)
            for gap in (" ", "\n"):
                yield f"runs of {head + gap!r}" + (f" then {tail!r}" if tail else ""), maker("", head + gap, tail)
            for pump in PUMPS:
                yield f"{head!r} then runs of {pump!r}" + (f" then {tail!r}" if tail else ""), maker(head, pump, tail)


# ---- every pattern of Ask's own -----------------------------------------------------------------
BUILT: list[tuple[str, str, int]] = []


def _uses(trees: dict) -> dict[str, set[str]]:
    """How each kept pattern is used, by its name: the methods called on it anywhere."""
    used: dict[str, set[str]] = {}
    for tree in trees.values():
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in ("search", "match", "fullmatch", "sub", "subn", "findall", "finditer", "split"):
                base = node.value
                name = base.id if isinstance(base, ast.Name) else base.attr if isinstance(base, ast.Attribute) else None
                if name:
                    used.setdefault(name, set()).add(node.attr)
    return used


def _how(methods: set[str]) -> str:
    if methods and methods <= {"fullmatch"}:
        return "fullmatch"
    if methods and methods <= {"match", "fullmatch"}:
        return "match"
    return "search"


def patterns() -> list[tuple[str, object, object, str]]:
    """(where, how it is written, the compiled pattern, how it is used) for every pattern."""
    found: list[tuple[str, object, object, str]] = []
    seen: set[tuple[object, int, str]] = set()
    trees, mods = {}, {}
    for name in MODULES:
        path = ROOT / "chiron_mcp" / f"{name}.py"
        trees[name] = ast.parse(path.read_text())
        try:
            mods[name] = importlib.import_module(f"chiron_mcp.{name}")
        except Exception as exc:  # noqa: BLE001
            mods[name] = None
            note(f"chiron_mcp.{name} does not load here ({type(exc).__name__}): only the patterns written out in its code were checked")
    used = _uses(trees)

    def add(where: str, rx, how: str) -> None:
        key = (rx.pattern, rx.flags & ~re.UNICODE, how)
        if key not in seen and (rx.pattern, rx.flags & ~re.UNICODE, "search") not in seen:
            seen.add(key)
            found.append((where, rx.pattern, rx, how))

    for name in MODULES:
        mod, tree = mods[name], trees[name]
        # kept in the module: the real objects, whatever they were built from
        if mod is not None:
            for key, value in list(vars(mod).items()):
                if isinstance(value, re.Pattern):
                    add(f"{name}.{key}", value, _how(used.get(key, set())))
                    continue
                values = (list(value.values()) if isinstance(value, dict) else list(value) if isinstance(value, (list, tuple, set, frozenset))
                          else [])
                for v in values:
                    for one in (v if isinstance(v, (list, tuple)) else [v]):
                        if isinstance(one, re.Pattern):
                            add(f"{name}.{key}", one, "search")
        # written where it is used
        inside: dict[int, str] = {}
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for sub in ast.walk(fn):
                    inside[id(sub)] = fn.name          # the innermost function wins: it is walked last
        top = {id(n.value) for n in tree.body if isinstance(n, (ast.Assign, ast.AnnAssign)) and getattr(n, "value", None) is not None}
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "re" and node.func.attr in ("sub", "subn", "search", "match", "fullmatch", "findall", "finditer",
                                                                           "split", "compile") and node.args):
                continue
            first = node.args[0]
            try:
                text = ast.literal_eval(first)
            except (ValueError, SyntaxError):
                # put together from other things: worked out from the module's own constants
                # when that is all it is made of, else it must be on the list read by hand
                try:
                    text = eval(compile(ast.Expression(first), "<pattern>", "eval"), dict(vars(mod)) if mod else {})  # noqa: S307
                except Exception:  # noqa: BLE001
                    if id(node) not in top:
                        BUILT.append((name, inside.get(id(node), "<module>"), node.lineno))
                    continue
            if isinstance(text, re.Pattern):
                text = text.pattern
            if not isinstance(text, (str, bytes)):
                continue
            flags = 0
            for extra in list(node.args[1:]) + [k.value for k in node.keywords if k.arg == "flags"]:
                for part in ast.walk(extra):
                    if isinstance(part, ast.Attribute) and isinstance(part.value, ast.Name) and part.value.id == "re" and hasattr(re, part.attr):
                        flag = getattr(re, part.attr)
                        if isinstance(flag, re.RegexFlag):
                            flags |= flag
            how = node.func.attr if node.func.attr in ("match", "fullmatch") else "search"
            if node.func.attr == "compile":
                if id(node) in top:
                    continue          # kept in the module: timed above, as the object the code uses
                how = "search"
            try:
                add(f"{name}.py:{node.lineno}", re.compile(text, flags), how)
            except re.error:
                continue
    return found


def main() -> None:
    all_patterns = patterns()
    check(f"every pattern of Ask's own was found ({len(all_patterns)}: those kept in a module and those written where they are used)",
          len(all_patterns) >= 100, len(all_patterns))
    places = sorted({(m, f) for m, f, _line in BUILT})
    unread = [p for p in places if p not in BUILT_OK]
    check("a pattern put together from a value only known when the code runs is on this suite's list, with why its text is short "
          f"({len(places)} places: " + ", ".join(f"{m}.{f}" for m, f in places) + ")",
          not unread, [f"{m}.{f}" for m, f in unread])
    gone = sorted(set(BUILT_OK) - set(places))
    check("that list names only places that are still there", not gone, gone)
    slow, tried = [], 0
    started = time.time()
    for where, text, rx, how in all_patterns:
        worst, hits = None, 0
        for what, made in texts_for(text, rx.flags):
            tried += 1
            got = slow_on(rx, how, made)
            if got and (worst is None or got[0] < worst[1] or (got[0] == worst[1] and got[1] > worst[2])):
                worst = (what, got[0], got[1])
            if got:
                # a slow pattern is slow on many of its texts, each of which is waited for:
                # three are enough to name it, and the suite ends in minutes on any code
                hits += 1
                if hits >= 3:
                    break
        if worst:
            slow.append((where, str(text)[:90], how, worst))
        elif VERBOSE:
            print(f"      ok  {where}  ({how})  {str(text)[:80]!r}")
    for where, text, how, (what, size, took) in sorted(slow, key=lambda r: (r[3][1], -r[3][2])):
        print(f"SLOW  {where}  {text!r}  ({how}) on {what}: {took:.2f} s for {size:,} characters")
    check(f"no pattern is slow on any text made for it: {LONGEST:,} characters in under {SLOW_SECONDS} s, each pattern timed the way the "
          f"code uses it ({tried:,} texts over {len(all_patterns)} patterns, {time.time() - started:.0f} s)",
          not slow, f"{len(slow)} slow: " + "; ".join(r[0] for r in slow[:40]))

    # the caps the above leans on are there, and are what this suite timed
    check(f"an answer is cut to {LONGEST:,} characters before anything reads it, and a question to less",
          W is not None and W.MAX_QUESTION <= LONGEST == W.MAX_ANSWER
          and "result[:MAX_ANSWER]" in SRC_WEBAPP and SRC_WEBAPP.index("result[:MAX_ANSWER]") < SRC_WEBAPP.index("split_title(result)"),
          (getattr(W, "MAX_QUESTION", None), getattr(W, "MAX_ANSWER", None)))

    # the checker itself: a careless pattern of each kind is caught, a careful one is not
    planted = {"reads on from every start": (r"\s*\n", "search"), "a choice inside a repeat": (r"(a|aa)+$", "search"),
               "a repeat inside a repeat": (r"(\w+\s?)*$", "search"), "a block with no end": (r"```t\s*([\s\S]*?)```", "search"),
               "anything, then a word": (r"\bsave\b.*\breport\b", "search"), "a link's words": (r"\[([^\]]*)\]\(", "search")}
    missed = [name for name, (text, how) in planted.items()
              if not any(slow_on(re.compile(text), how, made) for _what, made in texts_for(text, 0))]
    check("the suite catches a careless pattern of each kind when one is planted (6 kinds)", not missed, missed)
    careful = {"from the start only": (r"\s*\d{4}\s*", "fullmatch"), "one run": (r"\s+", "search"), "a word": (r"\breports?\b", "search")}
    wrong = [name for name, (text, how) in careful.items()
             if any(slow_on(re.compile(text), how, made) for _what, made in texts_for(text, 0))]
    check("and passes a careful one (3 kinds)", not wrong, wrong)


try:
    try:
        from chiron_mcp import webapp as W
    except Exception as exc:  # noqa: BLE001
        W = None
        note(f"the Ask server's own module does not load here ({type(exc).__name__}); the longest text is taken as 200,000 characters")
    LONGEST = getattr(W, "MAX_ANSWER", 200_000)
    SRC_WEBAPP = (ROOT / "chiron_mcp" / "webapp.py").read_text()
    main()
except Exception as exc:  # noqa: BLE001
    import traceback

    traceback.print_exc()
    check("the suite ran to its end", False, f"{type(exc).__name__}: {exc}")

print(f"\n{'ALL PASS' if not fails else str(len(fails)) + ' FAILED: ' + ', '.join(fails)}" + (f"  ({len(notes)} note(s))" if notes else ""))
sys.exit(1 if fails else 0)
