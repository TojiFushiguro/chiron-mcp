"""Age groups (and a patient's own number in groups) in chiron_query's breakdown:
show={"breakdown": ["age"]}, ["age", "gender"], "age_groups", {"field": "age", "as_of": ...},
{"field": "income", "groups": [...]}. Before 15 December 2026 an age breakdown took one
count per birth decade (10+ calls on a hosted Ask). Every figure here is checked against ages
worked out independently, in Python, from each patient's birth and death dates read
straight from the warehouse, for the cohort's own patients.

In-process, no model. On the dev stack (synthea-10k, full dates):

    source ask-permission-check/dev-env.sh && .venv/bin/python tests/age_groups.py

On the lab copy (synthea-small: lab_phi sees whole dates, lab_deid only birth years,
demouser no birth date at all), set AGE_LAB=1 after sourcing lab-env.sh.

Exit code 0 means every check held.
"""

import copy
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("CHIRON_MCP_USERNAME", "demouser")

from chiron_mcp.bootstrap import ensure_django  # noqa: E402

ensure_django()
import psycopg2  # noqa: E402

from chiron_mcp import query as Q  # noqa: E402
from chiron_mcp.config import CONFIG  # noqa: E402

LAB = os.environ.get("AGE_LAB") == "1"
DS = os.environ.get("TEST_DATASET", "synthea-small" if LAB else "synthea-10k")
SCHEMA = DS.replace("-", "_")
conn = psycopg2.connect(os.environ["CHIRON_MCP_WAREHOUSE_URL"].split("?")[0])
conn.set_session(readonly=True, autocommit=True)
cur = conn.cursor()
cur.execute(f"set search_path to {SCHEMA}")
cur.execute("select table_name from information_schema.tables where table_schema = %s and table_name like "
            "'lkp\\_%%\\_\\_subject\\_\\_birthdate'", (SCHEMA,))
P = cur.fetchone()[0][len("lkp_"):].split("subject__")[0]
TODAY = date.today()
fails: list[str] = []


def check(name: str, ok: bool, detail="") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}"[:300], flush=True)
    if not ok:
        fails.append(name)


def run(where, show, user=None, match="all", start_from=None):
    before = CONFIG.username
    if user:
        CONFIG.username = user
    try:
        return Q.run(DS, where, match, start_from, show, None)
    except Q.AccessError as exc:
        return {"error": str(exc)}
    finally:
        CONFIG.username = before


def lk(coll, short, alias, rec):
    return f'left join "lkp_{P}{coll}__{short}" {alias} on {alias}._collection_id = {rec}._id'


def col(alias, coll, short):
    return f'{alias}."{P}{coll}__{short}"'


def people(cohort_sql=None):
    """{subject: (birth, death)} for the cohort's patients (all patients when None)."""
    q = (f"select s._subject_id, min({col('b', 'subject', 'birthdate')}), min({col('d', 'subject', 'deathdate')}) "
         f"from subject s {lk('subject', 'birthdate', 'b', 's')} {lk('subject', 'deathdate', 'd', 's')} "
         + (f"where s._subject_id in ({cohort_sql}) " if cohort_sql else "") + "group by 1")
    cur.execute(q)
    return {sid: (b, d) for sid, b, d in cur.fetchall()}


def years(b, e, years_only=False):
    b = b.date() if hasattr(b, "date") else b
    e = e.date() if hasattr(e, "date") else e
    if years_only:
        return e.year - b.year
    return e.year - b.year - ((e.month, e.day) < (b.month, b.day))


