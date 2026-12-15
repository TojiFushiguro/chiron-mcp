"""The seven fixes from the 8 December read of genoquery's answers (Ask-module-map.md):

A1  "the most common X of patients with X" counts every record of the patients, not only
    the records the group was picked by ("women with obesity" -> obesity alone)
B1  a date's range has an average, a date (Postgres has no avg(date): every date range crashed)
B2  every name Ask suggests is accepted back; "procedure cost" finds procedure base cost
B3  a dataset this account may use no variable of says which and why ("No variables.")
B4  `show` refuses an unknown key or a second kind of answer instead of ignoring it
C   Ask is told when the data was last loaded (the dataset home's "Date of last import")
E1  an answer's Query button comes back when the conversation is reopened

In-process against the dev stack (as tests/per_patient.py), as demouser on synthea-10k:
every figure is compared with a direct SQL read of the warehouse. E1 and C also run the real
ask_stream with a fake `claude` on PATH that replays a real chiron_query result, so no
model is used.

    .venv/bin/python tests/genoquery_scan_fixes.py

Exit code 0 means every check held.
"""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import tempfile

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("CHIRON_MCP_USERNAME", "demouser")
TMP = tempfile.mkdtemp()
# E1's conversations and traces go to a scratch state folder, never the server's.
os.environ["CHIRON_MCP_STATE_DIR"] = os.path.join(TMP, "state")
os.environ["CHIRON_MCP_TRACE"] = "1"
os.environ["PATH"] = os.path.join(TMP, "bin") + os.pathsep + os.environ.get("PATH", "")

import ask_e2e as E  # noqa: E402  (the warehouse connection and schema names)

DS = "synthea-10k"
P = DS + "__"
fails: list[str] = []


def check(label: str, cond: bool, detail="") -> None:
    print(f"{'PASS' if cond else 'FAIL'}  {label}  {str(detail)[:300]}", flush=True)
    if not cond:
        fails.append(label)


def sql(q: str) -> list[tuple]:
    import psycopg2

    with psycopg2.connect(E.WAREHOUSE) as conn, conn.cursor() as cur:
        cur.execute(f"set search_path to {DS.replace('-', '_')}")
        cur.execute(q)
        return [tuple(v.isoformat() if hasattr(v, "isoformat") else v for v in r) for r in cur.fetchall()]


def lk(coll: str, short: str, alias: str, on: str) -> str:
    return f'join "lkp_{P}{coll}__{short}" {alias} on {alias}._collection_id = {on}._id'


def col(alias: str, coll: str, short: str) -> str:
    return f'{alias}."{P}{coll}__{short}"'


def lit(values) -> str:
    return ", ".join("'" + str(v).lower().replace("'", "''") + "'" for v in values)


def spellings(cohort_def: list, concept: str) -> list[str]:
    """The values chiron_query put in its filter on `concept` (every spelling it matched)."""
    out: list[str] = []
    for cs in cohort_def or []:
        for e in cs.get("list") or []:
            if e.get("concept_id") == f"{P}{concept}":
                out += list(e.get("categories") or e.get("selected_categories") or [])
                out += [v for v in str(e.get("chiron_text_field_selection") or "").split("\n") if v]
    return out


def run(where, show, match: str = "all", user: str = "demouser") -> dict:
    from chiron_mcp import query
    from chiron_mcp.config import CONFIG

    before = CONFIG.username
    CONFIG.username = user
    try:
        return query.run(DS, where, match, None, show, None)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}
    finally:
        CONFIG.username = before


def rows_of(table: dict) -> list[tuple[str, int]]:
    return list(zip(table.get("rows") or [], table.get("row_totals") or []))


def having(group_sql: str, coll: str, values) -> int:
    """Patients of a group with at least one `coll` record named one of `values` (any spelling case)."""
    return sql(f"select count(distinct r._subject_id) from {coll} r {lk(coll, 'description', 'd', 'r')} "
               f"where r._subject_id in ({group_sql}) and lower({col('d', coll, 'description')}) in ({lit(values)})")[0][0]


