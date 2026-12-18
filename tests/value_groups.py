"""Spelling variants are merged; a value that merely starts like another is not.

Offline: no database, no model.

    .venv/bin/python tests/value_groups.py
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
tmp = tempfile.mkdtemp()
os.environ.update(CHIRON_MCP_USERNAME="tester", CHIRON_MCP_STATE_DIR=os.path.join(tmp, "state"), CHIRON_MCP_TRACE="0")

from chiron_mcp import server as S  # noqa: E402

fails: list[str] = []


def check(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}"[:200])
    if not ok:
        fails.append(name)


def groups(counts):
    out, _ = S._groups(counts, 10 ** 6)
    return {g["label"]: (sorted(g["values"]), g["approx"]) for g in out}


g = groups({"Asthma": 8623, "asthma": 10, "ASTHMA": 8, "Asthm": 11, "Osteoarthritis": 6383, "Osteoarthriti": 6})
check("case variants and a cut-off spelling fold into the name",
      g.get("Asthma") == (["ASTHMA", "Asthm", "Asthma", "asthma"], 8652), str(g.get("Asthma")))
check("a cut-off spelling of another name folds into that one", g.get("Osteoarthritis") == (["Osteoarthriti", "Osteoarthritis"], 6389),
      str(g.get("Osteoarthritis")))

prov = {f"prov-{i}": 8500 for i in range(1, 401)}
prov.update({"prov-14": 8555, "prov-147": 8559, "prov-40": 8339, "prov-400": 8368})
g = groups(prov)
check("an id that starts like ten others stays its own value", g.get("prov-14") == (["prov-14"], 8555), str(g.get("prov-14")))
check("an id as common as the one it starts stays its own value", g.get("prov-40") == (["prov-40"], 8339), str(g.get("prov-40")))
check("nothing else was folded", len(g) == 400, str(len(g)))

g = groups({"Essential hypertension": 21195, "ESSENTIAL HYPERTENSION": 22, "Essential hypertensio": 24,
            "Essential hypertension, benign": 300})
check("a cut-off spelling with one longer name within reach still folds",
      g.get("Essential hypertension") == (["ESSENTIAL HYPERTENSION", "Essential hypertensio", "Essential hypertension"], 21241),
      str(g.get("Essential hypertension")))

g = groups({"Asthma": 5, "Asthm": 1})
check("too few to tell a cut-off from a value: left apart", set(g) == {"Asthma", "Asthm"}, str(g))



# --- the same groups as the rule written out in full, and in a moment for many values ---------
def by_the_book(counts: dict, top: int):
    """The rule as its comment states it, every name compared with every other: what
    server._groups must give, however it finds the names."""
    merged: dict = {}
    for value, n in counts.items():
        key = str(value).strip().lower()
        g = merged.setdefault(key, {"values": [], "approx": 0, "best": (-1, None)})
        g["values"].append(value)
        g["approx"] += n
        if n > g["best"][0]:
            g["best"] = (n, value)
    for key in sorted(merged, key=len):
        if key not in merged or len(key) < 5:
            continue
        longer = [k for k in merged if k != key and k.startswith(key) and len(key) >= 0.8 * len(k)]
        if len(longer) == 1 and merged[longer[0]]["approx"] >= 10 * merged[key]["approx"]:
            g, host = merged.pop(key), merged[longer[0]]
            host["values"] += g["values"]
            host["approx"] += g["approx"]
    ordered = sorted(merged.values(), key=lambda g: -g["approx"])
    return ([{"label": str(g["best"][1]), "values": g["values"], "approx": g["approx"]} for g in ordered[:top]],
            max(0, len(ordered) - top))


import random  # noqa: E402
import signal  # noqa: E402
import time  # noqa: E402

rng = random.Random(20261218)
LETTERS = "abcdefghij"


def made(n: int) -> dict:
    """Values of the kinds that meet in real data: names, their case variants, spellings cut
    short by one to four letters, names that go on from another, ids that start alike, short
    codes, numbers, stray spaces."""
    out: dict = {}
    names = [" ".join("".join(rng.choice(LETTERS) for _ in range(rng.randint(2, 7)))
                      for _ in range(rng.randint(1, 3))) for _ in range(max(1, n // 4))]
    while len(out) < n:
        name = rng.choice(names)
        kind = rng.randrange(9)
        if kind == 0:
            v = name.upper()
        elif kind == 1:
            v = name.capitalize()
        elif kind == 2:
            v = name[:max(1, len(name) - rng.randint(1, 4))]
        elif kind == 3:
            v = name + rng.choice(["", " ", "s", " x", ", benign", "0", "00"])
        elif kind == 4:
            v = f"prov-{rng.randint(1, 4000)}"
        elif kind == 5:
            v = rng.choice(["F", "f", "M", "m ", " u", "yes", "Yes", "NO"])
        elif kind == 6:
            v = rng.randint(1, 500)
        elif kind == 7:
            v = " " + name + "  "
        else:
            v = name
        out[v] = rng.choice([1, 1, 2, 3, 9, 10, 11, 99, 100, 101, 1000, rng.randint(1, 30000)])
    return out


same = with_folds = 0
for size in [1, 2, 3, 5, 8, 13, 21, 34, 55, 89, 144, 233, 377] * 8 + [1500, 2500]:
    counts = made(size)
    top = rng.choice([1, 3, 10, 10 ** 6])
    if S._groups(counts, top) == by_the_book(counts, top):
        same += 1
        keys = {str(v).strip().lower() for v in counts}
        with_folds += len(S._groups(counts, 10 ** 6)[0]) < len(keys)   # a cut-off spelling was folded
    else:
        check("the same groups as the rule written out in full", False, f"differs for {size} values, top {top}")
        break
else:
    # made sets of every kind: names, case variants, cut-off spellings, ids that start alike, codes
    check("the same groups, labels, order and left-out count as the rule written out in full",
          with_folds >= 30, f"{same} made sets, {with_folds} with a spelling folded")

for fixed in ({"Asthma": 8623, "asthma": 10, "ASTHMA": 8, "Asthm": 11, "Osteoarthritis": 6383, "Osteoarthriti": 6}, prov,
              {"Asthma": 5, "Asthm": 1}, {}, {"abcde": 1, "abcdef": 10, "abcdefg": 100}, {"abcde": 1, "abcdef": 10, "ABCDEF ": 5}):
    if S._groups(fixed, 10 ** 6) != by_the_book(fixed, 10 ** 6):
        check("the same groups for the cases above", False, str(sorted(map(str, fixed))[:6]))
        break
else:
    check("and for the cases above, a chain of cut-offs and none at all", True)

# many values (a variable of codes or ids): a moment, where comparing every name with every
# other took minutes. The budget is wide enough for a server several times slower than a laptop.
many = {f"{rng.choice(LETTERS)}{i:06d}-{rng.choice(['a', 'b', 'c'])}": rng.randint(1, 50) for i in range(120_000)}
many.update({f"name {i} of the kind": 500 for i in range(20_000)})
many.update({f"name {i} of the kin": 3 for i in range(0, 20_000, 7)})
# (stopped after a minute: laid over a version with the old rule this would run for half an hour)


class TooSlow(Exception):
    pass


def too_slow(*_):
    raise TooSlow


signal.signal(signal.SIGALRM, too_slow)
signal.alarm(60)
t0 = time.time()
try:
    got, left = S._groups(many, 25)
    took = time.time() - t0
    folded = {g["label"]: len(g["values"]) for g in S._groups(many, 10 ** 6)[0] if len(g["values"]) > 1}
except TooSlow:
    got, left, took, folded = [], 0, None, {}
finally:
    signal.alarm(0)
check("140,000 values are grouped in a moment (the rule written out in full would take minutes)",
      took is not None and took < 20 and len(got) == 25 and left > 100_000,
      "not done after a minute: stopped" if took is None else f"{took:.1f} s, {len(got) + left:,} groups")
check("and the cut-off spellings among them are still folded into their names",
      len(folded) == len(range(0, 20_000, 7)) and set(folded.values()) == {2}, f"{len(folded)} names with a second spelling")

print()
print("all passed" if not fails else f"{len(fails)} failed: {fails}")
sys.exit(1 if fails else 0)