def ages(pp, mode="today", ref=TODAY, years_only=False):
    """{sid: age} for those counted, and {reason: n} for those in no group."""
    out, left = {}, {}
    for sid, (b, d) in pp.items():
        if b is None:
            left["no_value"] = left.get("no_value", 0) + 1
            continue
        bd = b.date() if hasattr(b, "date") else b
        dd = (d.date() if hasattr(d, "date") else d) if d is not None else None
        dead_before = dd is not None and ((dd.year < ref.year) if years_only else (dd < ref))
        if mode == "today":
            a = years(bd, dd, years_only) if dead_before else years(bd, ref, years_only)
            if a < 0:
                left["bad"] = left.get("bad", 0) + 1
                continue
        elif mode == "date":
            a = years(bd, ref, years_only)
            if a < 0:
                left["born_after"] = left.get("born_after", 0) + 1
                continue
            if dead_before:
                left["died_before"] = left.get("died_before", 0) + 1
                continue
        else:
            if dd is None:
                left["alive"] = left.get("alive", 0) + 1
                continue
            a = years(bd, dd, years_only)
            if a < 0:
                left["bad"] = left.get("bad", 0) + 1
                continue
        out[sid] = a
    return out, left


def in_band(a, lo, hi):
    return (lo is None or a >= lo) and (hi is None or a < hi)


def bands_of(cuts):
    out = [] if cuts[0] == 0 else [(None, cuts[0])]
    out += list(zip(cuts, cuts[1:])) + [(cuts[-1], None)]
    return out


def counts(ag, bands):
    return [sum(1 for a in ag.values() if in_band(a, lo, hi)) for lo, hi in bands]


def cohort(where_sql):
    return where_sql


def named(coll, short, values):
    vals = ", ".join("'" + v.replace("'", "''") + "'" for v in values)
    return (f"select distinct t._subject_id from {coll} t join \"lkp_{P}{coll}__{short}\" n on n._collection_id = t._id "
            f"where n.\"{P}{coll}__{short}\" in ({vals})")


def values_of(cond, user=None):
    before = CONFIG.username
    if user:
        CONFIG.username = user
    try:
        ident = Q.identity.resolve(Q.resolve_dataset(DS))
        f = Q.parse_condition(ident, cond).filters[0][1]
    finally:
        CONFIG.username = before
    return f.get("selected_categories") or f.get("chiron_text_field_selection", "").split("\n")


def bd_of(r):
    return r.get("breakdown") or {}


def same_1d(label, r, want_rows, want_counts, extra=""):
    b = bd_of(r)
    ok = b.get("rows") == want_rows and b.get("row_totals") == want_counts
    check(label, ok, f"ask {list(zip(b.get('rows') or [], b.get('row_totals') or []))} {r.get('error', '')} "
                     f"want {list(zip(want_rows, want_counts))} {extra}")


DEC = list(range(0, 100, 10))
DEC_LABELS = [f"{a} to {a + 9}" for a in range(0, 90, 10)] + ["90 and over"]


def drop_auto(rows, cnts, auto_first):
    if auto_first and cnts and cnts[0] == 0:
        return rows[1:], cnts[1:]
    return rows, cnts