def a1() -> None:
    tag = "[A1 top within a group]"
    women = f"select s._subject_id from subject s {lk('subject', 'gender', 'g', 's')} where lower({col('g', 'subject', 'gender')}) = 'f'"
    r = run([{"field": "gender", "is": "female"}, {"condition": "obesity"}], {"top": 5, "of": "condition"})
    obese = spellings(r.get("cohort_def"), "condition__description")
    group = (f"select c._subject_id from condition c {lk('condition', 'description', 'd', 'c')} "
             f"where lower({col('d', 'condition', 'description')}) in ({lit(obese)}) and c._subject_id in ({women})")
    top = r.get("top") or {}
    rows = rows_of(top)
    check(f"{tag} the group is SQL's women with obesity", r.get("count") == sql(f"select count(distinct x) from ({group}) t(x)")[0][0],
          f"tool={r.get('count')} error={r.get('error')}")
    check(f"{tag} 'most common conditions of women with obesity' is more than obesity itself (genoquery's wrong answer)",
          len(rows) == 5 and rows[0][1] == r.get("count") and any("hypertension" in str(x).lower() for x, _ in rows), rows)
    variants = top.get("merged_variants") or {}
    truth = {lab: having(group, "condition", variants.get(lab) or [lab]) for lab, _ in rows}
    check(f"{tag} each row is SQL's count of those women with any record of that condition",
          all(truth[lab] == n for lab, n in rows), f"tool={rows} sql={truth}")
    check(f"{tag} the reply says every condition record was counted",
          "every condition record" in json.dumps(top.get("records_counted") or {}), top.get("records_counted"))

    r = run([{"medication": "metformin"}], {"top": 5, "of": "medication"})
    met = spellings(r.get("cohort_def"), "medication__description")
    group = (f"select m._subject_id from medication m {lk('medication', 'description', 'd', 'm')} "
             f"where lower({col('d', 'medication', 'description')}) in ({lit(met)})")
    rows = rows_of(r.get("top") or {})
    variants = (r.get("top") or {}).get("merged_variants") or {}
    truth = {lab: having(group, "medication", variants.get(lab) or [lab]) for lab, _ in rows}
    check(f"{tag} the medications of metformin users are all their medications, each as SQL counts it",
          len(rows) >= 3 and any("metformin" not in lab.lower() for lab, _ in rows) and all(truth[lab] == n for lab, n in rows),
          f"tool={rows} sql={truth}")
    r = run([{"medication": "metformin"}], {"top": 5, "of": "medication", "which_records": "matching"})
    rows = rows_of(r.get("top") or {})
    check(f"{tag} which_records='matching' still ranks only the records the conditions pick",
          rows and all("metformin" in lab.lower() for lab, _ in rows)
          and "only the medication records" in json.dumps((r.get("top") or {}).get("records_counted")), rows)

    # another field of the very records `where` picks: those records, unless asked otherwise
    r = run([{"visit": "emergency"}], {"top": 3, "of": "encounter description"})
    rows = rows_of(r.get("top") or {})
    check(f"{tag} a field of the picked visits ranks those visits only, and says so",
          len(rows) >= 1 and "only the encounter records" in json.dumps((r.get("top") or {}).get("records_counted")),
          f"{rows} {(r.get('top') or {}).get('records_counted')} {r.get('error')}")

    # two variables: every condition record x the patient's gender
    r = run([{"condition": "obesity"}], {"breakdown": ["condition", "gender"], "top": 3})
    bd = r.get("breakdown") or {}
    obese = spellings(r.get("cohort_def"), "condition__description")
    group = (f"select c._subject_id from condition c {lk('condition', 'description', 'd', 'c')} "
             f"where lower({col('d', 'condition', 'description')}) in ({lit(obese)})")
    ok, seen = True, []
    for i, lab in enumerate(bd.get("rows") or []):
        vals = (bd.get("merged_variants") or {}).get(lab) or [lab]
        for j, g in enumerate(bd.get("cols") or []):
            gv = (bd.get("merged_variants") or {}).get(g) or [g]
            n = sql(f"select count(distinct r._subject_id) from condition r {lk('condition', 'description', 'd', 'r')} "
                    f"join subject s on s._subject_id = r._subject_id {lk('subject', 'gender', 'g', 's')} "
                    f"where r._subject_id in ({group}) and lower({col('d', 'condition', 'description')}) in ({lit(vals)}) "
                    f"and {col('g', 'subject', 'gender')} in ({', '.join(repr(v) for v in gv)})")[0][0]
            seen.append((lab, g, bd["cells"][i][j], n))
            ok = ok and bd["cells"][i][j] == n
    check(f"{tag} a breakdown by condition and gender of patients with obesity: every cell as SQL counts it",
          ok and len(seen) >= 4, seen)

    # 'either' (inclusion-exclusion) stays exact with every record counted
    r = run([{"condition": "asthma"}, {"field": "gender", "is": "female"}], {"breakdown": ["condition"]}, match="any")
    bd = r.get("breakdown") or {}
    asthma = sql(f"select distinct lower({col('d', 'condition', 'description')}) from condition c "
                 f"{lk('condition', 'description', 'd', 'c')} where lower({col('d', 'condition', 'description')}) like 'asthm%'")
    union = (f"select c._subject_id from condition c {lk('condition', 'description', 'd', 'c')} "
             f"where lower({col('d', 'condition', 'description')}) in ({lit([a for (a,) in asthma])}) union {women}")
    pairs = rows_of(bd)[:5]
    # each condition as Ask spells it out for a filter (cut-off spellings such as "Asthm" too)
    truth = {lab: having(union, "condition", spellings(run([{"condition": lab}], None).get("cohort_def"), "condition__description"))
             for lab, _ in pairs}
    check(f"{tag} 'asthma or women' by condition: each group as SQL counts it",
          pairs and all(truth[lab] == n for lab, n in pairs), f"tool={pairs} sql={truth} error={r.get('error')}")


