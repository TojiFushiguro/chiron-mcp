"""'Any record of a kind' in chiron_query's where ("patients with 3 or more diagnoses", "no
visits at all"): {"condition": "any", "at_least": 3}. Before 15 December 2026 every such
condition was refused with "has nothing to filter on" (6 failed calls on a hosted Ask in
December 2026). Chiron counts a group with no filter as every record of the kind
("Subject has at least 3 conditions"); each count here is compared with the same cohort in
raw SQL on the warehouse, and the refusals and words are checked.

In-process against the dev stack, no model (as tests/within_live.py):

    CHIRON_MCP_METADATA_DB=... CHIRON_MCP_WAREHOUSE_URL=postgresql://... \\
      CHIRON_MCP_USERNAME=demouser .venv/bin/python tests/any_record.py

Exit code 0 means every check held.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("CHIRON_MCP_USERNAME", "demouser")

from chiron_mcp.bootstrap import ensure_django  # noqa: E402

ensure_django()
import psycopg2  # noqa: E402

from chiron_mcp import query as Q  # noqa: E402
from chiron_mcp.identity import AccessError  # noqa: E402

DS = os.environ.get("CHIRON_MCP_TEST_DATASET", "synthea-10k")
SCHEMA = DS.replace("-", "_")
P = DS + "__"

conn = psycopg2.connect(os.environ["CHIRON_MCP_WAREHOUSE_URL"].split("?")[0])
conn.set_session(readonly=True, autocommit=True)
cur = conn.cursor()
cur.execute(f"set search_path to {SCHEMA}")

fails: list[str] = []


def check(name: str, ok: bool, detail="") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}"[:260], flush=True)
    if not ok:
        fails.append(name)


def one(q: str):
    cur.execute(q)
    return cur.fetchone()[0]


def run(where, show=None, match="all", start_from=None):
    try:
        return Q.run(DS, where, match, start_from, show, None)
    except AccessError as exc:
        return {"error": str(exc)}


def lk(coll, short, alias, rec):
    return f'join "lkp_{P}{coll}__{short}" {alias} on {alias}._collection_id = {rec}._id'


def col(alias, coll, short):
    return f'{alias}."{P}{coll}__{short}"'


def having(coll, cond):
    """Patients whose number of records of the kind meets cond (over every record)."""
    return f"select _subject_id sid from {coll} group by 1 having {cond}"


def named(coll, values, short="description"):
    vals = ", ".join("'" + v.replace("'", "''") + "'" for v in values)
    return f"select distinct t._subject_id sid from {coll} t {lk(coll, short, 'n', 't')} where {col('n', coll, short)} in ({vals})"


def values_of(cond):
    """The exact values Ask filters a named condition on (its own matching, tested elsewhere)."""
    ident = Q.identity.resolve(Q.resolve_dataset(DS))
    c = Q.parse_condition(ident, cond)
    f = c.filters[0][1]
    return f.get("selected_categories") or f.get("chiron_text_field_selection", "").split("\n")


def count_of(sub):
    return one(f"select count(*) from ({sub}) x")


TOTAL = one("select count(*) from subject")
ANY_COND = one("select count(distinct _subject_id) from condition")
GE3 = count_of(having("condition", "count(*) >= 3"))

# --- 1. the words that mean "any record of this kind" ----------------------------------------
yes = [("condition", "any"), ("condition", "ANY"), ("condition", "*"), ("condition", ""), ("condition", None),
       ("condition", True), ("condition", "all"), ("condition", "any diagnosis"), ("condition", "Any Diagnoses"),
       ("condition", "all conditions"), ("condition", "conditions"), ("condition", "any kind of condition"),
       ("condition", "any condition record"), ("condition", "of any kind"), ("encounter", "any visit"),
       ("encounter", "all visits"), ("encounter", "encounters"), ("observation", "any lab"),
       ("medication", "any prescriptions"), ("procedure", "Any procedure")]
no = [("condition", "asthma"), ("condition", "anyway"), ("condition", "all cause mortality"),
      ("condition", "allergic rhinitis"), ("encounter", "emergency"), ("condition", ["any"]),
      ("condition", 3), ("condition", False), ("medication", "any condition"), ("encounter", "any diagnosis")]
for coll, name in yes:
    check(f"any-word {coll} {name!r}", Q._is_any_name(coll, name))
for coll, name in no:
    check(f"not an any-word {coll} {name!r}", not Q._is_any_name(coll, name))

# --- 2. counts, every way of writing it -----------------------------------------------------
for cond in ({"condition": "any", "at_least": 3}, {"condition": "*", "at_least": 3},
             {"diagnosis": "any diagnosis", "at_least": 3}, {"condition": "diagnoses", "at_least": 3},
             {"condition": None, "at_least": 3}, {"condition": True, "at_least": 3},
             {"condition": "", "at_least": 3}, {"condition": "all", "at_least": 3},
             {"conditions": "any", "more_than": 2}, {"condition": "any", "count": {"op": ">=", "value": 3}},
             {"condition": "any", "count": {"op": ">", "value": 2}}, {"condition": {}, "at_least": 3}):
    r = run([cond])
    check(f"3+ conditions as {cond}", r.get("count") == GE3, f"ask {r.get('count', r.get('error'))} sql {GE3}")

r = run([{"condition": "any"}])
check("any condition at all", r.get("count") == ANY_COND, f"ask {r.get('count', r.get('error'))} sql {ANY_COND}")
for cond in ({"condition": "any", "never": True}, {"condition": "any", "exactly": 0}, {"condition": "any", "at_most": 0}):
    r = run([cond])
    check(f"no condition records as {cond}", r.get("count") == TOTAL - ANY_COND,
          f"ask {r.get('count', r.get('error'))} sql {TOTAL - ANY_COND}")
for cond in ({"condition": "any", "at_most": 2}, {"condition": "any", "fewer_than": 3}):
    r = run([cond])
    check(f"at most 2 condition records (zero included) as {cond}", r.get("count") == TOTAL - GE3,
          f"ask {r.get('count', r.get('error'))} sql {TOTAL - GE3}")
want = count_of(having("condition", "count(*) = 2"))
r = run([{"condition": "any", "exactly": 2}])
check("exactly 2 condition records", r.get("count") == want, f"ask {r.get('count', r.get('error'))} sql {want}")

# every kind of record
for cond, coll, rule in (({"visit": "any", "at_least": 50}, "encounter", "count(*) >= 50"),
                         ({"lab": "any", "at_least": 300}, "observation", "count(*) >= 300"),
                         ({"medication": "any", "at_least": 10}, "medication", "count(*) >= 10"),
                         ({"procedure": "any", "exactly": 1}, "procedure", "count(*) = 1")):
    want = count_of(having(coll, rule))
    r = run([cond])
    check(f"{cond}", r.get("count") == want, f"ask {r.get('count', r.get('error'))} sql {want}")
for cond, coll in (({"medication": "any", "never": True}, "medication"), ({"visit": "any", "never": True}, "encounter")):
    want = TOTAL - one(f"select count(distinct _subject_id) from {coll}")
    r = run([cond])
    check(f"{cond}", r.get("count") == want, f"ask {r.get('count', r.get('error'))} sql {want}")

# --- 3. with other conditions, in either order ----------------------------------------------
asthma = values_of({"condition": "asthma"})
t2dm = values_of({"condition": "type 2 diabetes"})
want = count_of(f"{having('condition', 'count(*) >= 3')} intersect {named('condition', asthma)}")
for where in ([{"condition": "any", "at_least": 3}, {"condition": "asthma"}],
              [{"condition": "asthma"}, {"condition": "any", "at_least": 3}]):
    r = run(where)
    check(f"3+ conditions and asthma, {[list(w.values())[0] for w in where]}", r.get("count") == want,
          f"ask {r.get('count', r.get('error'))} sql {want}")
want = count_of(f"{named('condition', asthma)} intersect {having('condition', 'count(*) >= 3')} "
                f"intersect {named('condition', t2dm)}")
r = run([{"condition": "asthma"}, {"condition": "any", "at_least": 3}, {"condition": "type 2 diabetes"}])
check("asthma, 3+ conditions and type 2 diabetes", r.get("count") == want, f"ask {r.get('count', r.get('error'))} sql {want}")
want = count_of(f"{having('condition', 'count(*) >= 3')} intersect {having('medication', 'count(*) >= 10')}")
r = run([{"condition": "any", "at_least": 3}, {"medication": "any", "at_least": 10}])
check("two kinds of any", r.get("count") == want, f"ask {r.get('count', r.get('error'))} sql {want}")
want = count_of(having("condition", "count(*) between 2 and 3"))
r = run([{"condition": "any", "at_least": 2}, {"condition": "any", "at_most": 3}])
check("two any-groups on one table (2 to 3 records)", r.get("count") == want, f"ask {r.get('count', r.get('error'))} sql {want}")
want = count_of(f"select t._subject_id from condition t {lk('condition', 'start', 'd', 't')} "
                f"where extract(year from {col('d', 'condition', 'start')}) = 2020 group by 1 having count(*) >= 2")
r = run([{"condition": "any", "year": 2020, "at_least": 2}])
check("2+ condition records dated 2020", r.get("count") == want, f"ask {r.get('count', r.get('error'))} sql {want}")
want = count_of(f"{named('condition', asthma)} except {having('condition', 'count(*) >= 2')}")
r = run([{"condition": "asthma"}, {"condition": "any", "at_most": 1}])
check("asthma and no other condition record", r.get("count") == want, f"ask {r.get('count', r.get('error'))} sql {want}")
gender = values_of({"field": "gender", "is": "female"})
want = count_of(f"{having('condition', 'count(*) >= 3')} intersect select s._subject_id from subject s "
                f"{lk('subject', 'gender', 'g', 's')} where {col('g', 'subject', 'gender')} in "
                f"({', '.join(repr(v) for v in gender)})")
r = run([{"field": "gender", "is": "female"}, {"condition": "any", "at_least": 3}])
check("women with 3+ conditions", r.get("count") == want, f"ask {r.get('count', r.get('error'))} sql {want}")

# either ('any' across different kinds): exact inclusion-exclusion over Chiron's counts
want = count_of(f"{having('condition', 'count(*) >= 5')} union {having('encounter', 'count(*) >= 200')}")
r = run([{"condition": "any", "at_least": 5}, {"visit": "any", "at_least": 200}], match="any")
check("either 5+ conditions or 200+ visits", r.get("count") == want, f"ask {r.get('count', r.get('error'))} sql {want}")
check("either keeps the records note", any("counts condition records" in n for n in r.get("notes") or []), r.get("notes"))
want = count_of(f"{having('condition', 'count(*) >= 4')} union {named('condition', asthma)}")
r = run([{"condition": "any", "at_least": 4}, {"condition": "asthma"}], match="any")
check("either 4+ conditions or asthma", r.get("count") == want, f"ask {r.get('count', r.get('error'))} sql {want}")


# --- 4. timing against another record, either side being 'any' -------------------------------
def recs(coll, name_short, values, date_short):
    q = f"select t._subject_id sid, d.\"{P}{coll}__{date_short}\" d from {coll} t {lk(coll, date_short, 'd', 't')}"
    if values is not None:
        vals = ", ".join("'" + v.replace("'", "''") + "'" for v in values)
        q += f" {lk(coll, name_short, 'n', 't')} where {col('n', coll, name_short)} in ({vals})"
    return q


def within(src, tgt, lo, hi):
    return one(f"select count(distinct s.sid) from ({src}) s join ({tgt}) g on g.sid = s.sid "
               f"and (s.d::date - g.d::date) between {lo} and {hi}")


want = within(recs("medication", None, None, "start"), recs("condition", "description", t2dm, "start"), 0, 30)
r = run([{"medication": "any", "within": {"days_after": 30, "of": {"condition": "type 2 diabetes"}}}])
check("any prescription within 30 days after a type 2 diabetes diagnosis", r.get("count") == want,
      f"ask {r.get('count', r.get('error'))} sql {want}")
er = values_of({"visit": "emergency"})
want = within(recs("encounter", "encounterclass", er, "start"), recs("medication", None, None, "start"), 0, 30)
r = run([{"visit": "emergency", "within": {"days_after": 30, "of": {"medication": "any"}}}])
check("an ER visit within 30 days after any prescription", r.get("count") == want,
      f"ask {r.get('count', r.get('error'))} sql {want}")
r = run([{"condition": "any", "at_least": 3, "within": {"days_after": 30, "of": {"visit": "emergency"}}}])
check("a count with timing is still refused, in words", "count rule" in r.get("error", ""), r.get("error", r.get("count")))

# --- 5. refusals that say what to write -----------------------------------------------------
r = run([{"condition": False}])
check("{'condition': false} says how to ask for none", "'never': true" in r.get("error", ""), r.get("error"))
r = run([{"visit": 3}])
check("{'visit': 3} says how to give a number of records", "'at_least'" in r.get("error", "") and "'any'" in r.get("error", ""),
      r.get("error"))
for key in ("distinct", "different", "unique"):
    r = run([{"condition": "any", "at_least": 3, key: True}])
    check(f"'{key}' refused with what Chiron counts", "counts records, not different values" in r.get("error", ""),
          r.get("error"))
r = run([{"field": "gender"}])
check("a patient field with nothing to filter is still refused", "error" in r, r.get("error"))
r = run([{"condition": "asthma", "never": True, "at_least": 2}])
check("two count rules still refused", "one count rule" in r.get("error", ""), r.get("error"))

# --- 6. what Ask is told, and the group's name ----------------------------------------------
r = run([{"condition": "any", "at_least": 3}])
check("Chiron's own words", "at least 3 conditions" in (r.get("what_was_counted") or ""), r.get("what_was_counted"))
check("the note says records are counted", any("each record counts" in n for n in r.get("notes") or []), r.get("notes"))
g = Q.get_group(r["group"])
check("group label", g.get("label") == "at least 3 condition records", g.get("label"))
r2 = run([{"condition": "any"}])
check("no note when repeats cannot matter (any record)", not any("each record counts" in n for n in r2.get("notes") or []),
      r2.get("notes"))
check("group label, any record", Q.get_group(r2["group"]).get("label") == "any condition record", Q.get_group(r2["group"]).get("label"))
r3 = run([{"visit": "any", "never": True}])
check("group label, none", Q.get_group(r3["group"]).get("label") == "no visit records", Q.get_group(r3["group"]).get("label"))
r4 = run([{"visit": "emergency", "at_least": 3}])
check("group label, a named count", Q.get_group(r4["group"]).get("label", "").endswith("(at least 3 records)"),
      Q.get_group(r4["group"]).get("label"))
r5 = run([{"condition": "COPD", "never": True}])
check("group label, never", Q.get_group(r5["group"]).get("label", "").startswith("never: "), Q.get_group(r5["group"]).get("label"))

# --- 7. follow-ups and other answers about these patients -----------------------------------
grp = r["group"]
want = count_of(f"{having('condition', 'count(*) >= 3')} intersect select s._subject_id from subject s "
                f"{lk('subject', 'gender', 'g', 's')} where {col('g', 'subject', 'gender')} in "
                f"({', '.join(repr(v) for v in gender)})")
r6 = run([{"field": "gender", "is": "female"}], start_from=grp)
check("follow-up from the group", r6.get("count") == want, f"ask {r6.get('count', r6.get('error'))} sql {want}")

r7 = run([{"condition": "any", "at_least": 3}], show={"top": 3, "of": "condition"})
top = (r7.get("top") or {})
first = (top.get("rows") or [None])[0]
want = None
if first:
    vals = [first] + [v for v in (top.get("merged_variants") or {}).get(first, []) if v != first]
    want = count_of(f"{having('condition', 'count(*) >= 3')} intersect {named('condition', vals)}")
check("top condition of these patients, over all their records", first and top["row_totals"][0] == want,
      f"{first}: ask {top.get('row_totals', [None])[0] if top else r7.get('error')} sql {want}")
check("no 'which records' wording for a group with no filter", "condition" not in (top.get("records_counted") or {}),
      top.get("records_counted"))

r8 = run([{"condition": "any", "at_least": 3}], show={"breakdown": ["gender"]})
bd = r8.get("breakdown") or {}
cur.execute(f"select lower(trim({col('g', 'subject', 'gender')})), count(distinct s._subject_id) from subject s "
            f"{lk('subject', 'gender', 'g', 's')} where s._subject_id in ({having('condition', 'count(*) >= 3')}) group by 1")
sqlg = dict(cur.fetchall())  # spellings merged, as the breakdown merges them
okg = bd.get("rows") and all(sqlg.get(str(lab).strip().lower()) == n for lab, n in zip(bd["rows"], bd["row_totals"]))
check("breakdown of these patients by gender", bool(okg), f"ask {dict(zip(bd.get('rows', []), bd.get('row_totals', [])))} sql {sqlg}")

for which in ("matching", "all"):
    r7b = run([{"condition": "any", "at_least": 3}], show={"top": 3, "of": "condition", "which_records": which})
    t7 = r7b.get("top") or {}
    check(f"top conditions, which_records={which}: same as above", t7.get("rows") == top.get("rows")
          and t7.get("row_totals") == top.get("row_totals"), f"{t7.get('row_totals', r7b.get('error'))} vs {top.get('row_totals')}")
for where in ([{"condition": "any", "at_least": 3}, {"condition": "asthma"}],
              [{"condition": "asthma"}, {"condition": "any", "at_least": 3}]):
    r7c = run(where, show={"top": 3, "of": "condition", "which_records": "matching"})
    t7 = r7c.get("top") or {}
    ok = t7.get("rows") and all(str(x).lower().startswith("asthm") for x in t7["rows"])
    want = count_of(f"{having('condition', 'count(*) >= 3')} intersect {named('condition', asthma)}")
    check(f"top conditions of the asthma records (matching), {[list(w.values())[0] for w in where]}",
          bool(ok) and t7["row_totals"][0] == want, f"{t7.get('rows')} {t7.get('row_totals', r7c.get('error'))} sql {want}")
# "of the patients with 3+ visits, the descriptions of their emergency visits": a field of the
# very records where picks (auto reads 'matching'), with a group of any visits beside it
r7d = run([{"visit": "any", "at_least": 3}, {"visit": "emergency"}], show={"top": 3, "of": "visit description"})
t7 = r7d.get("top") or {}
cur.execute(f"select {col('d', 'encounter', 'description')}, count(distinct t._subject_id) from encounter t "
            f"{lk('encounter', 'description', 'd', 't')} {lk('encounter', 'encounterclass', 'c', 't')} "
            f"where {col('c', 'encounter', 'encounterclass')} in ({', '.join(repr(v) for v in er)}) "
            f"and t._subject_id in ({having('encounter', 'count(*) >= 3')}) group by 1 order by 2 desc limit 3")
sqlt = cur.fetchall()
check("descriptions of their emergency visits only, beside 3+ visits of any kind",
      t7.get("row_totals") == [n for _, n in sqlt] and [str(x) for x in t7.get("rows", [])] == [str(v) for v, _ in sqlt],
      f"ask {list(zip(t7.get('rows', []), t7.get('row_totals', [])))} {r7d.get('error', '')} sql {sqlt}")
check("which records it says it counted", "only the" in str((t7.get("records_counted") or {})), t7.get("records_counted"))

r9 = run([{"condition": "any", "at_least": 3}], show={"per_patient": {"of": {"condition": "any"}, "n": 3}})
pp = r9.get("per_patient") or {}
most = one(f"select max(n) from (select count(*) n from condition group by _subject_id having count(*) >= 3) x")
check("per patient, 'of' any condition", (pp.get("rows") or [[None, None]])[0][1] == most,
      f"ask {(pp.get('rows') or [None])[0] if pp else r9.get('error')} sql {most}")
r10 = run([{"condition": "any", "at_least": 3}], show={"over_time": {"of": {"condition": "any record"}, "first": True}})
check("over time, 'of' any condition record", "over_time" in r10 and not r10.get("error"), str(r10.get("error") or "")[:200])

print()
print(f"{len(fails)} failed" if fails else "all passed")
sys.exit(1 if fails else 0)