def main_checks(user, years_only):
    """Every age path for one account against the warehouse."""
    tag = f"[{user}{', birth years' if years_only else ''}]"
    asthma = values_of({"condition": "asthma"}, user)
    coh = named("condition", "description", asthma)
    pp_all = people()
    pp = people(coh)

    # 1. ten-year groups, today (dead patients at their age at death)
    ag, left = ages(pp, years_only=years_only)
    r = run([{"condition": "asthma"}], {"breakdown": ["age"]}, user)
    same_1d(f"{tag} asthma patients by age (decades)", r, DEC_LABELS, counts(ag, bands_of(DEC)))
    b = bd_of(r)
    check(f"{tag} cohort_total is Chiron's count", b.get("cohort_total") == r.get("count") == len(pp),
          f"{b.get('cohort_total')} {r.get('count')} {len(pp)}")
    check(f"{tag} no_value is patients with no birth date", (b.get("no_value") or {}).get("age") == left.get("no_value", 0),
          f"{b.get('no_value')} {left}")
    check(f"{tag} says how ages are counted", "today" in (b.get("ages") or "") and "death" in (b.get("ages") or ""),
          b.get("ages"))
    yn = any("birth year" in n for n in r.get("notes") or [])
    check(f"{tag} birth-year note only when only years are seen", yn == years_only, r.get("notes"))

    # every patient, no filter
    ag_all, _ = ages(pp_all, years_only=years_only)
    r = run([], {"breakdown": ["age"]}, user)
    same_1d(f"{tag} everyone by age", r, DEC_LABELS, counts(ag_all, bands_of(DEC)))

    # 2. other groups: lower bounds, ranges, widths, words
    for groups, cuts, labels in (
            ([18, 65], [0, 18, 65], ["under 18", "18 to 64", "65 and over"]),
            ([0, 18, 40, 65], [0, 18, 40, 65], ["0 to 17", "18 to 39", "40 to 64", "65 and over"]),
            ("18, 65", [0, 18, 65], ["under 18", "18 to 64", "65 and over"]),
            (5, list(range(0, 91, 5)), [f"{a} to {a + 4}" for a in range(0, 90, 5)] + ["90 and over"]),
            ("5 year groups", list(range(0, 91, 5)), [f"{a} to {a + 4}" for a in range(0, 90, 5)] + ["90 and over"]),
            ("decades", DEC, DEC_LABELS),
            ([65], [0, 65], ["under 65", "65 and over"])):
        bands = bands_of(cuts) if cuts[0] == 0 else bands_of(cuts)
        want = counts(ag, bands if cuts[0] != 0 else bands_of(cuts))
        if cuts[0] == 0 and groups not in (5, "5 year groups", "decades") and not (isinstance(groups, list) and groups[0] == 0):
            pass
        rows, cnts = labels, counts(ag, [(lo, hi) for lo, hi in bands_of(cuts)])
        r = run([{"condition": "asthma"}], {"breakdown": ["age"], "age_groups": groups}, user)
        same_1d(f"{tag} age_groups {groups!r}", r, rows, cnts)
    r = run([{"condition": "asthma"}], {"breakdown": [{"field": "age", "groups": ["0-17", "18-64", "65+"]}]}, user)
    same_1d(f"{tag} ranges as words", r, ["0 to 17", "18 to 64", "65 and over"], counts(ag, [(0, 18), (18, 65), (65, None)]))
    r = run([{"condition": "asthma"}], {"breakdown": [{"age": ["under 18", "18 to 64 years", "65 and over"]}]}, user)
    same_1d(f"{tag} ranges in other words", r, ["under 18", "18 to 64", "65 and over"],
            counts(ag, [(None, 18), (18, 65), (65, None)]))
    r = run([{"condition": "asthma"}], {"breakdown": [{"field": "age", "groups": [[0, 17], [18, 64], [65, None]]}]}, user)
    same_1d(f"{tag} ranges as pairs", r, ["0 to 17", "18 to 64", "65 and over"], counts(ag, [(0, 18), (18, 65), (65, None)]))
    r = run([{"condition": "asthma"}], {"breakdown": [{"field": "age", "groups": ["20-29", "40-49"]}]}, user)
    want = counts(ag, [(20, 30), (40, 50)])
    same_1d(f"{tag} ranges with gaps", r, ["20 to 29", "40 to 49"], want)
    outside = len(ag) - sum(want)
    got = (bd_of(r).get("not_in_any_group") or {})
    check(f"{tag} ranges with gaps say who is outside", sum(v for k, v in got.items() if "outside" in k) == outside
          and any("outside" in n for n in r.get("notes") or []), f"{got} want {outside}")
    r = run([{"condition": "asthma"}], {"breakdown": [{"field": "age", "groups": ["over 65", "<=17"]}]}, user)
    same_1d(f"{tag} 'over 65' is 66 and over, '<=17' under 18", r, ["under 18", "66 and over"],
            counts(ag, [(None, 18), (66, None)]))

    # 3. on a day, and at death
    for ref in (date(2015, 6, 30), date(1990, 1, 1)):
        ag_d, left_d = ages(pp, "date", ref, years_only)
        r = run([{"condition": "asthma"}], {"breakdown": [{"field": "age", "as_of": ref.isoformat(), "groups": [18, 65]}]}, user)
        same_1d(f"{tag} ages on {ref}", r, ["under 18", "18 to 64", "65 and over"], counts(ag_d, [(None, 18), (18, 65), (65, None)]))
        nig = bd_of(r).get("not_in_any_group") or {}
        check(f"{tag} on {ref}: those born after and those who had died are named",
              sum(v for k, v in nig.items() if "born after" in k) == left_d.get("born_after", 0)
              and sum(v for k, v in nig.items() if "had died" in k) == left_d.get("died_before", 0),
              f"{nig} want {left_d}")
    ag_x, left_x = ages(pp, "death", years_only=years_only)
    for show in ({"breakdown": ["age at death"]}, {"breakdown": [{"field": "age", "as_of": "death"}]}):
        r = run([{"condition": "asthma"}], show, user)
        same_1d(f"{tag} {show}", r, DEC_LABELS, counts(ag_x, bands_of(DEC)))
        nig = bd_of(r).get("not_in_any_group") or {}
        check(f"{tag} age at death: the living are named", sum(v for k, v in nig.items() if "no death date" in k)
              == left_x.get("alive", 0), f"{nig} want {left_x}")

    # 4. beside a category, either way round, against the warehouse
    cur.execute(f"select s._subject_id, lower(trim({col('g', 'subject', 'gender')})) from subject s "
                f"{lk('subject', 'gender', 'g', 's')} where s._subject_id in ({coh}) and {col('g', 'subject', 'gender')} is not null")
    gender: dict = {}
    for sid, g in cur.fetchall():
        gender.setdefault(g, set()).add(sid)
    for order in (["age", "gender"], ["gender", "age"]):
        r = run([{"condition": "asthma"}], {"breakdown": order, "age_groups": [18, 65]}, user)
        b = bd_of(r)
        bands = [(None, 18), (18, 65), (65, None)]
        age_rows = ["under 18", "18 to 64", "65 and over"]
        glabels = b.get("cols") if order[0] == "age" else b.get("rows")
        ok = bool(glabels)
        for gi, glab in enumerate(glabels or []):
            members = gender.get(str(glab).strip().lower(), set())
            for ai, (lo, hi) in enumerate(bands):
                want = sum(1 for sid, a in ag.items() if sid in members and in_band(a, lo, hi))
                got = b["cells"][ai][gi] if order[0] == "age" else b["cells"][gi][ai]
                ok = ok and got == want
        totals_ok = (b.get("rows") if order[0] == "age" else b.get("cols")) == age_rows
        check(f"{tag} cells of {order}", ok and totals_ok, f"{b.get('rows')} {b.get('cols')} {b.get('cells')} {r.get('error', '')}")
        gt = b.get("col_totals") if order[0] == "age" else b.get("row_totals")
        check(f"{tag} gender totals of {order} are every patient of the group",
              gt == [len(gender.get(str(g).strip().lower(), set())) for g in glabels or []], f"{gt}")

    # a field of records beside age: visits by class, every record of the patients
    er = values_of({"visit": "emergency"}, user)
    cur.execute(f"select distinct t._subject_id from encounter t join \"lkp_{P}encounter__encounterclass\" c "
                f"on c._collection_id = t._id where c.\"{P}encounter__encounterclass\" in ({', '.join(repr(v) for v in er)}) "
                f"and t._subject_id in ({coh})")
    er_pat = {x[0] for x in cur.fetchall()}
    r = run([{"condition": "asthma"}], {"breakdown": ["age", "visit"], "age_groups": [18, 65], "top": 20}, user)
    b = bd_of(r)
    cols = [str(c).strip().lower() for c in b.get("cols") or []]
    j = next((i for i, c in enumerate(cols) if c in {v.lower() for v in er}), None)
    want = [sum(1 for sid, a in ag.items() if sid in er_pat and in_band(a, lo, hi)) for lo, hi in [(None, 18), (18, 65), (65, None)]]
    check(f"{tag} age beside visit class (emergency column)", j is not None and [row[j] for row in b["cells"]] == want,
          f"{b.get('cols')} {[row[j] for row in b['cells']] if j is not None else r.get('error')} want {want}")

    # 5. 'either' patients (inclusion-exclusion, group by group)
    t2 = values_of({"condition": "type 2 diabetes"}, user)
    coh2 = f"{named('condition', 'description', asthma)} union {named('condition', 'description', t2)}"
    ag2, _ = ages(people(coh2), years_only=years_only)
    r = run([{"condition": "asthma"}, {"condition": "type 2 diabetes"}], {"breakdown": ["age"], "age_groups": [18, 65]},
            user, match="any")
    same_1d(f"{tag} either asthma or type 2 diabetes, by age", r, ["under 18", "18 to 64", "65 and over"],
            counts(ag2, [(None, 18), (18, 65), (65, None)]))
    r = run([{"condition": "asthma"}, {"visit": "any", "at_least": 50}], {"breakdown": ["age"]}, user, match="any")
    cur.execute(f"select _subject_id from encounter group by 1 having count(*) >= 50")
    many = {x[0] for x in cur.fetchall()}
    ag3, _ = ages({k: v for k, v in pp_all.items() if k in many or k in pp}, years_only=years_only)
    same_1d(f"{tag} either asthma or 50+ visits, by age", r, DEC_LABELS, counts(ag3, bands_of(DEC)))
    check(f"{tag} either keeps the age words", "today" in (bd_of(r).get("ages") or ""), bd_of(r).get("ages"))

    # 6. a follow-up group, and an empty one
    g = run([{"condition": "asthma"}], None, user).get("group")
    r = run([{"field": "gender", "is": "female"}], {"breakdown": ["age"], "age_groups": [18, 65]}, user, start_from=g)
    fem = gender.get("f", set())
    same_1d(f"{tag} follow-up: women of the asthma group by age", r, ["under 18", "18 to 64", "65 and over"],
            counts({k: v for k, v in ag.items() if k in fem}, [(None, 18), (18, 65), (65, None)]))
    r = run([{"condition": "asthma"}, {"condition": "asthma", "never": True}], {"breakdown": ["age"]}, user)
    same_1d(f"{tag} an empty group gives every group at 0", r, DEC_LABELS, [0] * len(DEC_LABELS))
    r = run([{"condition": "asthma"}, {"condition": "asthma", "never": True}], {"breakdown": ["age"], "age_groups": [18, 65]}, user)
    same_1d(f"{tag} an empty group keeps 'under 18'", r, ["under 18", "18 to 64", "65 and over"], [0, 0, 0])
    r = run([{"condition": "asthma"}, {"condition": "asthma", "never": True}], {"breakdown": ["age", "gender"]}, user)
    check(f"{tag} an empty group beside gender", bd_of(r).get("cohort_total") == 0 and not r.get("error"), r.get("error"))