def b1() -> None:
    tag = "[B1 date ranges]"
    women = f"select s._subject_id from subject s {lk('subject', 'gender', 'g', 's')} where lower({col('g', 'subject', 'gender')}) = 'f'"
    r = run([{"field": "gender", "is": "female"}], {"range": "birthdate"})
    rg = r.get("range") or {}
    b = col("b", "subject", "birthdate")
    lo, hi, avg = sql(f"select min({b}), max({b}), to_timestamp(avg(extract(epoch from {b})))::date from subject s "
                      f"{lk('subject', 'birthdate', 'b', 's')} where s._subject_id in ({women})")[0]
    check(f"{tag} the birthdates of women: no crash, lowest and highest as SQL", not r.get("error") and rg.get("min") == lo
          and rg.get("max") == hi, f"tool={rg} sql={(lo, hi)} error={r.get('error')}")
    check(f"{tag} their average is a date, the one SQL gives", rg.get("average") == avg, f"tool={rg.get('average')} sql={avg}")
    r = run([{"condition": "asthma"}], {"range": "condition start"})
    check(f"{tag} a record's date (asthma's start) has a range too", not r.get("error") and re.match(r"\d{4}-\d\d-\d\d$", str((r.get("range") or {}).get("average"))),
          r.get("range") or r.get("error"))
    r = run([], {"range": "income"})
    rg = r.get("range") or {}
    check(f"{tag} a number's range is unchanged (a number, not a date)", isinstance(rg.get("average"), (int, float)), rg or r.get("error"))


def b2() -> None:
    tag = "[B2 names]"
    from chiron_mcp import identity, query

    ident = identity.resolve(DS)
    pool = query.catalogue(ident)
    back = [v.label() for v in pool if query.resolve_field(ident, v.label()).cid != v.cid]
    check(f"{tag} every variable is found again by the name Ask gives it", not back, back)
    for phrase, want in (("medication total cost", "medication__totalcost"), ("procedure cost", "procedure__base_cost"),
                         ("proceedure base cost", "procedure__base_cost"), ("visit cost", "encounter__total_claim_cost"),
                         ("medication totalcost", "medication__totalcost")):
        try:
            got = query.resolve_field(ident, phrase).cid
        except Exception as exc:  # noqa: BLE001
            got = str(exc)
        check(f"{tag} {phrase!r} finds {want}", got == P + want, got)
    try:
        query.resolve_field(ident, "cost")
        msg = ""
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)
    named = re.search(r"could mean (.*?)\. Say which", msg)
    names = named.group(1).split(", ") if named else []
    ok = bool(names) and all(query.resolve_field(ident, n) for n in names)
    check(f"{tag} each name in \"'cost' could mean ...\" is accepted back", ok, msg)
    try:
        query.resolve_field(ident, "procedure widgets")
        msg = ""
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)
    check(f"{tag} an unknown name lists the closest of that table first, not the first 30 variables",
          "on procedure records" in msg and "The closest: procedure" in msg, msg)