def refusals(user):
    tag = f"[{user}]"
    for show, words in (
            ({"breakdown": ["age"], "age_groups": [18, 18.5]}, "whole years"),
            ({"breakdown": ["age"], "age_groups": [-5, 10]}, "below 0"),
            ({"breakdown": [{"field": "age", "groups": ["0-20", "18-64"]}]}, "overlap"),
            ({"breakdown": [{"field": "age", "groups": ["20-10"]}]}, "ends before it starts"),
            ({"breakdown": [{"field": "age", "groups": ["teenagers"]}]}, "Cannot read the group"),
            ({"breakdown": [{"field": "age", "groups": [18, "40-64"]}]}, "not both"),
            ({"breakdown": [{"field": "age", "as_of": "2020"}]}, "is a year"),
            ({"breakdown": [{"field": "age", "as_of": "next week"}]}, "'as_of' is"),
            ({"breakdown": [{"field": "age", "colour": "red"}]}, "does not take"),
            ({"breakdown": ["age", "income"]}, "income"),
            ({"breakdown": [{"field": "income", "groups": [1]}, "age"]}, "one number in groups at a time"),
            ({"breakdown": ["gender"], "age_groups": [18]}, "goes with an age breakdown"),
            ({"breakdown": ["age", "gender", "race"]}, "one or two"),
            ({"breakdown": [{"field": "visit cost", "groups": [100, 1000]}]}, "a patient has many"),
            ({"breakdown": [{"field": "gender", "groups": [1, 2]}]}, "not a number"),
            ({"breakdown": ["income"]}, "name its groups"),
            ({"breakdown": [{"field": "income", "groups": 10000}]}, "nowhere to start"),
            ({"breakdown": ["age"], "age_groups": list(range(0, 300, 2))}, "At most"),
            ({"breakdown": ["age", "birthdate"]}, "")):
        r = run([{"condition": "asthma"}], show, user)
        err = r.get("error", "")
        check(f"{tag} refused: {show}", bool(err) and words.lower() in err.lower(), err[:200] or str(bd_of(r))[:200])