def b3() -> None:
    tag = "[B3 no usable variables]"
    from chiron import models

    from chiron_mcp import identity, query

    empty = None
    for d in models.Dataset.objects.all().order_by("unique_id"):
        try:
            ident = identity.resolve(d.unique_id)
        except Exception:  # noqa: BLE001
            continue
        if ident.access_level in ("phi", "deid") and ident.can_view_workspace and not query.catalogue(ident):
            empty = d.unique_id
            break
    if empty:
        from chiron_mcp import server as S

        r = S.chiron_query(empty, [{"condition": "asthma"}])
        err = r.get("error") or ""
        check(f"{tag} {empty}: the refusal names the dataset and the reason, not 'No variables.'",
              empty in err and "variables of" in err and "No variables." not in err, err)
    else:
        print(f"SKIP  {tag} no dataset here where this account sees no variable; the message is checked by hand below")
    real = query.catalogue
    try:
        query.catalogue = lambda ident: []
        ident = identity.resolve(DS)
        try:
            query.resolve_field(ident, "gender")
            msg = ""
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
    finally:
        query.catalogue = real
    check(f"{tag} with nothing usable, a field's refusal says which dataset and that no question can be answered",
          "variables of" in msg and DS in msg and "No variables." not in msg, msg)


def b4() -> None:
    tag = "[B4 show keys]"
    asthma = [{"condition": "asthma"}]
    for show, words in (({"top": 3, "of": "condition", "sort": "asc"}, "does not take 'sort'"),
                        ({"breakdown": ["gender"], "list": ["birthdate"]}, "one kind of answer at a time"),
                        ({"report": {"name": "x", "colums": ["birthdate"]}}, "does not take 'colums'"),
                        ({"of": "condition"}, "does not take 'of'"),
                        ({"top": 3, "which_records": "some"}, "which_records is")):
        r = run(asthma, show)
        check(f"{tag} {json.dumps(show)} is refused, not half-answered", words in (r.get("error") or ""), r.get("error") or list(r))
    for show, key in (({"breakdown": ["gender"], "top": 3}, "breakdown"), ({"top": 3, "of": "condition", "count": True}, "top"),
                      ({"list": ["birthdate"], "limit": 2}, "rows"), ({"count": True}, "count"),
                      ({"records": {"of": "condition"}, "limit": 3}, "records")):
        r = run([{"field": "birthdate", "is": "1929-12-14"}] if key == "records" else asthma, show)
        check(f"{tag} {json.dumps(show)} still works", not r.get("error") and key in r, r.get("error"))


def c_last_load() -> None:
    tag = "[C last updated]"
    from chiron import models

    from chiron_mcp import query
    from chiron_mcp import server as S
    from chiron_mcp import webapp

    load = query.last_load(DS)
    done = (models.EtlLog.objects.filter(dataset=DS, status=models.EtlLog.Status.ETL_COMPLETED)
            .order_by("-start_date").first())
    if done:
        want = done.start_date.date().isoformat()
    else:
        dates = [d for log in models.EtlLog.objects.filter(dataset=DS)
                 for pair in log.sourceetllog_set.values_list("load_end_date", "load_start_date") for d in pair if d]
        want = max(dates).date().isoformat() if dates else None
    check(f"{tag} the last load is Chiron's (its dataset home's date, or the last load that loaded data)",
          (load or {}).get("date") == want, f"tool={load} chiron={want}")
    brief = webapp.plain_brief(DS, "demouser", False)
    check(f"{tag} the dataset brief the model gets says when the data was last loaded",
          f"Data last loaded into Chiron: {want}" in brief if want else "no record of when" in brief, brief.split("\n")[0])
    rows = (S.chiron_datasets(DS).get("datasets") or [{}])
    check(f"{tag} chiron_datasets says it too", rows[0].get("last_loaded") == want, rows[0].get("last_loaded"))


FAKE = r'''#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_LOG"], "a") as fh:
    fh.write(json.dumps(sys.argv) + "\n")
spec = json.load(open(os.environ["FAKE_SPEC"]))
def out(ev): print(json.dumps(ev), flush=True)
out({"type": "system", "subtype": "init", "model": "fake", "claude_code_version": "0"})
out({"type": "assistant", "message": {"id": "m1", "content": [{"type": "tool_use", "id": "t1",
     "name": "mcp__chiron__chiron_query", "input": spec["input"]}]}})
out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1",
     "content": [{"type": "text", "text": json.dumps(spec["result"])}]}]}})
out({"type": "result", "subtype": "success", "is_error": False, "result": spec["answer"]})
'''


def e1() -> None:
    tag = "[E1 Query buttons kept]"
    from chiron_mcp import trace as tracing
    from chiron_mcp import webapp

    os.makedirs(os.path.join(TMP, "bin"), exist_ok=True)
    fake = os.path.join(TMP, "bin", "claude")
    with open(fake, "w") as fh:
        fh.write(FAKE)
    os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
    log = os.path.join(TMP, "claude.log")
    os.environ.update(FAKE_LOG=log, FAKE_SPEC=os.path.join(TMP, "spec.json"))

    def ask(where, show, answer):
        result = run(where, show)
        with open(os.environ["FAKE_SPEC"], "w") as fh:
            json.dump({"input": {"dataset": DS, "where": where, "show": show}, "result": result, "answer": answer}, fh)
        events = list(webapp.ask_stream("A question", DS, "demouser", False, None))
        return result, events

    n = run([{"condition": "asthma"}], None).get("count")
    result, events = ask([{"condition": "asthma"}], None, f"**{n:,}** patients have asthma.")
    tid = next((p for e, p in events if e == "thread"), None)
    live = next((p for e, p in events if e == "cohort"), None)
    check(f"{tag} the live answer has its Query button", live and live.get("subject_count") == n, live)
    turns = tracing.turns(webapp._trace_root(), tid, "demouser")
    kept = (turns[-1] if turns else {}).get("cohort")
    check(f"{tag} the answer kept on the server carries the same button (cohort and count)",
          kept and kept.get("cohort_def") == live.get("cohort_def") and kept.get("subject_count") == n
          and not turns[-1].get("button_lost"), kept)
    entry = webapp.THREADS.entry(tid)
    mine, _ = webapp.gated_turns(entry, tid, "demouser")
    check(f"{tag} reopened by its asker, the conversation gives the button back", bool(mine and mine[-1].get("cohort")),
          mine[-1].keys() if mine else None)
    with open(log) as fh:
        argv = json.loads(fh.read().strip().split("\n")[-1])
    check("[C last updated] the model's first prompt carries the last load date",
          "Data last loaded into Chiron" in " ".join(argv) or "no record of when this dataset was loaded" in " ".join(argv),
          [a[:120] for a in argv if "Dataset" in a][:1])

    # one group of a breakdown counted over every record: its button is that group's patients
    women_obese = [{"field": "gender", "is": "female"}, {"condition": "obesity"}]
    top = run(women_obese, {"top": 3, "of": "condition"}).get("top") or {}
    second = rows_of(top)[1] if len(rows_of(top)) > 1 else (None, None)
    result, events = ask(women_obese, {"top": 3, "of": "condition"},
                         f"**{second[1]:,}** of these women also have {second[0]}." if second[1] else "none")
    live = next((p for e, p in events if e == "cohort"), None)
    check(f"{tag} an answer leading with one group (another condition of women with obesity) gets that group's button",
          live and live.get("subject_count") == second[1], f"want {second} got {live and live.get('subject_count')}")


def main() -> int:
    from chiron_mcp.bootstrap import ensure_django

    ensure_django()
    for part in (a1, b1, b2, b3, b4, c_last_load, e1):
        try:
            part()
        except Exception as exc:  # noqa: BLE001
            import traceback

            traceback.print_exc()
            check(f"{part.__name__} ran", False, f"{type(exc).__name__}: {exc}")
    print("all passed" if not fails else f"{len(fails)} failed: {fails}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