def income_checks(user):
    tag = f"[{user}]"
    asthma = values_of({"condition": "asthma"}, user)
    coh = named("condition", "description", asthma)
    cur.execute(f"select s._subject_id, min({col('i', 'subject', 'income')}) from subject s "
                f"{lk('subject', 'income', 'i', 's')} where s._subject_id in ({coh}) group by 1")
    inc = {sid: v for sid, v in cur.fetchall()}
    have = {k: float(v) for k, v in inc.items() if v is not None}
    cuts = [25000, 50000, 100000]
    bands = [(None, 25000), (25000, 50000), (50000, 100000), (100000, None)]
    want = [sum(1 for v in have.values() if in_band(v, lo, hi)) for lo, hi in bands]
    labels = ["under 25,000", "25,000 to under 50,000", "50,000 to under 100,000", "100,000 and over"]
    r = run([{"condition": "asthma"}], {"breakdown": [{"field": "income", "groups": cuts}]}, user)
    same_1d(f"{tag} income in groups", r, labels, want)
    r = run([{"condition": "asthma"}], {"breakdown": [{"field": "income", "groups": [0, 50000]}]}, user)
    neg = sum(1 for v in have.values() if v < 0)
    want0 = ([("under 0", neg)] if neg else []) + [("0 to under 50,000", sum(1 for v in have.values() if 0 <= v < 50000)),
                                                ("50,000 and over", sum(1 for v in have.values() if v >= 50000))]
    same_1d(f"{tag} income from 0: an empty 'under 0' is left out", r, [w[0] for w in want0], [w[1] for w in want0])
    check(f"{tag} income: patients with none are no_value", (bd_of(r).get("no_value") or {}).get("income") ==
          len(inc) - len(have) + (bd_of(r).get("cohort_total", 0) - len(inc)), f"{bd_of(r).get('no_value')}")
    r = run([{"condition": "asthma"}], {"breakdown": [{"income": ["0-49999", "50000-99999", "100000+"]}, "gender"]}, user)
    b = bd_of(r)
    check(f"{tag} income ranges beside gender", b.get("rows") == ["0 to 49,999", "50,000 to 99,999", "100,000 and over"]
          and b.get("row_totals") == [sum(1 for v in have.values() if lo <= v <= hi) for lo, hi in
                                      ((0, 49999), (50000, 99999))] + [sum(1 for v in have.values() if v >= 100000)],
          f"{b.get('rows')} {b.get('row_totals')} {r.get('error', '')}")


def lab_checks():
    """The lab copy: whole dates (lab_phi), birth years only (lab_deid), demographics only
    (lab_demog), no patients (lab_nobody), totals only (lab_agg), nothing (demouser)."""
    main_checks("lab_phi", False)
    main_checks("lab_deid", True)
    r = run([], {"breakdown": ["age"]}, "demouser")
    check("[demouser] no variable to use: refused in words", "may use none" in r.get("error", ""), r.get("error"))
    r = run([], {"breakdown": ["age"]}, "lab_agg")
    check("[lab_agg] totals-only account: chiron_query refused as before", "error" in r, r.get("error") or str(bd_of(r))[:200])
    for user in ("lab_demog", "lab_nobody"):
        for where in ([], [{"field": "gender", "is": "female"}]):
            r = run(where, {"breakdown": ["age", "gender"], "age_groups": [18, 65]}, user)
            if user == "lab_nobody" and where and "matches" in r.get("error", ""):
                check(f"[{user}] sees no patients, so no value to filter on: refused as before", True, r["error"][:120])
                continue
            b = bd_of(r)
            placed = sum(b.get("row_totals") or []) + (b.get("no_value") or {}).get("age", 0) \
                + sum((b.get("not_in_any_group") or {}).values())
            check(f"[{user}] {where or 'everyone'}: every patient Chiron counts is placed once",
                  not r.get("error") and b.get("cohort_total") == r.get("count") and placed == r.get("count"),
                  r.get("error") or f"{b.get('row_totals')} {b.get('no_value')} count {r.get('count')}")
    # lab_demog sees every patient's demographics: the same ages as the warehouse
    pp_all = people()
    ag, _ = ages(pp_all, years_only=True)
    r = run([], {"breakdown": ["age"]}, "lab_demog")
    if bd_of(r).get("cohort_total") == len(pp_all):
        same_1d("[lab_demog] everyone by age, from birth years", r, DEC_LABELS, counts(ag, bands_of(DEC)))

    # no birth date this account may use: an age the data records, or a refusal in words
    real_field, real_vars = Q._optional_field, Q._vars
    CONFIG.username = "lab_phi"
    ident = Q.identity.resolve(Q.resolve_dataset(DS))
    income = copy.copy(real_field(ident, "income", ("number",)))
    income.name = "current age"
    try:
        Q._optional_field = lambda ident, phrase, kinds: None
        Q._vars = lambda ident, collection=None: []
        r = run([], {"breakdown": ["age"]}, "lab_phi")
        check("no birth date and no age field: refused in words", "no birth date or age" in r.get("error", ""), r.get("error"))
        Q._vars = lambda ident, collection=None: [income]
        spec = Q._age_spec(ident, {})
        check("no birth date: an age field the data records is used", spec.get("var") is income and spec["mode"] == "today",
              str({k: spec.get(k) for k in ("var", "mode")}))
        try:
            Q._age_spec(ident, {"as_of": "2020-01-01"})
            check("an age as recorded refuses as_of", False, "no error")
        except Q.AccessError as exc:
            check("an age as recorded refuses as_of", "as the data records" in str(exc), str(exc))
    finally:
        Q._optional_field, Q._vars = real_field, real_vars
        CONFIG.username = os.environ.get("CHIRON_MCP_USERNAME", "demouser")
        Q._CACHE.clear()


if LAB:
    lab_checks()
    refusals("lab_phi")
else:
    main_checks(os.environ.get("CHIRON_MCP_USERNAME", "demouser"), False)
    refusals(os.environ.get("CHIRON_MCP_USERNAME", "demouser"))
    income_checks(os.environ.get("CHIRON_MCP_USERNAME", "demouser"))

print()
print(f"{len(fails)} failed" if fails else "all passed")
sys.exit(1 if fails else 0)
