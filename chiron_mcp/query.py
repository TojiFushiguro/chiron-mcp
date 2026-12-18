"""chiron_query: a question described in plain terms in; Chiron's own answer out (plan P2).

The model says WHAT it wants ("lab HbA1c >= 6.5", "condition COPD, never", "at least 3
emergency visits") and this module does the mechanics a model gets wrong:

- finds the table, variable and every recorded spelling of each value (dictionary.py,
  plus the values Chiron itself holds);
- gives every condition its own group (criteria set), so "asthma and COPD" means two
  records of a patient, never one record that is both, while a lab's name and its value
  stay on the same record;
- turns strict limits into Chiron's inclusive ones exactly ("over 4,500" is just above
  4,500, not 4,501), and dates likewise;
- writes count rules Chiron can read ("at least 3", "exactly 0" for "never");
- does "either" across tables by exact inclusion-exclusion of Chiron's own counts;
- then counts, breaks down, lists or gives a value range with Chiron's engine, and says
  in Chiron's own words what was counted.

Nothing here invents a figure: every number comes from Chiron. When a question can't be
expressed, it says so instead of dropping a condition.
"""

from __future__ import annotations

import contextlib
import copy
import difflib
import html
import itertools
import json
import os
import re
import time
from datetime import date, datetime, timedelta
from typing import Any

from chiron_mcp import dictionary as D
from chiron_mcp import identity
from chiron_mcp.identity import AccessError

KINDS = {
    "CohortDefCategory": "category", "CohortDefBoolean": "category",
    "CohortDefText": "text", "CohortDefTextCustomSort": "text", "CohortDefOntology": "ontology",
    "CohortDefNumber": "number", "CohortDefNumberWithCategories": "number",
    "CohortDefDate": "date", "CohortDefDateDeid": "year", "CohortDefDetailedAge": "age",
}
SPEC_HELP = (
    "Each item of `where` is one condition, for example: {'condition': 'asthma'}; "
    "{'condition': 'COPD', 'never': true}; {'lab': 'HbA1c', 'op': '>=', 'value': 6.5}; "
    "{'medication': 'metformin'}; {'visit': 'emergency', 'at_least': 3}; "
    "{'condition': 'any', 'at_least': 3} (3 or more condition records of any kind); "
    "{'condition': 'hypothyroidism', 'year_between': [2010, 2015]}; "
    "{'field': 'income', 'op': '>', 'value': 150000}; {'field': 'gender', 'is': 'female'}; "
    "{'field': 'death date', 'has_value': true}; {'field': 'birthdate', 'before': '1945-01-01'}; "
    "{'visit': 'self-pay', 'with': [{'field': 'cost', 'op': '>', 'value': 1000}]}."
)
TABLE_KEYS = {w: coll for coll, words in D.TABLES.items() if coll != "subject" for w in words}
TABLE_KEYS.update({"lab": "observation", "vital": "observation", "test": "observation"})
_COUNT_KEYS = {"at_least": "at least", "at_most": "at most", "exactly": "exactly",
               "more_than": "more than", "fewer_than": "fewer than", "less_than": "fewer than"}
_OPS = {">": ">", ">=": ">=", "≥": ">=", "<": "<", "<=": "<=", "≤": "<=", "=": "=", "==": "=",
        "over": ">", "above": ">", "more than": ">", "greater than": ">", "at least": ">=",
        "under": "<", "below": "<", "less than": "<", "fewer than": "<", "at most": "<=",
        "equals": "=", "is": "="}

_CACHE: dict[str, Any] = {}


class Var:
    """One Chiron variable (concept) as this identity may use it."""

    def __init__(self, concept, cid: str, collection: str, short: str, kind: str | None):
        self.concept, self.cid, self.collection, self.short, self.kind = concept, cid, collection, short, kind
        self.name = concept.name or short

    def label(self) -> str:
        return f"{self.collection} {self.name}"


class Clause:
    """One condition: filters on ONE record of one table (or on the patient), plus how
    many such records the patient must have."""

    def __init__(self, collection: str, text: str):
        self.collection, self.text = collection, text
        self.filters: list[tuple[Var, dict, str]] = []  # (variable, Chiron filter fields, what it means)
        self.count_rule: tuple[str, int] | None = None
        # a kind of record with nothing named ({"condition": "any", "at_least": 3}): a group
        # of its own with no filter, which Chiron counts as every record of that kind
        self.any_record = False
        self.matched: list[dict] = []
        # dated against another record: {"before", "after" (days), "from" ("start"/"end" of
        # that record), "target" (its Clause)}; Chiron's relative-to-other-event rule
        self.within: dict | None = None


# --- what the identity can see -------------------------------------------------------------
# Everything kept between calls is keyed by what decides it, never by the dataset alone. One
# process may serve many people: the Ask web server builds every person's dataset brief and
# starter questions in-process, and the hosted MCP endpoint answers every signed-in person
# from one process. Keyed by dataset alone, the first person's variables (and the values
# listed for them) became everyone's.
_CATALOGUE_TTL = 300.0  # seconds; a long-lived process re-reads the dictionary this often


def _rights_key(ident) -> str:
    """What decides the variables an identity may use: the dataset, the level Chiron's code
    is given (the ceiling applied) and its permission groups. Two accounts alike in these
    share a catalogue; no others do."""
    if getattr(ident, "_rights_key", None) is None:
        cu = identity.checked_chironuser(ident)
        groups = ",".join(str(pk) for pk in sorted(cu.permission_groups.values_list("pk", flat=True)))
        ident._rights_key = f"{ident.dataset_id}:{ident.access_level}:{groups}"
    return ident._rights_key


def _subject_key(ident) -> str:
    """"" when the identity may see every patient of the dataset; otherwise Chiron's own hash
    of the patients its permission groups allow (chiron/cache/hashing.py, what Chiron keys
    its own caches by). A value list or a count computed over one person's patients is never
    served to a person who sees other patients."""
    if getattr(ident, "_subject_key", None) is None:
        cu = identity.checked_chironuser(ident)
        if cu.list_concepts_for_allowed_subjects() is None:
            ident._subject_key = ""
        else:
            from chiron.cache import hashing

            ident._subject_key = "p" + hashing.create_subject_permission_hash(cu)[:12]
    return ident._subject_key


def catalogue(ident) -> list[Var]:
    key = f"cat:{_rights_key(ident)}"
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < _CATALOGUE_TTL:
        return hit[1]
    from chiron import models

    cu = identity.checked_chironuser(ident)
    out = []
    for c in (models.Concept.objects.filter(collection__dataset=ident.dataset, published=True)
              .select_related("collection")):
        try:
            if not c.user_can_use_concept_in_cohort_def(cu)[0]:
                continue
            proc = c.get_cohort_def_processor(cu)
        except Exception:  # noqa: BLE001
            continue
        parts = c.permanent_id.split("__")
        if len(parts) < 3:
            continue
        out.append(Var(c, c.permanent_id, parts[1], "__".join(parts[2:]),
                       KINDS.get(type(proc).__name__) if proc else None))
    _CACHE[key] = (time.time(), out)
    return out


def _vars(ident, collection: str | None = None) -> list[Var]:
    return [v for v in catalogue(ident) if collection is None or v.collection == collection]


def _var(ident, collection: str, short: str) -> Var | None:
    return next((v for v in _vars(ident, collection) if v.short == short), None)


# --- datasets --------------------------------------------------------------------------------
def resolve_dataset(name: str) -> str:
    """A dataset id from its id, display name or a usual name for it ("Synthea 300")."""
    from chiron_mcp import server as S

    rows = (S.chiron_datasets() or {}).get("datasets") or []
    n = D.norm(name)
    flat = n.replace(" ", "")

    def words(r):
        return [D.norm(r["dataset_id"]), D.norm(r.get("name")), *map(D.norm, D.DATASET_WORDS.get(r["dataset_id"], ()))]

    hits = [r for r in rows if flat in {w.replace(" ", "") for w in words(r) if w}]
    if not hits:
        toks = set(n.split())
        scored = []
        for r in rows:
            best = max((len(w.split()) for w in words(r) if w and set(w.split()) <= toks), default=0)
            if best:
                scored.append((best, r))
        if scored:
            top = max(s for s, _ in scored)
            hits = [r for s, r in scored if s == top]
    usable = [r for r in rows if r.get("accessible")]
    names = ", ".join(f"{r.get('name') or r['dataset_id']} ({r['dataset_id']})" for r in usable) or "none"
    if len(hits) != 1:
        raise AccessError(
            f"There is no dataset called {name!r} here, so this cannot be answered from it. "
            f"Datasets you can use: {names}. Say plainly that {name!r} is not available; do not "
            "answer from another dataset unless the user asks for that one."
            if not hits else
            f"{name!r} could be {', '.join(r['dataset_id'] for r in hits)}. Say which one.")
    r = hits[0]
    if not r.get("accessible"):
        raise AccessError(f"You have no access to {r.get('name') or r['dataset_id']}: {r.get('reason')}. "
                          f"Datasets you can use: {names}.")
    return r["dataset_id"]


# --- variables -------------------------------------------------------------------------------
def require_variables(ident) -> None:
    """Refuse, with the reason, when this person may use no variable of the dataset at all.
    Every question then failed with "No variables." (or "This dataset has no condition
    records."), which said neither which dataset nor why (genoquery, synthea-small)."""
    if catalogue(ident):
        return
    from chiron import models

    cu = identity.checked_chironuser(ident)
    shown = getattr(ident.dataset, "display_name", None) or ident.dataset_id
    name = shown if shown == ident.dataset_id else f"{shown} ({ident.dataset_id})"
    published = list(models.Concept.objects.filter(collection__dataset=ident.dataset, published=True))
    if not published:
        raise AccessError(f"{name} has no published variables yet (its data dictionary "
                          "is not published in Chiron), so no question can be answered from it. Say so plainly.")
    reasons: dict[str, int] = {}
    for c in published:
        try:
            ok, why = c.user_can_use_concept_in_cohort_def(cu)
        except Exception as exc:  # noqa: BLE001
            ok, why = False, str(exc)
        if not ok:
            reasons[str(why or "")] = reasons.get(str(why or ""), 0) + 1
    why = max(reasons, key=reasons.get) if reasons else ""
    if "permission to view" in why:
        because = ("Chiron's permission groups decide who may use which variables, and this account is in none "
                   "that gives access to them. An admin of Chiron can add the account to one.")
    elif "PHI" in why:
        because = "they hold identifying data, and this account's access is de-identified."
    elif "aggregated" in why:
        because = "they hold data that can't be shown as aggregate figures, and this account sees aggregates only."
    else:
        because = f"Chiron says: {why or 'they cannot be used in a query by this account'}"
    raise AccessError(f"This account may use none of the {len(published)} variables of {name}: "
                      f"{because} So no question can be answered from it; say so plainly "
                      "and do not answer from another dataset unless the user asks for that one.")


def _flat(text) -> str:
    """norm() without spaces: "medication total cost" and "medication totalcost" agree."""
    return D.norm(text).replace(" ", "")


def _table_of(ident, words: str) -> str | None:
    """The collection a word for a kind of record names ("visit", "lab", "patient"), or a
    collection by its own id or name."""
    if words in TABLE_KEYS:
        return TABLE_KEYS[words]
    if words in {D.norm(w) for w in D.TABLES.get("subject", ())}:
        return "subject"
    return _collection_named(ident, words)


def _names_of(v: Var) -> set[str]:
    """Every exact name a variable answers to, normalised: its id, short name, display name
    and both with its table in front. The last one is how Ask names it back (Var.label), so
    a name Ask suggests is always accepted."""
    return {D.norm(v.cid), D.norm(v.short), D.norm(v.name), D.norm(f"{v.collection} {v.short}"), D.norm(v.label())}


def _suggest(pool: list[Var], n: str, k: int = 12) -> list[Var]:
    """The variables closest to a phrase, best first: shared words, then spelling."""
    words = set(n.split())

    def score(v: Var):
        names = [D.norm(v.name), D.norm(v.short), D.norm(v.label())]
        shared = max(len(words & set(x.split())) for x in names)
        close = max(difflib.SequenceMatcher(None, n, x).ratio() for x in names)
        return (-shared, -close)

    return sorted(pool, key=score)[:k]


def _say(vs: list[Var]) -> str:
    """Variables by the names Ask accepts back (the id when two share a name)."""
    labels = [v.label() for v in vs]
    return ", ".join(v.cid if labels.count(v.label()) > 1 else v.label() for v in vs)


def resolve_field(ident, phrase: str, collection: str | None = None) -> Var:
    n = D.norm(phrase)
    pool = _vars(ident, collection)
    if not pool:
        if collection is None or not catalogue(ident):
            require_variables(ident)
        raise AccessError(f"This dataset has no {collection} records.")
    # 1) its own id or short name, or the name Ask gives it ("encounter total claim cost")
    hits = [v for v in pool if n in (D.norm(v.cid), D.norm(v.short), D.norm(f"{v.collection} {v.short}"),
                                     D.norm(v.label()))]
    # 2) the dictionary's words for it
    if not hits:
        hits = [v for v in pool if n in {D.norm(w) for w in D.FIELDS.get(v.collection, {}).get(v.short, ())}]
    # 3) its display name
    if not hits:
        hits = [v for v in pool if n == D.norm(v.name)]
    # 4) the same, spaced differently ("medication total cost" for "medication totalcost")
    if not hits:
        hits = [v for v in pool if _flat(n) in {x.replace(" ", "") for x in _names_of(v)}]
    # 5) a kind of record, then the variable ("procedure cost", "visit payer"): found among
    #    that table's variables only (and when it is not there, the closest of that table)
    if not hits and collection is None:
        words = n.split()
        for k in (2, 1):
            coll = _table_of(ident, " ".join(words[:k])) if len(words) > k else None
            if coll and _vars(ident, coll):
                return resolve_field(ident, " ".join(words[k:]), coll)
    # 6) close spelling ("proceedure base cost")
    if not hits:
        names = ({D.norm(v.name): v for v in pool} | {D.norm(v.short): v for v in pool}
                 | {D.norm(v.label()): v for v in pool})
        close = difflib.get_close_matches(n, list(names), n=2, cutoff=0.86)
        hits = [names[c] for c in close][:1]
    hits = list({v.cid: v for v in hits}.values())
    if len(hits) > 1:
        # a patient-level variable wins over a record field of the same name ("date")
        subj = [v for v in hits if v.collection == "subject"]
        if len(subj) == 1:
            hits = subj
    if len(hits) != 1:
        if hits:
            raise AccessError(f"{phrase!r} could mean {_say(hits[:30])}. Say which, with one of these names "
                              "exactly as written here.")
        raise AccessError(f"No variable called {phrase!r}" + (f" on {collection} records" if collection else "")
                          + f". The closest: {_say(_suggest(pool, n))}. Use one of these names exactly as "
                          "written here, or say plainly that the dataset does not hold it.")
    return hits[0]


# --- values ----------------------------------------------------------------------------------
def _groups(ident, var: Var) -> tuple[list[dict], dict]:
    """A variable's recorded values, spelling variants merged. Listing them reads every
    record (seconds to a minute on large tables) and every question runs a fresh Chiron MCP
    process, so the list is also kept on disk until the dataset is next loaded (or a week).
    It holds the variable's values only, never patient data."""
    if _identifying(var):
        # Never from a cache another identity filled: an account without subject details
        # is refused a name field here, before any copy of its values is looked at.
        from chiron_mcp import server as S

        S._require_concept_viewable(ident, var.concept, "listed")
    key = _values_key(ident, var)
    if key in _CACHE:
        return _CACHE[key]
    path = _value_cache_file(ident.dataset_id, _values_name(ident, var.cid))
    stamp = _etl_stamp(ident.dataset_id)
    try:
        cached = json.loads(path.read_text())
        if cached.get("stamp") == stamp and time.time() - cached.get("made", 0) < 7 * 86400:
            _CACHE[key] = (cached["groups"], cached["counts"])
            return _CACHE[key]
    except (OSError, ValueError, KeyError):
        pass
    from chiron_mcp import server as S

    counts = S._value_counts(ident, [], var.concept)
    groups, _ = S._groups(counts, 10 ** 6)
    _CACHE[key] = (groups, counts)
    if _identifying(var):
        return _CACHE[key]  # names, ids, addresses: kept in memory for this question only
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"stamp": stamp, "made": time.time(), "groups": groups,
                                   "counts": {str(k): v for k, v in counts.items()}}))
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except OSError:
        pass
    return _CACHE[key]


SMALL_TABLES = 200_000  # records; listing values of a table this size takes a second or two


def _values_name(ident, name: str) -> str:
    """The cache file's name for this identity: the plain name for someone who sees every
    patient (so lists made before stay good), and one of its own per set of visible patients
    otherwise."""
    sub = _subject_key(ident)
    return f"{name}__{sub}" if sub else name


def _values_key(ident, var: Var) -> str:
    """Where a variable's value list is kept in this process. Identities that see the same
    patients share it. A variable whose values identify people, or that is flagged PHI (its
    values differ by level: the de-identified forms), is shared only between identities
    with the same rights, so in a process that serves several people a list made for one
    who may see names is never the next person's."""
    key = f"vals:{ident.dataset_id}:{var.cid}:{_subject_key(ident)}"
    if _identifying(var):
        key += f":{_rights_key(ident)}:{int(bool(ident.can_view_subject_details))}"
    return key


def cached_groups(ident, var: Var):
    """A variable's merged values if they are cached, or cheap to list (a small table);
    None otherwise, so a caller in a hurry never triggers a full scan."""
    if _identifying(var):
        return None  # never from any cache, and never listed in a summary
    key = _values_key(ident, var)
    if key in _CACHE:
        return _CACHE[key][0]
    try:
        cached = json.loads(_value_cache_file(ident.dataset_id, _values_name(ident, var.cid)).read_text())
        if cached.get("stamp") == _etl_stamp(ident.dataset_id):
            return cached["groups"]
    except (OSError, ValueError, KeyError):
        pass
    if _table_rows(ident, var.collection) <= SMALL_TABLES:
        return _groups(ident, var)[0]
    return None


def _table_rows(ident, collection: str) -> int:
    key = f"rows:{ident.dataset_id}:{collection}"
    if key not in _CACHE:
        try:
            import sqlalchemy as sa
            from django.conf import settings

            if "engine" not in _CACHE:
                _CACHE["engine"] = sa.create_engine(settings.CHIRON_SQL_ALCHEMY_CONNECTION_STRING, pool_size=1)
            schema = ident.dataset.unique_id.replace("-", "_")
            with _CACHE["engine"].connect() as conn:
                row = conn.execute(sa.text(
                    "select reltuples::bigint from pg_class c join pg_namespace n on n.oid = c.relnamespace "
                    "where n.nspname = :s and c.relname = :t"), {"s": schema, "t": collection}).fetchone()
            _CACHE[key] = int(row[0]) if row and row[0] and row[0] > 0 else 10 ** 9
        except Exception:  # noqa: BLE001
            _CACHE[key] = 10 ** 9
    return _CACHE[key]


def units_by_name(ident, collection: str, refresh: bool = False) -> dict | None:
    """{lab name: [units it is recorded in]} for a collection that has a name and a units
    variable (labs and vitals), from the warehouse: one distinct scan, no patient counts,
    kept on disk like value lists. None when the collection has no units variable."""
    name_var = _var(ident, collection, D.NAME_FIELD.get(collection) or "")
    unit_var = _var(ident, collection, "units")
    if not name_var or not unit_var:
        return None
    if _subject_key(ident):
        # The statement below reads the lookup tables directly, without Chiron's permission
        # clause: it would name labs recorded only for patients this identity may not see.
        return None
    path = _value_cache_file(ident.dataset_id, f"{collection}__units_by_name")
    stamp = _etl_stamp(ident.dataset_id)
    if not refresh:
        try:
            cached = json.loads(path.read_text())
            if cached.get("stamp") == stamp:
                return cached["units"]
        except (OSError, ValueError, KeyError):
            pass
    import sqlalchemy as sa
    from django.conf import settings

    if "engine" not in _CACHE:
        _CACHE["engine"] = sa.create_engine(settings.CHIRON_SQL_ALCHEMY_CONNECTION_STRING, pool_size=1)
    schema = ident.dataset.unique_id.replace("-", "_")
    n_tab, u_tab = f"lkp_{name_var.cid}", f"lkp_{unit_var.cid}"
    sql = (f'select distinct n."{name_var.cid}", u."{unit_var.cid}" from "{schema}"."{n_tab}" n '
           f'join "{schema}"."{u_tab}" u on u._collection_id = n._collection_id')
    with _CACHE["engine"].connect() as conn:
        rows = conn.execute(sa.text(sql)).fetchall()
    groups, _ = _groups(ident, name_var)
    label_of = {v: g["label"] for g in groups for v in g["values"]}
    out: dict[str, list] = {}
    for name, unit in rows:
        if name is None or unit is None:
            continue
        units = out.setdefault(label_of.get(name, name), [])
        if str(unit) not in units:
            units.append(str(unit))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"stamp": stamp, "units": out}))
        os.chmod(path, 0o600)
    except OSError:
        pass
    return out


def cached_units(ident, collection: str) -> dict | None:
    if _subject_key(ident) or not _var(ident, collection, "units") or not _var(ident, collection, D.NAME_FIELD.get(collection) or ""):
        return None  # as units_by_name: never for an identity limited to some patients or without both variables
    try:
        cached = json.loads(_value_cache_file(ident.dataset_id, f"{collection}__units_by_name").read_text())
        if cached.get("stamp") == _etl_stamp(ident.dataset_id):
            return cached["units"]
    except (OSError, ValueError, KeyError):
        pass
    return None


def warm(dataset_id: str) -> list[str]:
    """List every category variable's values once, so later questions find them cached."""
    ident = identity.resolve(dataset_id)
    done = []
    for v in catalogue(ident):
        if v.kind in ("category", "text") and not _identifying(v):
            try:
                n = len(_groups(ident, v)[0])
                done.append(f"{v.cid}: {n} values")
            except Exception as exc:  # noqa: BLE001
                done.append(f"{v.cid}: {type(exc).__name__}: {exc}"[:200])
    for coll in sorted({v.collection for v in catalogue(ident)}):
        try:
            u = units_by_name(ident, coll, refresh=True)
            if u is not None:
                done.append(f"{coll} units: {len(u)} names")
        except Exception as exc:  # noqa: BLE001
            done.append(f"{coll} units: {type(exc).__name__}: {exc}"[:200])
    done += warm_ranges(ident)
    return done


def warm_ranges(ident) -> list[str]:
    """The range of every common lab and vital over the whole dataset, once, so the first
    question about one does not wait a minute (a vital recorded at every visit has millions
    of results; see _statistics). Common: recorded for a twentieth of the patients or more.
    A rarer lab's range is quick live."""
    done = []
    patients = _table_rows(ident, "subject")
    for coll, name_field in D.NAME_FIELD.items():
        value_field = D.VALUE_FIELD.get(coll)
        name_var = _var(ident, coll, name_field) if value_field else None
        value_var = _var(ident, coll, value_field) if value_field else None
        if not name_var or not value_var or _identifying(name_var):
            continue
        groups, _ = _groups(ident, name_var)
        for g in groups:
            if g.get("approx", 0) < max(1000, patients // 20):
                continue
            t = time.time()
            try:
                r = _stats(ident, None, [], {"range": {coll: g["label"]}})  # the tool's own path and key
                done.append(f"{coll} range of {g['label']}: {r.get('min')} to {r.get('max')}, {time.time() - t:.0f} s")
            except Exception as exc:  # noqa: BLE001
                done.append(f"{coll} range of {g['label']}: {type(exc).__name__}: {exc}"[:200])
    return done


def _identifying(var: Var) -> bool:
    """A variable whose values identify people (names, ids, addresses): never written to
    disk and never listed in the summary. Wider than server._identifies_person (which
    decides what a de-identified identity may see as a column): ids and postcodes are
    pseudonymous or coarse enough to show, but their values are still not cached."""
    from chiron_mcp import server as S

    return S._identifies_person(var.concept) or var.short in ("id", "zip", "postcode")


def _value_cache_file(dataset_id: str, cid: str):
    from pathlib import Path

    base = Path(os.environ.get("CHIRON_MCP_CACHE_DIR") or Path.home() / ".cache" / "chiron-mcp")
    return base / "values" / re.sub(r"[^A-Za-z0-9_.-]", "_", dataset_id) / (re.sub(r"[^A-Za-z0-9_.-]", "_", cid) + ".json")


def _etl_stamp(dataset_id: str):
    """The dataset's latest load in Chiron's ETL log: a new load refreshes cached values."""
    try:
        from chiron import models

        last = models.EtlLog.objects.filter(dataset=dataset_id).order_by("-id").first()
        return last.id if last else 0
    except Exception:  # noqa: BLE001
        return None


def last_load(dataset_id: str) -> dict | None:
    """When the dataset's data was last loaded into Chiron: the date Chiron's dataset home
    shows as "Date of last import" (the start of its latest finished load) or, when no load
    was ever marked finished, the latest load that loaded data all the same. None when
    Chiron has no record of a load."""
    try:
        from chiron import models

        done = (models.EtlLog.objects.filter(dataset=dataset_id, status=models.EtlLog.Status.ETL_COMPLETED)
                .order_by("-start_date").first())
        if done:
            return {"date": done.start_date.date().isoformat(), "finished": True}
        for log in models.EtlLog.objects.filter(dataset=dataset_id).order_by("-start_date")[:5]:
            loaded = [d for pair in log.sourceetllog_set.values_list("load_end_date", "load_start_date")
                      for d in pair if d]
            if loaded:
                return {"date": max(loaded).date().isoformat(), "finished": False}
    except Exception:  # noqa: BLE001
        return None
    return None


def last_load_words(dataset_id: str) -> str:
    """The dataset's last load, for the model: what it says when asked how recent the data is."""
    load = last_load(dataset_id)
    if not load:
        return ("Chiron has no record of when this dataset was loaded; if asked how recent the data is, say so "
                "(the newest date in the data itself comes from a range of a date, such as visit start).")
    return (f"Data last loaded into Chiron: {load['date']}"
            + ("" if load["finished"] else " (Chiron's log shows that load as started but never marked finished)")
            + ". This is the answer to when the data was last updated or loaded; it is the load date, not the "
            "date of the newest record in the data (that comes from a range of a date, such as visit start).")


def _contains(label: str, cand: str) -> bool:
    lw, cw = label.split(), cand.split()
    return bool(cw) and all(any(x == w or (len(w) >= 4 and x.startswith(w)) for x in lw) for w in cw)


def resolve_values(ident, var: Var, phrases) -> tuple[list[str], list[dict]]:
    """Every recorded spelling of each phrase's value, and what each matched."""
    if isinstance(phrases, str):
        phrases = [phrases]
    groups, counts = _groups(ident, var)
    values, matched = [], []
    for phrase in phrases:
        g = _match_group(var, groups, counts, str(phrase))
        values += [v for v in g["values"] if v not in values]
        matched.append({"you asked": str(phrase), "variable": var.label(), "matched": g["label"],
                        "spellings": g["values"]})
    return values, matched


def _match_group(var: Var, groups: list[dict], counts: dict, phrase: str) -> dict:
    codes = D.CODES.get(var.short)
    if codes:
        n = D.norm(phrase)
        for code, words in codes.items():
            if n in {D.norm(w) for w in words}:
                vals = [v for v in counts if D.norm(v) == code]
                if vals:
                    return {"label": max(vals, key=lambda v: counts[v]), "values": vals}
    for cand in D.value_words(phrase):
        exact = [g for g in groups if cand == D.norm(g["label"]) or any(cand == D.norm(v) for v in g["values"])]
        if len(exact) == 1:
            return exact[0]
        within = [g for g in groups if _contains(D.norm(g["label"]), cand)]
        if len(within) == 1:
            return within[0]
        if len(within) > 1:
            opts = "; ".join(f"{g['label']!r}" for g in sorted(within, key=lambda g: -g["approx"])[:12])
            raise AccessError(f"{phrase!r} matches several {var.label()} values: {opts}. "
                              "Say which one (or pass several in a list).")
    labels = [D.norm(g["label"]) for g in groups]
    close = difflib.get_close_matches(D.norm(phrase), labels, n=1, cutoff=0.86)
    if close:
        return groups[labels.index(close[0])]
    top = "; ".join(f"{g['label']!r}" for g in sorted(groups, key=lambda g: -g["approx"])[:25])
    raise AccessError(f"No {var.label()} value matches {phrase!r}. Its values include: {top}.")


# --- numbers and dates -----------------------------------------------------------------------
def _num(x) -> float:
    try:
        return float(str(x).replace(",", "").replace("$", "").replace("%", "").strip())
    except ValueError:
        raise AccessError(f"{x!r} is not a number.") from None


def _eps(v: float) -> float:
    # Chiron's limits are inclusive; strict ones move by far less than any recorded step
    return 1e-9 * max(1.0, abs(v))


def number_fields(op: str, value=None, between=None) -> tuple[dict, str]:
    if between is not None:
        a, b = (_num(x) for x in between)
        return {"cd_numeric_min": min(a, b), "cd_numeric_max": max(a, b)}, f"between {min(a, b):g} and {max(a, b):g} (inclusive)"
    v = _num(value)
    op = _OPS.get(str(op).strip().lower(), str(op).strip())
    table = {">=": ({"cd_numeric_min": v}, f">= {v:g}"), ">": ({"cd_numeric_min": v + _eps(v)}, f"> {v:g}"),
             "<=": ({"cd_numeric_max": v}, f"<= {v:g}"), "<": ({"cd_numeric_max": v - _eps(v)}, f"< {v:g}"),
             "=": ({"cd_numeric_min": v, "cd_numeric_max": v}, f"= {v:g}")}
    if op not in table:
        raise AccessError(f"Unknown comparison {op!r}: use >, >=, <, <=, = or between.")
    return table[op]


def _day(x, end: bool = False) -> date:
    """A date from '2015-03-01', '03/01/2015', 2015 or '2015' (a bare year is its first
    day, or its last with end=True)."""
    s = str(x).strip()
    if re.fullmatch(r"\d{4}", s):
        return date(int(s), 12, 31) if end else date(int(s), 1, 1)
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y/%m/%d", "%Y-%m", "%B %d, %Y", "%b %d, %Y"):
        try:
            d = datetime.strptime(s, fmt).date()
            if fmt == "%Y-%m" and end:
                nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
                return nxt - timedelta(days=1)
            return d
        except ValueError:
            pass
    raise AccessError(f"{x!r} is not a date (use YYYY-MM-DD or a year).")


def date_fields(var: Var, cond: dict) -> tuple[dict, str]:
    """Chiron date-range fields for has_value / year / before / after / between / op."""
    lo = hi = None
    what = ""
    if cond.get("has_value"):
        lo, what = date(1800, 1, 1), "has a value"
    elif cond.get("is") is not None or cond.get("is_any") is not None:
        # "born on 1929-12-14", "diagnosed in 2018": one day, or one year, as it is written
        want = cond.get("is") if cond.get("is") is not None else cond.get("is_any")
        if isinstance(want, (list, tuple)):
            if len(want) != 1:
                raise AccessError(f"{var.name} takes one date with 'is' (or a 'between' range), not a list.")
            want = want[0]
        lo, hi, what = _day(want), _day(want, end=True), f"on {want}" if not re.fullmatch(r"\d{4}", str(want).strip()) else f"in {want}"
    elif cond.get("year") is not None:
        lo, hi, what = _day(cond["year"]), _day(cond["year"], end=True), f"in {cond['year']}"
    elif cond.get("year_between") or cond.get("between") or cond.get("date_between"):
        a, b = cond.get("year_between") or cond.get("between") or cond.get("date_between")
        lo, hi, what = _day(a), _day(b, end=True), f"from {a} to {b} (inclusive)"
    else:
        before, after = cond.get("before"), cond.get("after")
        op, value = cond.get("op"), cond.get("value")
        if op is not None:
            op = _OPS.get(str(op).strip().lower(), str(op).strip())
            if op in ("<", "<="):
                before = value if op == "<" else None
                hi = _day(value, end=True) if op == "<=" else hi
            elif op in (">", ">="):
                after = value if op == ">" else None
                lo = _day(value) if op == ">=" else lo
            elif op == "=":
                lo, hi = _day(value), _day(value, end=True)
        if before is not None:
            hi = _day(before) - timedelta(days=1)
        if after is not None:
            lo = _day(after, end=True) + timedelta(days=1)
        what = " and ".join(x for x in (f"from {lo}" if lo else "", f"to {hi}" if hi else "") if x)
    if lo is None and hi is None:
        raise AccessError(f"Say which dates for {var.name}: 'is' (one day or a year), year, before, after, between, or has_value.")
    if var.kind == "year":
        f = {"query_type": "date_range"}
        if lo:
            f["cd_numeric_min"] = str(lo.year)
        if hi:
            f["cd_numeric_max"] = str(hi.year)
        return f, what + " (this date is stored as a year)"
    f = {"query_type": "date_range"}
    if lo:
        f["cd_numeric_min"] = lo.strftime("%m/%d/%Y")
    if hi:
        f["cd_numeric_max"] = hi.strftime("%m/%d/%Y")
    return f, what


# --- one condition -----------------------------------------------------------------------------
def _filter_for(ident, var: Var, cond: dict, matched: list) -> tuple[dict, str]:
    """Chiron filter fields for one variable from a condition's is/op/value/... keys."""
    if var.kind in ("category", "text"):
        want = cond.get("is", cond.get("is_any", cond.get("is_not")))
        if want is None:
            raise AccessError(f"Say which {var.name} with 'is' (one value or a list).")
        values, m = resolve_values(ident, var, want)
        matched += m
        field = "selected_categories" if var.kind == "category" else "chiron_text_field_selection"
        f = {field: values if field == "selected_categories" else "\n".join(values)}
        if var.kind == "text":
            f["ignore_warnings"] = True
        if cond.get("is_not") is not None:
            f["exclude_selected"] = True
        return f, f"{var.name} {'is not' if cond.get('is_not') is not None else 'is'} " + " or ".join(
            x["matched"] for x in m)
    if var.kind == "number":
        if cond.get("has_value"):
            return {"cd_numeric_min": -1e15}, f"{var.name} has a value"
        f, what = number_fields(cond.get("op", "="), cond.get("value"), cond.get("between"))
        return f, f"{var.name} {what}"
    if var.kind in ("date", "year"):
        f, what = date_fields(var, cond)
        return f, f"{var.name} {what}"
    raise AccessError(f"{var.label()} is a {var.kind or 'special'} variable that chiron_query cannot "
                      "filter yet; use chiron_edit_cohort with chiron_describe_concept's filter_input.")


def _record_value_keys(cond: dict) -> bool:
    return any(k in cond for k in ("op", "value", "between", "has_value"))


# Every key a condition may carry. Anything else is refused rather than ignored: a model
# that writes {'lab': 'HbA1c', 'min': 6.5} would otherwise get every HbA1c patient, with
# no sign that its number was dropped.
_VALUE_KEYS = ("op", "value", "between", "has_value", "is", "is_any", "is_not")
_DATE_KEYS = ("year", "year_between", "date_between", "before", "after")
_CLAUSE_KEYS = frozenset(("field", "with", "never", "count", "within", "days", "days_before",
                          "days_after", "of") + _VALUE_KEYS + _DATE_KEYS) | frozenset(_COUNT_KEYS)
_EXTRA_KEYS = frozenset(("field",) + _VALUE_KEYS + _DATE_KEYS)
_KEY_HINTS = {
    **{k: "'op': '>=' with 'value'" for k in ("min", "minimum", "gte", "ge", "at_least_value", "from_value")},
    **{k: "'op': '<=' with 'value'" for k in ("max", "maximum", "lte", "le", "to_value")},
    "gt": "'op': '>' with 'value'", "lt": "'op': '<' with 'value'",
    **{k: "'op': '=' with 'value'" for k in ("eq", "equals", "equal")},
    **{k: "'at_least', 'at_most' or 'exactly' with a number" for k in
       ("times", "occurrences", "n", "number", "min_count", "max_count", "count_min", "count_max")},
    **{k: "'is' with a value or a list" for k in ("values", "in", "any_of", "one_of", "equals_any")},
    **{k: "'never': true for no such record, or 'is_not' for other values" for k in
       ("not", "exclude", "without", "excluding", "none")},
    **{k: "'before', 'after', 'year', 'year_between' or 'date_between'" for k in
       ("date", "on", "since", "until", "from", "to", "start", "end", "during")},
    "unit": "nothing: units are not filtered on", "units": "nothing: units are not filtered on",
    **{k: ("nothing: Chiron counts records, not different values, so {'condition': 'any', 'at_least': 3} is 3 "
           "or more condition records (the same condition recorded twice counts twice); say that is what "
           "was counted") for k in ("distinct", "different", "unique", "distinct_values", "different_values",
                                    "unique_values", "count_distinct", "distinct_count")},
}


# A table key's value that names no value: the kind of record alone ("patients with 3 or
# more diagnoses", "no visits at all"). Models write it many ways; each means the same.
_ANY_NAMES = frozenset(("", "any", "all", "anything", "every", "each", "whatever", "any kind", "any type",
                        "of any kind", "of any type", "any kinds", "all kinds", "all types", "any record",
                        "any records", "all records", "every record", "any of them", "all of them", "any value",
                        "any values", "all values", "true", "yes"))


def _is_any_name(coll: str, name) -> bool:
    """Whether the value given for a kind of record ({"condition": ...}) names no value:
    None, "", "any", "*", "all", "any diagnosis", "conditions", True."""
    if name is None or name is True:
        return True
    if not isinstance(name, str):
        return False
    n = D.norm(name)
    if n in _ANY_NAMES:
        return True
    words = {D.norm(w) for w in D.TABLES.get(coll, ())} | {k for k, c in TABLE_KEYS.items() if c == coll}
    for lead in ("any ", "all ", "every ", "each ", "all the ", "any kind of ", "any type of ", ""):
        rest = n[len(lead):] if n.startswith(lead) else None
        if rest and (rest in words or rest.removesuffix(" record") in words
                     or rest.removesuffix(" records") in words):
            return True
    return False


def _check_keys(cond: dict, allowed: frozenset = _CLAUSE_KEYS, where: str = "a condition") -> None:
    """Refuse keys chiron_query does not read, naming what to write instead."""
    unknown = [k for k in cond if k not in allowed and D.norm(k) not in TABLE_KEYS]
    if not unknown:
        return
    hints = [f"for {k!r} write {_KEY_HINTS[k.lower()]}" for k in unknown if k.lower() in _KEY_HINTS]
    raise AccessError(
        f"chiron_query does not read {', '.join(repr(k) for k in unknown)} in {where} "
        f"({json.dumps(cond)[:160]}), and will not guess: " + ("; ".join(hints) + ". " if hints else "")
        + SPEC_HELP)


def parse_condition(ident, cond: dict) -> Clause:
    if not isinstance(cond, dict) or not cond:
        raise AccessError("Each condition is an object. " + SPEC_HELP)
    _check_keys(cond)
    for extra in cond.get("with") or []:
        if not isinstance(extra, dict):
            raise AccessError("'with' is a list of conditions on the same record, each an object with 'field'. " + SPEC_HELP)
        _check_keys(extra, _EXTRA_KEYS, "a 'with' item")
    if "count" in cond and not isinstance(cond["count"], dict):
        raise AccessError("'count' is an object, {'op': '>=', 'value': 3}; or write 'at_least', "
                          "'at_most' or 'exactly' with the number.")
    table_key = next((k for k in cond if D.norm(k) in TABLE_KEYS), None)
    if table_key is not None:
        coll = TABLE_KEYS[D.norm(table_key)]
        if not _vars(ident, coll):
            raise AccessError(f"This dataset has no {coll} records.")
        clause = Clause(coll, json.dumps(cond))
        name = cond[table_key]
        kind = (D.TABLES.get(coll) or (coll,))[0]
        if name is False:
            raise AccessError(f"For patients with no {kind} records at all write {{{table_key!r}: 'any', "
                              f"'never': true}}; for no {kind} of one kind, name it with 'never': true.")
        if isinstance(name, (int, float)) and not isinstance(name, bool):
            raise AccessError(f"{json.dumps(cond)[:120]}: say how many {kind} records with 'at_least', 'exactly' or "
                              f"'at_most', such as {{{table_key!r}: 'any', 'at_least': {int(name)}}}.")
        if isinstance(name, (dict, list)) and not name:
            name = None
        any_record = _is_any_name(coll, name)
        if not any_record:
            clause.filters.append(_name_filter(ident, coll, name, clause.matched))
        # a lab's number is on the same result as its name
        if _record_value_keys(cond) and "field" not in cond:
            vf = D.VALUE_FIELD.get(coll)
            var = _var(ident, coll, vf) if vf else None
            if not var:
                raise AccessError(f"{coll} records have no value to compare; give a 'field'.")
            clause.filters.append((var, *_filter_for(ident, var, cond, clause.matched)))
        # the record's own date
        if any(k in cond for k in ("year", "year_between", "date_between", "before", "after")):
            df = D.DATE_FIELD.get(coll)
            var = _var(ident, coll, df) if df else None
            if not var:
                raise AccessError(f"{coll} records have no date here.")
            clause.filters.append((var, *_filter_for(ident, var, cond, clause.matched)))
        for extra in cond.get("with") or []:
            var = resolve_field(ident, extra.get("field", ""), coll)
            clause.filters.append((var, *_filter_for(ident, var, extra, clause.matched)))
        if "field" in cond:
            var = resolve_field(ident, cond["field"], coll)
            clause.filters.append((var, *_filter_for(ident, var, cond, clause.matched)))
    elif "field" in cond:
        var = resolve_field(ident, cond["field"])
        clause = Clause(var.collection, json.dumps(cond))
        clause.filters.append((var, *_filter_for(ident, var, cond, clause.matched)))
        for extra in cond.get("with") or []:
            v2 = resolve_field(ident, extra.get("field", ""), var.collection)
            clause.filters.append((v2, *_filter_for(ident, v2, extra, clause.matched)))
    else:
        raise AccessError(f"Not a condition: {json.dumps(cond)[:200]}. " + SPEC_HELP)
    if not clause.filters:
        if table_key is None or not any_record:
            raise AccessError(f"{json.dumps(cond)[:200]} has nothing to filter on. " + SPEC_HELP)
        # any record of this kind: Chiron's group with no filter, which it counts as every
        # record of the kind ("Subject has at least 3 conditions")
        clause.any_record = True

    # how many such records
    rules = [(k, cond[k]) for k in _COUNT_KEYS if k in cond]
    if cond.get("never"):
        rules.append(("exactly", 0))
    if isinstance(cond.get("count"), dict):
        c = cond["count"]
        rules.append((_OPS.get(str(c.get("op", ">=")).lower(), c.get("op")), c.get("value")))
    if len(rules) > 1:
        raise AccessError("Give one count rule per condition.")
    if rules:
        if clause.collection == "subject":
            raise AccessError("A count rule applies to records (visits, labs, prescriptions), not to the patient.")
        k, n = rules[0]
        n = int(_num(n))
        canon = {"at least": ("at least", n), ">=": ("at least", n), "at most": ("at most", n),
                 "<=": ("at most", n), "exactly": ("exactly", n), "=": ("exactly", n),
                 "more than": ("at least", n + 1), ">": ("at least", n + 1),
                 "fewer than": ("at most", n - 1), "<": ("at most", n - 1)}.get(_COUNT_KEYS.get(k, k))
        if canon is None or canon[1] < 0:
            raise AccessError(f"Count rule {k!r} {n} is not one Chiron can run.")
        clause.count_rule = canon
    stray = [k for k in ("days_after", "days_before", "days", "of") if k in cond]
    if stray and "within" not in cond:
        raise AccessError(f"{', '.join(stray)} go inside 'within': " + WITHIN_HELP)
    if "within" in cond:
        clause.within = _parse_within(ident, cond["within"], clause)
        clause.matched.extend(clause.within["target"].matched)
    return clause


WITHIN_HELP = ("{'medication': 'metformin', 'within': {'days_after': 90, 'of': {'condition': 'type 2 "
               "diabetes'}}} is a metformin record dated from the same day to 90 days after a type 2 "
               "diabetes record of the same patient; 'days_before' for the other direction, both for a "
               "window either side, 'days' for the same number both ways, 'any' instead of a number "
               "for any time before or after; 'from': 'end' counts from the other record's end date "
               "(a visit's discharge) instead of its start.")
# "any time before": Chiron's rule takes a number of days, so this many stands for no limit.
ANY_DAYS = 36525


def _parse_within(ident, spec, clause: Clause) -> dict:
    """'within 90 days after a type 2 diabetes diagnosis': this record's date relative to
    another record's. Becomes Chiron's relative-to-other-event rule between the two groups,
    which needs event dates on both tables (checked when the cohort is built)."""
    if not isinstance(spec, dict) or not isinstance(spec.get("of"), dict):
        raise AccessError("'within' is an object with 'of' (the other record) and days: " + WITHIN_HELP)
    unknown = sorted(set(spec) - {"of", "days", "days_before", "days_after", "from"})
    if unknown:
        raise AccessError(f"'within' does not take {', '.join(unknown)}; only of, days_after, days_before, "
                          "days and from. " + WITHIN_HELP)
    if clause.collection == "subject":
        raise AccessError("'within' times one record (a visit, diagnosis, prescription...) against "
                          "another; a patient's own field has no date to time.")
    if clause.count_rule:
        raise AccessError("Chiron cannot put a count rule (at least N, never...) on records timed against "
                          "another record: ask for the timing without the count, or the count without the "
                          "timing, and say which you gave.")
    days: dict[str, int] = {}
    for key in ("days", "days_before", "days_after"):
        if key in spec:
            if isinstance(spec[key], str) and spec[key].strip().lower() in ("any", "any time", "ever"):
                days[key] = ANY_DAYS
                continue
            try:
                n = int(_num(spec[key]))
            except (TypeError, ValueError):
                raise AccessError(f"'{key}' is a whole number of days, or 'any'.") from None
            if n < 0:
                raise AccessError(f"'{key}' cannot be negative: use days_before for earlier, days_after for later.")
            days[key] = n
    if not days:
        raise AccessError("'within' needs days_after, days_before or days. " + WITHIN_HELP)
    ref = str(spec.get("from", "start")).strip().lower()
    if ref not in ("start", "end"):
        raise AccessError("'from' is 'start' (the default) or 'end': which date of the other record to count from.")
    target = parse_condition(ident, spec["of"])
    if target.within:
        raise AccessError("Chiron times two records at a time: 'of' cannot carry a 'within' of its own.")
    if target.collection == "subject":
        raise AccessError("'of' names a record (a diagnosis, visit, prescription...), not a patient field.")
    if target.count_rule:
        raise AccessError("Chiron cannot time records against a group with a count rule (at least N, "
                          "never...): drop that count or the timing, and say which.")
    return {"before": days.get("days_before", days.get("days", 0)),
            "after": days.get("days_after", days.get("days", 0)), "from": ref, "target": target}


def _within_words(w: dict) -> str:
    """The timing in plain words: 'within 90 days after <the other record>'."""
    target = "; ".join(f.split(" (")[0] for _, _, f in w["target"].filters) or w["target"].collection
    if w["from"] == "end":
        target += " (from its end date)"
    before, after = w["before"], w["after"]
    span = {ANY_DAYS: "any time"}
    if before and after:
        return (f"from {span.get(before, f'{before} days')} before to {span.get(after, f'{after} days')} "
                f"after {target}")
    if before:
        return f"{span.get(before, f'within {before} days')} before (or on the day of) {target}"
    if after:
        return f"{span.get(after, f'within {after} days')} after (or on the day of) {target}"
    return f"on the same day as {target}"


def _name_filter(ident, coll: str, name, matched: list) -> tuple[Var, dict, str]:
    """A table's naming value ("asthma", "emergency", "self-pay"): the table's name variable
    first, then its other category variables, the first that has the value."""
    order = [D.NAME_FIELD.get(coll)] + [v.short for v in _vars(ident, coll)
                                        if v.kind in ("category", "text") and v.short != D.NAME_FIELD.get(coll)]
    errors = []
    for short in [s for s in order if s]:
        var = _var(ident, coll, short)
        if not var or var.kind not in ("category", "text"):
            continue
        try:
            f, what = _filter_for(ident, var, {"is": name}, matched)
            return var, f, what
        except AccessError as exc:
            if "matches several" in str(exc):
                raise
            errors.append(str(exc))
    raise AccessError(errors[0] if errors else f"No {coll} value matches {name!r}.")


# --- building the cohort with Chiron's own transformations -------------------------------------
def _apply(cu, cd: list, t: dict) -> tuple[list, str | None]:
    from chiron.api.utils import cohort_def as cd_utils

    from chiron_mcp import server as S

    t, _ = S.check_transformation(t)
    r = cd_utils.transformation_function_lookup[t["type"]](cu, copy.deepcopy(cd), t)
    if not r.get("transformation_successful"):
        raise AccessError(f"Chiron refused {t.get('type')} on {t.get('concept_id', '')}: "
                          f"{r.get('transformation_errors')}")
    return copy.deepcopy(r["cohort_def"]), r.get("entry_id")


def _sets(cd: list, coll: str) -> list[dict]:
    return [e for e in cd if e.get("entry_type") == "criteria_set" and e.get("collection_id") == coll]


def _ids(cd: list) -> set:
    out = set()
    for e in cd:
        out.add(e.get("entry_id"))
        for x in e.get("list") or []:
            out.add(x.get("entry_id"))
            for y in x.get("list") or []:
                out.add(y.get("entry_id"))
    return out


def build(ident, clauses: list[Clause], base: list | None = None) -> list:
    """The cohort_def for all clauses ANDed (on top of `base`), each record clause in a
    group of its own. A timed clause ("within") gets the record it is timed against as a
    group of its own too, and Chiron's relative-to-other-event rule between the two."""
    cu = identity.checked_chironuser(ident)
    cd = copy.deepcopy(base or [])
    for clause in clauses:
        if clause.within:
            cd, target = _add_clause(cu, cd, clause.within["target"])
            cd, source = _add_clause(cu, cd, clause)
            cd = _relate(cu, cd, source, target, clause)
        else:
            cd, _ = _add_clause(cu, cd, clause)
    return _groups_with_filters_first(cd)


def _groups_with_filters_first(cd: list) -> list:
    """The cohort with every group that has no filter (any record of a kind) after the
    others. Groups are all ANDed, so the order changes no patient; but Chiron adds a new
    filter to the FIRST group of its table, and a breakdown's value filter put into a group
    with no filter would turn "at least 3 conditions" into "at least 3 hypertension records"."""
    def empty(e):
        return e.get("entry_type") == "criteria_set" and not e.get("list") and "event_rule" not in e
    return [e for e in cd if not empty(e)] + [e for e in cd if empty(e)]


def _add_clause(cu, cd: list, clause: Clause) -> tuple[list, str | None]:
    """The cohort_def with this clause added as a group of its own, and that group's
    entry_id (None for the patient's own fields, which have no group)."""
    if True:
        coll = clause.collection
        # A kind of record with no filter has no entry to make Chiron start its group, so
        # the group is made here, always one of its own.
        own_group = coll != "subject" and (bool(_sets(cd, coll)) or not clause.filters)
        target = None
        if own_group:
            before = _ids(cd)
            cd, _ = _apply(cu, cd, {"type": "add_criteria_set", "collection_id": coll})
            target = next(s["entry_id"] for s in _sets(cd, coll) if s["entry_id"] not in before)
        for var, fields, _ in clause.filters:
            before = _ids(cd)
            cd, new_id = _apply(cu, cd, {"type": "add_entry", "concept_id": var.cid, **fields})
            new_id = new_id or next(iter(_ids(cd) - before), None)
            if target is None and coll != "subject":
                target = next((s["entry_id"] for s in _sets(cd, coll)
                               if any(x.get("entry_id") == new_id for x in s.get("list") or [])), None)
            elif own_group:
                group = next(s for s in _sets(cd, coll) if s["entry_id"] == target)
                if not any(x.get("entry_id") == new_id for x in group.get("list") or []):
                    cd, _ = _apply(cu, cd, {"type": "sort_cd_entries", "entry_id": target,
                                            "child_ids": [x["entry_id"] for x in group.get("list") or []] + [new_id]})
                    group = next(s for s in _sets(cd, coll) if s["entry_id"] == target)
                    if not any(x.get("entry_id") == new_id for x in group.get("list") or []):
                        raise AccessError("Could not put a filter in its own group; use chiron_edit_cohort.")
        if clause.count_rule:
            op, n = clause.count_rule
            cd, _ = _apply(cu, cd, {"type": "add_criteria_set_count_rule", "entry_id": target,
                                    "rule_operator": op, "rule_count": n})
    return cd, target


def _event_type(cu, coll: str) -> str | None:
    """'point', 'interval' or None: whether the data dictionary gives this table an event
    date (and an end date), which is what timing between records needs."""
    from chiron import models

    try:
        return models.Collection.objects.get(dataset=cu.dataset, permanent_id=coll).get_event_type()
    except models.Collection.DoesNotExist:
        return None


def _relate(cu, cd: list, source: str | None, target: str | None, clause: Clause) -> list:
    """Chiron's relative-to-other-event rule: the records of group `source` dated within the
    window around the records of group `target` (the same patient's). Both groups get an
    event rule, as Chiron's own query builder does ("any date" on the target)."""
    w = clause.within
    for group, c in ((source, clause), (target, w["target"])):
        if group is None:
            raise AccessError("Could not find the group of a timed condition; use chiron_edit_cohort.")
        if _event_type(cu, c.collection) is None:
            raise AccessError(
                f"Timing between records needs an event date on {c.collection} records, and this dataset "
                f"gives them none (its data dictionary sets no event date field for {c.collection}), so "
                "'within' cannot be asked here. Chiron can count the patients who have both at any time: "
                "ask without 'within' and say plainly that the timing was not applied.")
    if w["from"] == "end" and _event_type(cu, w["target"].collection) != "interval":
        raise AccessError(f"{w['target'].collection} records have one date here, no end date: "
                          "count from 'start' instead.")
    for group in (target, source):
        entry = next((e for e in cd if e.get("entry_id") == group), None)
        if entry is None:
            raise AccessError("Could not find the group of a timed condition; use chiron_edit_cohort.")
        if "event_rule" not in entry:
            cd, _ = _apply(cu, cd, {"type": "create_event_rule", "entry_id": group})
    cd, _ = _apply(cu, cd, {
        "type": "modify_event_rule", "entry_id": source, "option_type": "relative_to_other_event",
        "target_entry_id": target,
        f"reference_date_{target}": "start",
        f"range_start_days_from_target_{target}": -w["before"],
        f"range_start_target_{target}": w["from"],
        f"range_end_days_from_target_{target}": w["after"],
        f"range_end_target_{target}": w["from"],
    })
    return cd


def describe(ident, cd: list) -> str:
    """Chiron's own plain-words description of a cohort, as its query builder shows it."""
    if not cd:
        return "every patient in the dataset (no filters)"
    from chiron.query_definition import cohort_def_functions as cdfuncs

    cu = identity.checked_chironuser(ident)
    info = cdfuncs.clean_cohort_def(copy.deepcopy(cd), cu, include_metadata=True)
    raw = cdfuncs.describe_cohort_def(info["extended_cohort_def"])
    # a tag ends before the next one starts, so each "<" is read once (tests/slow_patterns.py)
    return html.unescape(re.sub(r"<[^<>]+>", "", str(raw).replace("<br>", "\n"))).strip()


# --- conversation groups (plan P5 builds on these) -----------------------------------------------
def _groups_path() -> str | None:
    return os.environ.get("CHIRON_MCP_GROUPS_FILE") or None


def _load_groups() -> dict:
    path = _groups_path()
    if path and os.path.exists(path):
        try:
            with open(path) as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {}
    # No file (the hosted endpoint, a desktop client): in memory, and one process may serve
    # several people there, so each person has their own g1, g2, ...
    try:
        who = identity.bound_username()
    except Exception:  # noqa: BLE001
        who = ""
    return _CACHE.setdefault(f"groups:{who}", {})


def _save_group(entry: dict) -> str:
    groups = _load_groups()
    name = f"g{len(groups) + 1}"
    groups[name] = entry
    path = _groups_path()
    if path:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(groups, fh)
        os.replace(tmp, path)
        os.chmod(path, 0o600)
    return name


def get_group(name: str) -> dict:
    g = _load_groups().get(str(name).strip())
    if not g:
        known = ", ".join(f"{k} ({v.get('label', '')})" for k, v in _load_groups().items()) or "none yet"
        raise AccessError(f"No group called {name!r}. Groups in this conversation: {known}.")
    return g


# --- the tool ------------------------------------------------------------------------------------
def run(dataset: str, where: list | None = None, match: str = "all", start_from: str | None = None,
        show: dict | None = None, label: str | None = None) -> dict:
    from chiron_mcp import server as S

    dataset_id = resolve_dataset(dataset)
    ident = identity.resolve(dataset_id)
    identity.require_workspace(ident)
    identity.require_subject_level(ident)
    require_variables(ident)
    check_show(show)
    base, base_text = [], None
    report_note = None
    results = None
    if start_from and _is_results_ref(start_from):
        # the person's own open query, as their Results tab shows it
        results = S.results_state(dataset_id)
        base = results["cohort_def"]
        base_text = "the Results tab (the query open in the query builder" + ("" if base else ", which has no filters: every patient") + ")"
    elif start_from and _is_report_ref(start_from):
        rep = find_report(S, dataset_id, start_from)
        base = rep.get("cohort_def") or []
        base_text = f"report {rep['name']!r} (id {rep['report_id']})"
        if rep.get("mine", True):
            report_note = (f"To change report {rep['report_id']} ({rep['name']!r}) itself, its filters, name or "
                           f"public setting, call chiron_query again with start_from='report:{rep['report_id']}', "
                           f"the new conditions in where, and show={{'report': {{'name': {rep['name']!r}, "
                           "'update': true}}} (with 'new_name' or 'public' as needed); a count alone, as "
                           "here, changes nothing. If the person asked for the report to be changed "
                           "(restricted, filtered, renamed or shared), make that call before answering: "
                           "the report they look at stays as it was until you do.")
    elif start_from:
        g = get_group(start_from)
        if g.get("dataset_id") != dataset_id:
            raise AccessError(f"Group {start_from} is on {g.get('dataset_id')}, not {dataset_id}.")
        base, base_text = g["cohort_def"], f"{start_from}: {g.get('label') or g.get('what')}"
    if where is not None and not isinstance(where, list):
        where = [where]
    clauses = [parse_condition(ident, c) for c in (where or [])]
    matched = [m for c in clauses for m in c.matched]
    notes: list[str] = []
    out: dict[str, Any] = {"dataset_id": dataset_id}
    if base_text:
        out["started_from"] = base_text
    if report_note and not (isinstance(show, dict) and show.get("report")):
        notes.append(report_note)

    match = str(match or "all").strip().lower()
    if match not in ("all", "any"):
        raise AccessError("match is 'all' (every condition) or 'any' (at least one).")
    notes.extend(_repeat_notes(clauses))
    if match == "any" and len(clauses) > 1:
        merged = _merge_any(clauses)
        if merged is not None:
            clauses = [merged]
        else:
            res = _either(ident, S, clauses, base, out, matched, show)
            if notes:
                res["notes"] = notes + [n for n in res.get("notes") or [] if n not in notes]
            return res

    cd = build(ident, clauses, base)
    S._validated_cohort(ident, cd)  # refuses anything Chiron reports as an error
    out["what_was_counted"] = describe(ident, cd)
    if any(c.within for c in clauses):
        out["timing"] = [f"{'; '.join(f.split(' (')[0] for _, _, f in c.filters)} {_within_words(c.within)}"
                         for c in clauses if c.within]
    out["count"] = S._count(ident, cd)
    out["matched"] = matched
    out = _show(ident, S, cd, show or {}, out, notes, results)
    out["group"] = _save_group({"dataset_id": dataset_id, "cohort_def": cd, "count": out["count"],
                                "what": out["what_was_counted"], "label": label or _label(clauses, base_text)})
    out["cohort_def"] = cd
    if notes:
        out["notes"] = notes
    out["how_to_answer"] = _how_to_answer(out) + (
        f" For a follow-up about these patients, pass start_from='{out['group']}'.")
    return out


def _how_to_answer(out: dict) -> str:
    """What the model should lead with, by what the call returned."""
    if out.get("per_patient"):
        return ("Answer from `per_patient`: its first row is the patient with the "
                + out["per_patient"].get("order", "highest figure first").split(" first")[0]
                + "; name them by the patient id with the figure, say whether others share it (notes), "
                "and give the spread across patients (across_patients) when it helps. `count` is the "
                "group that was ranked (what_was_counted): say it after the answer, not as the lead.")
    if out.get("time_between"):
        return ("Answer from `time_between`: for one patient, the two dates and the time between them; "
                "for a group, the median and the range (across_patients) and how many patients had both "
                "(patients_with_both of `count`). Say in plain words what was measured, from `from` to "
                "`to`, and the unit.")
    if out.get("over_time"):
        return ("Answer from `over_time`: one row per period with its patients (and records). For a "
                "trend, draw a bar or line chart with one point per period. Say what was counted and "
                "for which group (`count`, what_was_counted).")
    return ("Lead with `count` (distinct patients). Say what was counted from what_was_counted, in plain "
            "words, and which spellings were included (matched).")


def may_repeat(dataset: str, show) -> bool:
    """Whether running a failed query again is harmless. Counting, listing and the writes that
    replace (Results, a report's changes, the query builder) are; a new report only when the
    failed attempt did not save it."""
    rep = show.get("report") if isinstance(show, dict) else None
    if rep is None or (isinstance(rep, dict) and rep.get("update")):
        return True
    name = rep.get("name") if isinstance(rep, dict) else rep
    from chiron_mcp import server as S

    try:
        find_report(S, resolve_dataset(dataset), name, mine=True)
    except AccessError as exc:
        return str(exc).startswith("No report called")
    except Exception:  # noqa: BLE001  the database is still struggling: don't risk a second copy
        return False
    return False


def _clause_words(c: Clause) -> str:
    """A condition in a few words, with how many such records: 'at least 3 condition
    records', 'no visit records', 'description is Asthma', 'never: description is COPD'."""
    kind = _record_kind(c.collection, None).removesuffix(" records")
    what = "; ".join(f.split(" (")[0] for _, _, f in c.filters)
    rule = c.count_rule
    none = rule in (("exactly", 0), ("at most", 0))
    if not c.filters:
        if rule is None or rule == ("at least", 1):
            return f"any {kind} record"
        if none:
            return f"no {kind} records"
        return f"{rule[0]} {rule[1]} {kind} record{'' if rule[1] == 1 else 's'}"
    if rule is None or rule == ("at least", 1):
        return what
    if none:
        return f"never: {what}"
    return f"{what} ({rule[0]} {rule[1]} record{'' if rule[1] == 1 else 's'})"


def _repeat_notes(clauses) -> list[str]:
    """For a count of records of any kind, what the count is: records, so a repeat counts."""
    notes = []
    for c in clauses:
        if c.any_record and c.count_rule and c.count_rule not in (("at least", 1), ("exactly", 0), ("at most", 0)):
            kind = _record_kind(c.collection, None).removesuffix(" records")
            notes.append(f"'{_clause_words(c)}' counts {kind} records of any kind: each record counts, so the same "
                         f"{kind} recorded twice counts twice (Chiron counts records, not different {kind}s). "
                         f"Say '{kind} records' in the answer.")
    return notes


def _label(clauses, base_text) -> str:
    parts = []
    for c in clauses:
        parts.append(_clause_words(c))
        if c.within:
            parts.append(_within_words(c.within))
    return "; ".join(p for p in parts if p)[:160] or (base_text or "everyone")


def _merge_any(clauses: list[Clause]) -> Clause | None:
    """'asthma or COPD': one filter on one variable takes several values at once."""
    first = clauses[0]
    if all(len(c.filters) == 1 and not c.count_rule and not c.within and c.collection == first.collection
           and c.filters[0][0].cid == first.filters[0][0].cid
           and "selected_categories" in c.filters[0][1] and not c.filters[0][1].get("exclude_selected")
           for c in clauses):
        values = list(dict.fromkeys(v for c in clauses for v in c.filters[0][1]["selected_categories"]))
        merged = Clause(first.collection, " or ".join(c.text for c in clauses))
        merged.filters = [(first.filters[0][0], {"selected_categories": values},
                           " or ".join(c.filters[0][2] for c in clauses))]
        merged.matched = [m for c in clauses for m in c.matched]
        return merged
    return None


def _either(ident, S, clauses, base, out, matched, show) -> dict:
    """At least one of conditions on different variables: Chiron has no OR between groups,
    so the count is exact inclusion-exclusion over Chiron's own counts of every overlap."""
    if len(clauses) > 4:
        raise AccessError("'any' across different variables works for up to 4 conditions.")
    shown = set(show or {}) - {"count", "limit", "which_records"}
    if shown - EITHER_SHOWS:
        raise AccessError("For 'either' patients across different variables Ask gives the count, a breakdown "
                          "by one or two variables, their records, a ranking or figure per patient "
                          "(per_patient), the time between two events (time_between) or patients per year "
                          "(over_time); a list or a top-N is not one Chiron cohort, so count each condition "
                          "or ask for one of those instead.")
    total, parts, combos = 0, [], []
    for k in range(1, len(clauses) + 1):
        for combo in itertools.combinations(range(len(clauses)), k):
            cd_k = build(ident, [clauses[i] for i in combo], base)
            n = S._count(ident, cd_k)
            total += n if k % 2 else -n
            parts.append({"conditions": [i + 1 for i in combo], "patients": n})
            combos.append((1 if k % 2 else -1, cd_k))
    out.update(count=total, matched=matched,
               what_was_counted="patients meeting at least one of: " + "; ".join(
                   f"({i + 1}) " + describe(ident, build(ident, [c], [])) for i, c in enumerate(clauses)),
               overlaps=parts,
               notes=["Exact, from Chiron's counts of each condition and every overlap (inclusion-"
                      "exclusion): Chiron cannot hold 'either' across different variables as one "
                      "cohort, so there is no single query to hand over."])
    out["how_to_answer"] = "Lead with `count`; say it combines the conditions with OR."
    if shown and total:
        notes = out["notes"]
        if show.get("breakdown"):
            out["breakdown"] = _either_breakdown(ident, S, combos, show, total, notes)
            notes.append("The breakdown is exact too: Chiron's breakdown of each condition and each overlap, "
                         "combined group by group the same way.")
        else:
            either = _Either([build(ident, [c], base) for c in clauses])
            out = _show(ident, S, either, show, out, notes)
            out["how_to_answer"] = _how_to_answer(out) + " Say that the patients are those meeting at least one of the conditions."
    return out


EITHER_SHOWS = {"breakdown", "records", "per_patient", "time_between", "over_time"}
EITHER_GROUPS = 60   # groups asked of each overlap's breakdown; more is refused rather than cut


class _Either:
    """Patients meeting at least one of several cohorts (match='any' across different
    variables). No single Chiron cohort holds them, so the tools that read patients'
    records take the union of each cohort's patients, every one found with Chiron's own
    builder and the caller's permissions."""

    def __init__(self, cds: list):
        self.cds = cds


def _cohort_ids(cu, cd) -> list:
    """The patients (Chiron's row ids) of a cohort, or of every cohort of an _Either."""
    if isinstance(cd, _Either):
        seen: set = set()
        for one in cd.cds:
            seen.update(_subject_ids(cu, one))
        return list(seen)
    return _subject_ids(cu, cd)


def _either_breakdown(ident, S, combos: list, show: dict, total: int, notes: list | None = None) -> dict:
    """A breakdown of 'either' patients: Chiron's breakdown of every overlap of the
    conditions, combined group by group with inclusion-exclusion, so each figure is exact
    distinct patients, as the count is. A variable with more groups than EITHER_GROUPS is
    refused rather than cut, since a group left out of one overlap would make the sums wrong."""
    ds = ident.dataset_id
    by = show["breakdown"] if isinstance(show["breakdown"], list) else [show["breakdown"]]
    specs = [_band_item(ident, b, show) for b in by]
    ids = None if any(specs) else [_by_var(ident, b).cid for b in by]
    two = len(by) == 2
    parts = []
    said: list[str] = []
    for sign, cd in combos:
        # every record of the patients in each overlap: only then is "has a record with this
        # value" the same fact about a patient in every overlap, which inclusion-exclusion needs
        if ids is None:
            part_notes: list[str] = []
            bd = _banded_breakdown(ident, S, cd, by, specs, EITHER_GROUPS, "all", part_notes)
            said += [n for n in part_notes if not n.startswith("Not in any group") and n not in said]
        else:
            bd = S.chiron_breakdown(ds, cd, ids, EITHER_GROUPS, "all")
        if bd.get("error"):
            raise AccessError(bd["error"])
        if bd.get("omitted_rows") or bd.get("omitted_cols"):
            raise AccessError("This variable has too many values to combine exactly for 'either' patients; break "
                              "down by a variable with fewer values (gender, race, visit type), or count each "
                              "condition.")
        parts.append((sign, bd))

    def keyer(dim: str):
        parent: dict = {}

        def find(x):
            while parent.setdefault(x, x) != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for _, bd in parts:
            for lab in bd.get(dim) or []:
                vals = [D.norm(v) for v in (bd.get("merged_variants") or {}).get(lab, [lab])] + [D.norm(lab)]
                for v in vals[1:]:
                    a, b = find(vals[0]), find(v)
                    if a != b:
                        parent[a] = b
        return find

    rk = keyer("rows")
    ck = keyer("cols") if two else None
    labels: dict = {}
    col_labels: dict = {}
    totals: dict = {}
    col_totals: dict = {}
    cells: dict = {}
    no_value: dict = {}
    for sign, bd in parts:
        for i, lab in enumerate(bd["rows"]):
            k = rk(D.norm(lab))
            labels.setdefault(k, lab)
            totals[k] = totals.get(k, 0) + sign * int(bd["row_totals"][i])
            if two:
                for j, clab in enumerate(bd["cols"]):
                    c = ck(D.norm(clab))
                    col_labels.setdefault(c, clab)
                    cells[(k, c)] = cells.get((k, c), 0) + sign * int(bd["cells"][i][j])
        if two:
            for j, clab in enumerate(bd["cols"]):
                c = ck(D.norm(clab))
                col_totals[c] = col_totals.get(c, 0) + sign * int(bd["col_totals"][j])
        for name, v in (bd.get("no_value") or {}).items():
            if v is not None:
                no_value[name] = no_value.get(name, 0) + sign * int(v)
    def ordered(keys, tot, lab, spec):
        if spec:  # groups of a number keep their own order, empty ones too (unless only added)
            pos = {b["label"]: i for i, b in enumerate(spec["bands"])}
            auto = {b["label"] for b in spec["bands"] if b.get("auto") and b["hi"] <= 0}
            return sorted((k for k in keys if tot[k] > 0 or lab[k] not in auto), key=lambda k: pos.get(lab[k], 10 ** 6))
        return sorted((k for k in keys if tot[k] > 0), key=lambda k: -tot[k])

    rows = ordered(totals, totals, labels, specs[0])
    out = {"dataset_id": ds, "cohort_total": total, "by": parts[0][1].get("by"),
           "rows": [labels[k] for k in rows], "row_totals": [totals[k] for k in rows],
           "no_value": no_value,
           "note": ("Distinct patients meeting at least one of the conditions, exact: Chiron's breakdown of each "
                    "condition and of each overlap, combined group by group (inclusion-exclusion). Every record "
                    "of these patients is counted, not only the ones the conditions pick. With a multi-value "
                    "variable a patient can be in several groups.")}
    if two:
        cols = ordered(col_totals, col_totals, col_labels, specs[1])
        out.update(cols=[col_labels[c] for c in cols], col_totals=[col_totals[c] for c in cols],
                   cells=[[cells.get((k, c), 0) for c in cols] for k in rows])
    if ids is None:
        left: dict = {}
        for sign, bd in parts:
            for why, n in (bd.get("not_in_any_group") or {}).items():
                left[why] = left.get(why, 0) + sign * int(n)
        left = {k: v for k, v in left.items() if v}
        if left:
            out["not_in_any_group"] = left
            said.append("Not in any group: " + "; ".join(f"{n:,} {why}" for why, n in left.items()) + ". Say so.")
        for key in ("ages", "age_groups", "groups"):
            if parts[0][1].get(key) is not None:
                out[key] = parts[0][1][key]
        if notes is not None:
            notes.extend(n for n in said if n not in notes)
    return out


# The kinds of answer `show` asks for, in the order _show tries them, and what each may come
# with. Anything else is refused with the list, never dropped: an unknown key, or a second
# kind beside the first, used to be ignored, so a slip by the model silently answered
# another question (seen with the CCHMC models, q40-q43).
SHOW_KINDS = {
    "breakdown": {"top", "which_records", "age_groups"},
    "top": {"of", "which_records"},
    "list": {"limit"},
    "values": {"limit"},
    "range": {"of", "stats"},
    "stats": {"of", "range"},
    "records": {"limit"},
    "per_patient": set(),
    "time_between": set(),
    "over_time": set(),
    "results": set(),
    "report": set(),
    "query_builder": {"name", "load_query"},
    "load_query": {"name", "query_builder"},
}
SHOW_SPECS = {"results": {"columns", "sort"},
              "report": {"name", "columns", "sort", "public", "description", "update", "new_name"}}


def check_show(show) -> None:
    """Refuse a `show` that names no kind of answer Ask knows, two at once, or a key the
    kind it names does not take."""
    if show in (None, {}):
        return
    if not isinstance(show, dict):
        raise AccessError("show is an object, such as {'breakdown': ['gender']} or {'top': 5, 'of': 'condition'}.")
    asked = [k for k in SHOW_KINDS if k in show and show[k] is not None and show[k] is not False]
    kind = asked[0] if asked else None
    allowed = {"count"} | ({kind} | SHOW_KINDS[kind] if kind else set())
    other = [k for k in asked if k not in allowed]
    if other:
        raise AccessError(f"show asks for one kind of answer at a time; it has {kind!r} and "
                          f"{', '.join(repr(k) for k in other)}. Make one call for each.")
    unknown = sorted(str(k) for k in set(show) - allowed)
    if unknown:
        raise AccessError(f"show does not take {', '.join(repr(k) for k in unknown)}"
                          + (f" with {kind!r} (it takes {', '.join(repr(k) for k in sorted(SHOW_KINDS[kind])) or 'nothing more'})"
                             if kind else "")
                          + ". " + SHOW_HELP)
    spec = show.get(kind) if kind in SHOW_SPECS else None
    if isinstance(spec, dict):
        bad = sorted(str(k) for k in set(spec) - SHOW_SPECS[kind])
        if bad:
            raise AccessError(f"{kind} does not take {', '.join(repr(k) for k in bad)}; it takes "
                              f"{', '.join(repr(k) for k in sorted(SHOW_SPECS[kind]))}.")
    if show.get("which_records") is not None and D.norm(show["which_records"]) not in ("all", "matching", "auto"):
        raise AccessError("which_records is 'all' (every record of these patients of that kind) or 'matching' (only "
                          "the records the conditions in where pick).")


def _show(ident, S, cd, show: dict, out: dict, notes: list, results: dict | None = None) -> dict:
    """`results` is the asker's Results tab when the query started from it (start_from=
    "results"): a report saved without columns of its own then keeps the tab's."""
    ds = ident.dataset_id
    check_show(show)
    if not show or show.get("count") and len(show) == 1:
        return out
    which = D.norm(show.get("which_records") or "auto")
    if show.get("breakdown"):
        by = show["breakdown"] if isinstance(show["breakdown"], list) else [show["breakdown"]]
        specs = [_band_item(ident, b, show) for b in by]
        if any(specs):
            out["breakdown"] = _banded_breakdown(ident, S, cd, by, specs, int(show.get("top") or 0), which, notes)
        else:
            if show.get("age_groups") is not None:
                raise AccessError("'age_groups' goes with an age breakdown: show={'breakdown': ['age'], "
                                  "'age_groups': [18, 65]}. " + AGE_HELP)
            ids = [_by_var(ident, b).cid for b in by]
            out["breakdown"] = S.chiron_breakdown(ds, cd, ids, int(show.get("top") or 0), which)
    elif show.get("top"):
        of = show.get("of") or "condition"
        var = _by_var(ident, of)
        out["top"] = S.chiron_breakdown(ds, cd, [var.cid], int(show["top"]), which)
    elif show.get("list") is not None:
        cols = show["list"] if isinstance(show["list"], list) else [show["list"]]
        columns = []
        pid = _var(ident, "subject", "id")
        if pid:
            columns.append({"concept_id": pid.cid})
        asked = [resolve_field(ident, c) for c in cols]
        S._require_columns_viewable(ident, [v.concept for v in asked])
        for v in asked:
            if v.cid not in [x["concept_id"] for x in columns]:
                columns.append({"concept_id": v.cid})
        out["rows"] = S.chiron_run_table(ds, cd, columns, 1, int(show.get("limit") or 10))
    elif show.get("values") is not None:
        # a variable's recorded values (spellings merged) and roughly how many patients
        # have each, in the whole dataset: "which labs are recorded", "what units"
        var = _column_var(ident, show["values"])
        if var.kind not in ("category", "text"):
            raise AccessError(f"{var.label()} is a {var.kind} variable; ask for its range instead.")
        groups, _ = _groups(ident, var)
        top = sorted(groups, key=lambda g: -g["approx"])[: int(show.get("limit") or 50)]
        units = cached_units(ident, var.collection) if var.short == D.NAME_FIELD.get(var.collection) else None
        out["values"] = {"variable": var.label(), "count_of_values": len(groups),
                         "values": [{"value": g["label"], "patients_about": g["approx"],
                                     "spellings": len(g["values"]),
                                     **({"units": units.get(g["label"], [])} if units else {})} for g in top]}
        notes.append("patients_about adds the spellings' counts, so a patient recorded under two "
                     "spellings counts twice; for an exact count of one value, ask chiron_query.")
    elif show.get("stats") is not None or show.get("range") is not None:
        out["range"] = _stats(ident, S, cd, show)
    elif show.get("records") is not None:
        if isinstance(show["records"], dict) and show.get("limit") is not None and show["records"].get("limit") is None:
            show = dict(show, records=dict(show["records"], limit=show["limit"]))  # written beside records
        out["records"] = _records(ident, S, cd, show, int(out.get("count") or 0), notes)
    elif show.get("per_patient") is not None:
        out["per_patient"] = _per_patient(ident, S, cd, show, int(out.get("count") or 0), notes)
    elif show.get("time_between") is not None:
        out["time_between"] = _time_between(ident, S, cd, show, int(out.get("count") or 0), notes)
    elif show.get("over_time") is not None:
        out["over_time"] = _over_time(ident, S, cd, show, int(out.get("count") or 0), notes)
    elif show.get("results") is not None:
        spec = show["results"] if isinstance(show["results"], dict) else {"columns": show["results"]}
        words: list[str] = []
        cd2, cols, sort = plain_columns(ident, cd, spec.get("columns") or [], spec.get("sort"), words)
        r = S.chiron_update_results(ds, cd2, cols, sort=sort or None)
        if r.get("error"):
            raise AccessError(f"Results not changed: {r['error']} To answer in the chat instead (no change "
                              "to Results): show={'list': [fields], 'limit': N} lists patients, "
                              "show={'range': {'lab': 'HbA1c'}} gives the lowest and highest value.")
        out["results"] = _written(S, ds, r)
        _say_columns(out["results"], words, notes)
        notes.append("The Results tab now holds these patients and columns; check `results` for what "
                     "Chiron shows, and report its row count.")
    elif show.get("report") is not None and isinstance(show["report"], dict) and show["report"].get("update"):
        spec = show["report"]
        rep = find_report(S, ds, spec.get("name") or "latest", mine=True)
        kw: dict = {"cohort_def": cd}
        words = []
        if spec.get("columns"):
            cd2, cols, sort = plain_columns(ident, cd, spec["columns"], spec.get("sort"), words)
            kw.update(cohort_def=cd2, columns=cols, sort=sort or None)
        if spec.get("new_name"):
            kw["name"] = spec["new_name"]
        if spec.get("public") is not None:
            kw["public"] = bool(spec["public"])
        r = S.chiron_update_report(ds, rep["report_id"], **kw)
        if r.get("error"):
            raise AccessError(f"Report not changed: {r['error']}")
        after = find_report(S, ds, str(rep["report_id"]))
        # The link too, so the answer gets its Report button (the page takes it from
        # the result's report.url, as it does for a report just saved).
        out["report"] = {"report_id": rep["report_id"], "name": after.get("name"),
                         "url": r.get("url"), "mode": "report",
                         "public": after.get("public"), "patients_now": out["count"],
                         "filters_now": describe(ident, after.get("cohort_def") or [])}
        _say_columns(out["report"], words, notes)
    elif show.get("report") is not None:
        spec = show["report"] if isinstance(show["report"], dict) else {"name": show["report"]}
        if not spec.get("name"):
            raise AccessError("A report needs a name: {'report': {'name': ..., 'columns': [...]}}.")
        words = []
        if results is not None and not results["cohort_def"] and not (results["table_def"].get("fields") or []):
            raise AccessError("The Results tab is empty: no query is open there, so there is nothing to save from it. "
                              "Say which patients and columns the report should have, or put a query in Results first.")
        as_results = bool(results and (results["table_def"].get("fields") or []) and not spec.get("columns"))
        if as_results:
            # "save my results as a report": the Results tab's own table, as it is. Its
            # columns, how each is shown and its sort are copied, never written out again
            # from memory (a model that does that drops the sort, or a column's setting).
            if spec.get("sort"):
                raise AccessError("A report saved from Results keeps the Results tab's own sort. To sort it another way, "
                                  "sort Results first (chiron_update_results), or name the report's columns and sort.")
            r = S.open_in_ui(ds, cd, None, spec["name"], "report", spec.get("description"), table_def=results["table_def"])
        else:
            cd2, cols, sort = plain_columns(ident, cd, spec.get("columns") or [], spec.get("sort"), words)
            r = S.chiron_open_in_ui(ds, cd2, cols or None, spec["name"], "report",
                                    spec.get("description"), sort or None)
        if r.get("error"):
            raise AccessError(f"Report not saved: {r['error']}")
        if spec.get("public") and r.get("report_id"):
            u = S.chiron_update_report(ds, r["report_id"], public=True)
            if u.get("error"):
                notes.append(f"Saved, but not made public: {u['error']}")
        out["report"] = _written(S, ds, r)
        _say_columns(out["report"], words, notes)
        if as_results:
            columns, order = S._describe_columns(results["table_def"])
            out["report"]["columns"] = [{"name": c["name"], "aggregation": c["aggregation"]} for c in columns]
            out["report"]["sort"] = [{"column": x["column"], "direction": x["direction"]} for x in order]
            notes.append("The report has the Results tab's columns, each shown as it is there, and its sort (see `report`)."
                         + (" Not copied, because this account may not see them: " + ", ".join(results["withheld"]) + "."
                            if results.get("withheld") else ""))
    elif show.get("query_builder") or show.get("load_query"):
        r = S.chiron_open_in_ui(ds, cd, None, show.get("name") or "Query from Ask", "workspace")
        if r.get("error"):
            raise AccessError(f"Query builder not loaded: {r['error']}")
        out["query_builder"] = _written(S, ds, r)
    else:
        raise AccessError(SHOW_HELP)
    return out


SHOW_HELP = ("show is {'count': true}, {'breakdown': [...]} (also ['age'] or ['age', 'gender'] for age "
             "groups), {'top': N, 'of': 'condition'}, "
             "{'list': [fields], 'limit': N}, {'range': {'lab': 'HbA1c'}}, {'values': 'lab'}, "
             "{'records': {'of': {'lab': 'HbA1c'}}} (one row per record, dated), "
             "{'per_patient': {'of': {'lab': 'HbA1c'}, 'stat': 'count', 'n': 5}} (patients ranked "
             "by how many such records, or a sum/average per patient), "
             "{'time_between': {'from': ..., 'to': ...}} (per patient, days or years), "
             "{'over_time': {'of': {'condition': 'asthma'}}} (patients per year), "
             "{'results': {'columns': [...], 'sort': [...]}}, "
             "{'report': {'name': ..., 'columns': [...], 'public': false}} or {'query_builder': true}.")


def _say_columns(written: dict, words: list[str], notes: list) -> None:
    """The asked-for columns in plain words, and that summary columns never drop patients."""
    if not words:
        return
    written["columns_in_words"] = words
    if any("blank for a patient with none" in w for w in words):
        notes.append("Every patient counted is a row. A summary column looks only at its own records "
                     "and is blank for a patient who has none; it never removes patients, so no extra "
                     "filter is needed for it.")


RESULTS_REFS = {"results", "my results", "the results", "results tab", "the results tab", "my results tab", "query", "my query"}


def _is_results_ref(ref) -> bool:
    """start_from="results": the query open in the asker's Results tab."""
    return str(ref).strip().lower() in RESULTS_REFS


def _is_report_ref(ref) -> bool:
    return str(ref).strip().lower().startswith(("report:", "report "))


def find_report(S, ds: str, ref, mine: bool = False) -> dict:
    """A saved report, with its definition, by "report:<name>", "report:<id>", a plain
    name or id, or "latest" (the most recent you created)."""
    text = re.sub(r"^report[: ]\s*", "", str(ref).strip(), flags=re.I).strip()
    listing = S.chiron_saved_reports(ds, scope="mine" if mine else "all")
    if listing.get("error"):
        raise AccessError(listing["error"])
    reports = listing.get("reports") or []
    if text.lower() in ("latest", "most recent", "newest", "last"):
        own = [r for r in reports if r.get("mine")]
        if not own:
            raise AccessError("You have no saved reports.")
        hit = own[0]
    elif text.isdigit():
        hit = {"report_id": int(text)}
    else:
        hits = [r for r in reports if D.norm(r.get("name")) == D.norm(text)]
        own = [r for r in hits if r.get("mine")]
        if len(own) == 1:
            hits = own  # your own report over other users' public reports of the same name
        if len(hits) != 1:
            shown = hits or reports[:20]
            names = ", ".join(f"{r['name']!r} ({r['report_id']}{', yours' if r.get('mine') else ', another user' + chr(39) + 's'})"
                              for r in shown) or "none"
            raise AccessError((f"Several reports are called {text!r}; say which by id, 'report:<id>'"
                               if hits else f"No report called {text!r}") + f". Reports: {names}.")
        hit = hits[0]
    full = S.chiron_saved_reports(ds, report_id=hit["report_id"])
    if full.get("error"):
        raise AccessError(full["error"])
    return full


def _written(S, ds: str, r: dict) -> dict:
    """What Chiron holds after a write, read back from Chiron (plan P4): never what was meant."""
    keep = {k: r[k] for k in ("url", "report_id", "name", "mode", "public", "columns", "sort", "rows",
                              "record_count", "patients", "subject_count") if k in r}
    return keep or r


# --- columns in plain terms (plan P4) --------------------------------------------------------------
_SUMMARIES = {"max": "max", "highest": "max", "min": "min", "lowest": "min", "average": "average",
              "mean": "average", "median": "median", "sum": "sum", "total": "sum", "latest": "latest",
              "earliest": "earliest", "first": "earliest", "last": "latest"}


def plain_columns(ident, cd: list, columns: list, sort=None, words: list | None = None) -> tuple[list, list, list]:
    """Plain columns -> Chiron columns, plus the cohort they need.

      "birthdate", "gender", "city"          one value per patient (rows stay one per patient)
      {"has": {"medication": "metformin"}}   yes/no: has a matching record
      {"max": {"lab": "HbA1c"}}              highest value of that lab (also min, average,
                                             median, sum, latest, earliest)
      {"count_distinct": "medication"}       how many different medications
      {"count": {"visit": "emergency"}}      how many matching records
      {"list": "condition"}                  the different values

    A lab-limited summary needs a group in the cohort that holds that lab's results; it is
    added with the count rule "at least 0", which Chiron reads as no condition on patients,
    so the patients stay exactly the cohort's. The patient id comes first when the dataset
    has one, so every row is one patient. `words`, when given, gets each asked-for column in
    plain words, in order.
    """
    words = [] if words is None else words
    cd2 = copy.deepcopy(cd)
    cols: list[dict] = []
    labels: list[tuple[str, int]] = []
    pid = _var(ident, "subject", "id")
    if pid:
        cols.append({"concept_id": pid.cid})
    cu = identity.checked_chironuser(ident)
    from chiron_mcp import server as S

    S._require_columns_viewable(ident, [_column_var(ident, c).concept for c in columns or [] if isinstance(c, str)])
    for c in columns or []:
        if isinstance(c, str):
            var = _column_var(ident, c)
            if var.cid not in [x["concept_id"] for x in cols]:
                cols.append({"concept_id": var.cid})
            labels.append((D.norm(c), len(cols) - 1))
            words.append(var.label())
            continue
        if not isinstance(c, dict) or len(c) != 1:
            raise AccessError(f"Not a column: {c!r}. " + plain_columns.__doc__.split("\n\n")[0])
        kind, target = next(iter(c.items()))
        k = D.norm(kind).replace(" ", "_")
        if k == "has":
            clause = parse_condition(ident, target)
            var, fields, _ = clause.filters[0]
            values = fields.get("selected_categories") or fields.get("chiron_text_field_selection", "").split("\n")
            cols.append({"concept_id": var.cid, "aggregation": "has_value",
                         "settings": {"values": values, "return_value": "boolean"}})
            words.append(f"yes/no: has a {_records_named(clause)} record")
        elif k in _SUMMARIES or k in ("count", "count_all"):
            clause = parse_condition(ident, target if isinstance(target, dict) else {"lab": target})
            if k in _SUMMARIES:
                vf = D.VALUE_FIELD.get(clause.collection)
                var = _var(ident, clause.collection, vf) if vf else None
                if not var:
                    raise AccessError(f"{clause.collection} records have no value to summarise.")
                agg = _SUMMARIES[k]
            else:
                var, agg = clause.filters[0][0], "count_all"
            cd2, group = _column_group(ident, cu, cd2, clause)
            cols.append({"concept_id": var.cid, "aggregation": agg, "aggregation_criteria_set": group})
            named = _records_named(clause)
            words.append(f"number of each patient's {named} records" if agg == "count_all" else
                         f"{_SUMMARY_WORDS[agg]} {var.label()} among each patient's {named} records only "
                         "(blank for a patient with none)")
        elif k in ("count_distinct", "list", "list_distinct"):
            var = _by_var(ident, target)
            cols.append({"concept_id": var.cid,
                         "aggregation": "count_distinct" if k == "count_distinct" else "list_distinct"})
            words.append(f"number of different {var.label()} per patient" if k == "count_distinct" else
                         f"the different {var.label()} of each patient")
        else:
            raise AccessError(f"Unknown column kind {kind!r}: use has, max, min, average, median, sum, "
                              "latest, earliest, count, count_distinct or list.")
        labels.append((D.norm(json.dumps(c)), len(cols) - 1))
    out_sort = []
    for srt in ([sort] if isinstance(sort, dict) else sort or []):
        col = srt.get("column")
        if isinstance(col, dict):
            want = D.norm(json.dumps(col))
        else:
            want = D.norm(col)
        idx = next((i for lab, i in labels if lab == want), None)
        if idx is None and isinstance(col, str):
            idx = next((i for lab, i in labels if want in lab), None)
        if idx is None:
            raise AccessError(f"Sort column {col!r} is not one of the columns asked for.")
        out_sort.append({"column": cols[idx]["concept_id"], "direction": srt.get("direction", "asc")})
    return cd2, cols, out_sort


_SUMMARY_WORDS = {"max": "highest", "min": "lowest", "average": "average", "median": "median", "sum": "total",
                  "latest": "latest", "earliest": "earliest"}


def _records_named(clause: Clause) -> str:
    """What records a column looks at, by the names Chiron matched ("FEV1/FVC")."""
    names = [m["matched"] for m in clause.matched if m.get("matched")]
    return " or ".join(dict.fromkeys(names)) if names else clause.text


def _column_var(ident, phrase: str) -> Var:
    coll = TABLE_KEYS.get(D.norm(phrase))
    if coll and D.NAME_FIELD.get(coll):
        var = _var(ident, coll, D.NAME_FIELD[coll])
        if var is None:
            # a kind of record this identity's permission groups do not allow, or one the
            # dataset lacks: the same words either way, as for a filter on it
            raise AccessError(f"This dataset has no {coll} records.")
        return var
    return resolve_field(ident, phrase)


def _column_group(ident, cu, cd: list, clause: Clause) -> tuple[list, str]:
    """A group holding one kind of record for a column to summarise, which does not
    change the patients (count rule "at least 0")."""
    before = {s["entry_id"] for s in _sets(cd, clause.collection)}
    cd = build(ident, [clause], cd)
    group = next((s["entry_id"] for s in _sets(cd, clause.collection) if s["entry_id"] not in before), None)
    if group is None:  # the first group of that table: build put the filters there
        group = _sets(cd, clause.collection)[0]["entry_id"]
    cd, _ = _apply(cu, cd, {"type": "add_criteria_set_count_rule", "entry_id": group,
                            "rule_operator": "at least", "rule_count": 0})
    return cd, group


def _by_var(ident, phrase) -> Var:
    """A variable to group by: a table word means its name variable ('condition')."""
    coll = TABLE_KEYS.get(D.norm(phrase))
    if coll and D.NAME_FIELD.get(coll):
        v = _var(ident, coll, D.NAME_FIELD[coll])
        if v:
            return v
    return resolve_field(ident, phrase)


# --- breakdowns by age, or by a patient's own number, in groups ---------------------------------
# Chiron's breakdown groups categories only, so "age distribution" took one count per birth
# decade (10+ calls on a hosted Ask, December 2026). Here a patient's age (or another number of
# theirs, such as income) is worked out once per patient with Chiron's builder (the cohort and
# the permission clause) and the account's own view of the dates, and put in groups.
AGE_ITEM_WORDS = frozenset((
    "age", "ages", "age group", "age groups", "age band", "age bands", "age range", "age ranges", "age bracket",
    "age brackets", "age category", "age categories", "age class", "age classes", "age cohort", "age cohorts",
    "current age", "age today", "age now", "patient age", "patients age", "age in years", "years old",
    "age of patients", "age of the patients", "age distribution", "age at death", "age when they died",
    "age of death", "age at time of death"))
_AGE_AT_DEATH = frozenset(("age at death", "age when they died", "age of death", "age at time of death"))
AGE_DECADES = tuple(range(0, 100, 10))   # 0 to 9 ... 80 to 89, 90 and over
BANDS_MAX = 100
AGE_HELP = ("Age groups: show={'breakdown': ['age']} gives 10-year groups (0 to 9 ... 90 and over), with a second "
            "variable if wanted (['age', 'gender']); 'age_groups' sets others: [18, 40, 65] (the lower bound of each "
            "group: under 18, 18 to 39, 40 to 64, 65 and over), ['0-17', '18-64', '65+'], or 5 for 5-year groups. "
            "Ages are whole years today, or at death for patients who died; {'field': 'age', 'as_of': '2020-12-31'} "
            "gives ages on that date, {'field': 'age', 'as_of': 'death'} the age at death of those who died. A "
            "patient's own number in groups: {'field': 'income', 'groups': [25000, 50000, 100000]}.")
_NUM = r"(-?\d+(?:\.\d+)?)"


def _age_like(var: Var) -> bool:
    """A patient's number that is an age as recorded ('current age', 'subject age')."""
    return bool(re.fullmatch(r"(?:current |subject |patient |patients )?age(?: in years| years| today| now)?",
                             D.norm(var.name)))


def _optional_field(ident, phrase: str, kinds: tuple) -> Var | None:
    try:
        v = resolve_field(ident, phrase, "subject")
    except AccessError:
        return None
    return v if v.collection == "subject" and v.kind in kinds else None


def _band_item(ident, item, show: dict) -> dict | None:
    """A breakdown item that puts patients in groups of a number (their age, or a number of
    their own such as income), or None for a variable Chiron groups itself."""
    spec: dict = {}
    if isinstance(item, dict):
        d = dict(item)
        if "field" in d:
            name = d.pop("field")
        elif len(d) == 1:
            name, v = next(iter(d.items()))
            d = dict(v) if isinstance(v, dict) else ({} if v in (None, True) else {"groups": v})
        else:
            raise AccessError("Each item of breakdown is a variable's name, or an object such as "
                              "{'field': 'age', 'groups': [18, 65]}. " + AGE_HELP)
        unknown = sorted(str(k) for k in set(d) - {"groups", "bands", "age_groups", "as_of", "at"})
        if unknown:
            raise AccessError(f"A breakdown item does not take {', '.join(repr(k) for k in unknown)}; it takes 'field', "
                              "'groups' and, for an age, 'as_of'. " + AGE_HELP)
        spec = {"groups": next((d[k] for k in ("groups", "bands", "age_groups") if d.get(k) is not None), None),
                "as_of": d.get("as_of", d.get("at"))}
    elif isinstance(item, str):
        name = item
    else:
        raise AccessError("Each item of breakdown is a variable's name, such as 'gender' or 'age'. " + AGE_HELP)
    if not isinstance(name, str) or not name.strip():
        raise AccessError("Each item of breakdown names a variable. " + AGE_HELP)
    word = D.norm(name)
    if word in AGE_ITEM_WORDS:
        if spec.get("groups") is None and show.get("age_groups") is not None:
            spec["groups"] = show["age_groups"]
        if word in _AGE_AT_DEATH and spec.get("as_of") is None:
            spec["as_of"] = "death"
        return _age_spec(ident, spec)
    if not spec:
        var = _by_var(ident, name)
        if var.kind == "number" and var.collection == "subject":
            if _age_like(var):
                return _age_spec(ident, {"groups": show.get("age_groups")}, number=var)
            raise AccessError(f"{var.label()} is a number: name its groups, such as {{'field': {name!r}, 'groups': "
                              "[...]}} (the lower bound of each group). " + AGE_HELP)
        if var.kind in ("date", "year") and var.short == "birthdate":
            return _age_spec(ident, {"groups": show.get("age_groups")})
        return None
    var = resolve_field(ident, name)
    if var.collection != "subject" or var.kind != "number":
        if var.kind == "number":
            raise AccessError(f"{var.label()} is a number on each {var.collection} record, so a patient has many: "
                              "groups are for a patient's own number (age, income). For these records' numbers ask "
                              "for their range, or filter on them in where.")
        raise AccessError(f"{var.label()} is a {var.kind or 'special'} variable, not a number to put in groups; "
                          f"break down by it without 'groups'. " + AGE_HELP)
    if _age_like(var):
        return _age_spec(ident, spec, number=var)
    if spec.get("as_of") is not None:
        raise AccessError("'as_of' is for an age, worked out from a birth date.")
    return {"kind": "number", "var": var, "bands": _bands(spec.get("groups"), False, None, var.name),
            "name": var.name}


def _age_spec(ident, spec: dict, number: Var | None = None) -> dict:
    """How to work out each patient's age: from the birth date (and death date) on a day,
    or the age the data records."""
    as_of = spec.get("as_of")
    mode, ref = "today", date.today()
    if as_of not in (None, "", "today", "now"):
        word = D.norm(as_of) if isinstance(as_of, str) else None
        if word in ("death", "at death", "died", "date of death", "death date"):
            mode = "death"
        elif isinstance(as_of, (int, float)) or re.fullmatch(r"\d{4}", str(as_of).strip()):
            raise AccessError(f"'as_of' {as_of!r} is a year: give the day, such as '{str(as_of).strip()}-12-31' (the "
                              f"end of it) or '{str(as_of).strip()}-01-01'.")
        else:
            try:
                ref = _day(as_of)
            except AccessError:
                raise AccessError("'as_of' is 'today' (the default), a date such as '2020-12-31', or 'death' (the age "
                                  "at death of those who died).") from None
            mode = "date"
    birth = death = None
    if number is None:
        birth = _optional_field(ident, "birthdate", ("date", "year"))
        if birth is None:
            number = next((v for v in _vars(ident, "subject") if v.kind == "number" and _age_like(v)), None)
            if number is None:
                raise AccessError("This dataset has no birth date or age this account may use, so ages cannot be "
                                  "put in groups.")
        else:
            death = _optional_field(ident, "deathdate", ("date", "year"))
    if number is not None and mode != "today":
        raise AccessError(f"Ages here are {number.name!r} as the data records them, with no birth date to count from, "
                          "so 'as_of' cannot be applied: break down without it.")
    if mode == "death" and death is None:
        raise AccessError("This dataset has no death date this account may use, so the age at death cannot be given.")
    return {"kind": "age", "birth": birth, "death": death, "var": number, "mode": mode, "ref": ref,
            "bands": _bands(spec.get("groups"), True, AGE_DECADES, "age"),
            "name": "age" if mode != "death" else "age at death"}


def _range_of(text, whole: bool) -> tuple:
    """One group written as words: '18-39', '65+', 'under 18', '80 and over', '>= 65', or a
    plain number (a lower bound). (lo, lo_incl, hi, hi_incl), or ('cut', number)."""
    s = str(text).strip().lower().replace(",", "").replace("–", "-").replace("—", "-").replace("−", "-")
    s = re.sub(r"\b(?:years?|yrs?|y/?o|year olds?|olds?|aged?|ages)\b", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" .")
    m = re.fullmatch(_NUM + r" ?(?:-|to|through|thru|until) ?" + _NUM, s)
    if m:
        return float(m[1]), True, float(m[2]), True
    m = re.fullmatch(_NUM + r" ?(?:\+|plus|and (?:over|above|older|up|more|higher)|or (?:over|above|older|more|higher))", s)
    if m:
        return float(m[1]), True, None, False
    m = re.fullmatch(r"(?:under|below|less than|younger than|lower than|<) ?" + _NUM, s)
    if m:
        return None, False, float(m[1]), False
    m = re.fullmatch(r"(?:<=|up to|at most|no more than|=<) ?" + _NUM, s)
    if m:
        return None, False, float(m[1]), True
    m = re.fullmatch(r"(?:over|above|more than|older than|greater than|>) ?" + _NUM, s)
    if m:
        return float(m[1]), False, None, False
    m = re.fullmatch(r"(?:>=|at least|=>) ?" + _NUM, s)
    if m:
        return float(m[1]), True, None, False
    m = re.fullmatch(_NUM, s)
    if m:
        return ("cut", float(m[1]))
    raise AccessError(f"Cannot read the group {text!r}: write it as '18-39', '65+', 'under 18', or give the lower "
                      "bound of each group as a number. " + AGE_HELP)


def _num_words(x: float) -> str:
    return f"{int(x):,}" if float(x).is_integer() else f"{x:,}"


def _bands(groups, whole: bool, default, what: str) -> list[dict]:
    """The groups to put patients in, in order: {lo, lo_incl, hi, hi_incl, label, auto}.
    whole: the number is whole years (an age), so '18-64' ends just before 65."""
    if isinstance(groups, str) and "," in groups:
        groups = [g for g in groups.split(",") if g.strip()]
    if isinstance(groups, str):
        w = D.norm(groups)
        if w in ("", "default", "decade", "decades", "10 years", "10 year", "ten years", "by decade"):
            groups = None if w in ("", "default") else 10
        else:
            m = re.fullmatch(r"(\d+)(?: ?year)?s?(?: (?:groups?|bands?|ranges?|brackets?|intervals?))?", w)
            if m:
                groups = int(m[1])
            else:
                groups = [groups]
    if groups is None or groups == [] or groups == {}:
        if default is None:
            raise AccessError(f"Say the groups of {what}: their lower bounds, such as [25000, 50000, 100000], or "
                              "ranges such as ['0-24999', '25000-49999', '50000+'].")
        groups = list(default)
    if isinstance(groups, bool):
        raise AccessError(f"The groups of {what} are a list, or a width in years. " + AGE_HELP)
    if isinstance(groups, (int, float)):
        if not whole:
            raise AccessError(f"Give the groups of {what} as their lower bounds, such as [25000, 50000, 100000]; a width "
                              "alone has nowhere to start.")
        width = int(groups)
        if width != groups or width < 1:
            raise AccessError("A width of age groups is a whole number of years, such as 5 or 10.")
        groups = list(range(0, 91, width)) if width <= 90 else [0, width]
    if not isinstance(groups, (list, tuple)):
        raise AccessError(f"The groups of {what} are a list. " + AGE_HELP)
    cuts, ranges = [], []
    for g in groups:
        if isinstance(g, bool):
            raise AccessError(f"{g!r} is not a group of {what}. " + AGE_HELP)
        if isinstance(g, (int, float)):
            cuts.append(float(g))
        elif isinstance(g, (list, tuple)) and len(g) == 2:
            lo, hi = g
            for x in (lo, hi):
                if x is not None and (isinstance(x, bool) or not isinstance(x, (int, float))):
                    raise AccessError(f"A group as a pair is [lowest, highest] numbers (null for no limit): {g!r}.")
            ranges.append((None if lo is None else float(lo), lo is not None,
                           None if hi is None else float(hi), hi is not None))
        elif isinstance(g, dict) and set(g) <= {"from", "to", "min", "max", "label"}:
            lo, hi = g.get("from", g.get("min")), g.get("to", g.get("max"))
            ranges.append((None if lo is None else float(_num(lo)), lo is not None,
                           None if hi is None else float(_num(hi)), hi is not None))
        elif isinstance(g, str):
            r = _range_of(g, whole)
            if r[0] == "cut":
                cuts.append(r[1])
            else:
                ranges.append(r)
        else:
            raise AccessError(f"{g!r} is not a group of {what}. " + AGE_HELP)
    if cuts and ranges:
        raise AccessError(f"Give the groups of {what} either as lower bounds ([18, 40, 65]) or as ranges "
                          "(['0-17', '18-64', '65+']), not both.")
    bands: list[dict] = []
    if cuts:
        cuts = sorted(set(cuts))
        if whole and any(not c.is_integer() for c in cuts):
            raise AccessError("Age groups are in whole years: give whole numbers.")
        if whole and cuts[0] < 0:
            raise AccessError("An age cannot be below 0.")
        if not (whole and cuts[0] == 0):
            bands.append({"lo": None, "lo_incl": False, "hi": cuts[0], "hi_incl": False, "auto": True})
        for a, b in zip(cuts, cuts[1:]):
            bands.append({"lo": a, "lo_incl": True, "hi": b, "hi_incl": False})
        bands.append({"lo": cuts[-1], "lo_incl": True, "hi": None, "hi_incl": False})
    else:
        for lo, li, hi, hi_i in ranges:
            if whole:
                if any(x is not None and not float(x).is_integer() for x in (lo, hi)):
                    raise AccessError("Age groups are in whole years: give whole numbers.")
                # whole years: '18-64' is 18 up to (not including) 65, 'over 65' is 66 and over
                if lo is not None and not li:
                    lo, li = lo + 1, True
                if hi is not None and hi_i:
                    hi, hi_i = hi + 1, False
            if lo is not None and hi is not None and (lo > hi or (lo == hi and not (li and hi_i))):
                raise AccessError(f"A group of {what} is empty: it ends before it starts.")
            bands.append({"lo": lo, "lo_incl": li, "hi": hi, "hi_incl": hi_i})
        bands.sort(key=lambda b: (float("-inf") if b["lo"] is None else b["lo"], not b["lo_incl"]))
        for a, b in zip(bands, bands[1:]):
            if a["hi"] is None or b["lo"] is None or a["hi"] > b["lo"] or (
                    a["hi"] == b["lo"] and a["hi_incl"] and b["lo_incl"]):
                raise AccessError(f"The groups of {what} overlap ({_band_label(a, whole)} and {_band_label(b, whole)}): "
                                  "each patient must fall in one group at most.")
    if len(bands) > BANDS_MAX:
        raise AccessError(f"At most {BANDS_MAX} groups of {what}.")
    for b in bands:
        b["label"] = _band_label(b, whole)
    return bands


def _band_label(b: dict, whole: bool) -> str:
    lo, hi = b["lo"], b["hi"]
    if whole:
        if lo is None:
            return f"under {int(hi)}"
        if hi is None:
            return f"{int(lo)} and over"
        return f"{int(lo)}" if hi - lo == 1 else f"{int(lo)} to {int(hi) - 1}"
    if lo is None:
        return f"{'up to' if b['hi_incl'] else 'under'} {_num_words(hi)}"
    if hi is None:
        return f"{_num_words(lo)} and over" if b["lo_incl"] else f"over {_num_words(lo)}"
    if b["lo_incl"] and not b["hi_incl"]:
        return f"{_num_words(lo)} to under {_num_words(hi)}"
    return f"{_num_words(lo)} to {_num_words(hi)}"


def _band_cond(v, b: dict):
    from sqlalchemy import and_, true

    conds = []
    if b["lo"] is not None:
        conds.append(v >= b["lo"] if b["lo_incl"] else v > b["lo"])
    if b["hi"] is not None:
        conds.append(v <= b["hi"] if b["hi_incl"] else v < b["hi"])
    return and_(*conds) if conds else true()


def _number_expr(cu, var: Var, col) -> tuple[str, Any]:
    """A patient's number as this account may use it: refused when it is shown coarser."""
    dp = var.concept.get_display_processor(cu)
    if dp is None:
        raise AccessError(f"{var.label()} cannot be used by this account.")
    mapped = dp.sql_alchemy_map_in_query(col)
    if mapped is not col:
        raise AccessError(f"{var.label()} is shown to this account only in a coarser form, so it cannot be put in "
                          "groups here.")
    return "number", col


def _band_values(ident, cu, spec: dict, ids, whole: bool):
    """(subquery of _sid, v, st; words): each patient's age (or number) and whether it is
    counted ('ok'), or why not ('born_after', 'died_before', 'alive', 'bad_dates')."""
    from sqlalchemy import Date, and_, case, cast, false, func, literal, select

    words: dict = {}
    if spec["kind"] == "number" or spec.get("var") is not None:
        var = spec["var"]
        sub, _ = _end_query(ident, cu, {"subject": var, "words": var.name}, ids, whole, value_expr=_number_expr)
        vals = select(sub.c._sid, sub.c.d.label("v"), literal("ok").label("st")).subquery("vals")
        words["source"] = f"{var.name!r} as the data records it"
        return vals, words
    try:
        b_sub, kb = _end_query(ident, cu, {"subject": spec["birth"], "words": "birth"}, ids, whole)
    except AccessError as exc:
        raise AccessError(f"Ages cannot be put in groups for this account: {exc}") from None
    d_sub = kd = None
    if spec["death"] is not None:
        try:
            d_sub, kd = _end_query(ident, cu, {"subject": spec["death"], "words": "death"}, ids, whole)
        except AccessError:
            if spec["mode"] == "death":
                raise AccessError("This account cannot use death dates, so the age at death cannot be given.") from None
            d_sub = None
            words["no_death"] = True
    ref = spec["ref"]
    ref_col = cast(literal(ref.isoformat()), Date)
    age_ref = _years_between(kb, b_sub.c.d, "date", ref_col)
    # Born after the day: compared as dates (or years), never by the age, which Postgres
    # gives as 0 for a birth a few months after it ("-3 mons").
    born_after = (cast(b_sub.c.d, Date) > ref_col) if kb == "date" else (b_sub.c.d > ref.year)
    j = b_sub
    dead = false()
    died_before = false()
    bad_death = false()
    age_death = None
    if d_sub is not None:
        j = b_sub.outerjoin(d_sub, d_sub.c._sid == b_sub.c._sid)
        dead = d_sub.c.d.isnot(None)
        age_death = _years_between(kb, b_sub.c.d, kd, d_sub.c.d)
        died_before = (cast(d_sub.c.d, Date) < ref_col) if kd == "date" else (d_sub.c.d < ref.year)
        if kb == "date" and kd == "date":
            bad_death = cast(d_sub.c.d, Date) < cast(b_sub.c.d, Date)
        else:
            by = b_sub.c.d if kb == "year" else func.date_part("year", b_sub.c.d)
            dy = d_sub.c.d if kd == "year" else func.date_part("year", d_sub.c.d)
            bad_death = dy < by
    if spec["mode"] == "today":
        v = case((and_(dead, died_before), age_death), else_=age_ref) if age_death is not None else age_ref
        st = case((born_after, "bad_dates"), (and_(dead, died_before, bad_death), "bad_dates"), else_="ok")
    elif spec["mode"] == "date":
        v = age_ref
        st = case((born_after, "born_after"), (and_(dead, died_before), "died_before"), else_="ok")
    else:
        v = age_death
        st = case((d_sub.c.d.is_(None), "alive"), (bad_death, "bad_dates"), else_="ok")
    vals = select(b_sub.c._sid, v.label("v"), st.label("st")).select_from(j).subquery("vals")
    words["years_only"] = kb != "date" or (kd is not None and kd != "date" and spec["mode"] != "date")
    return vals, words


def _banded_breakdown(ident, S, cd, items: list, specs: list, top: int, which: str, notes: list) -> dict:
    """A breakdown by age in groups (or a patient's number in groups), alone or beside one
    category: distinct patients per group, each patient in one age group. The same shape as
    chiron_breakdown's reply (rows, row_totals, cols, col_totals, cells, no_value)."""
    from sqlalchemy import case, distinct, func, select

    from chiron.query_engine.postgres.database import get_sql_alchemy_db_engine

    if len(items) > 2:
        raise AccessError("Pass one or two variables in breakdown.")
    if len(specs) == 2 and all(specs):
        raise AccessError("Break down by one number in groups at a time (such as age), with a category beside it if "
                          "wanted: ['age', 'gender'].")
    bi = next(i for i, s in enumerate(specs) if s)
    spec = specs[bi]
    if not isinstance(cd, list):
        raise AccessError("A breakdown in groups needs one cohort.")
    cu = identity.checked_chironuser(ident)
    ds = ident.dataset_id
    plain_cd = cd
    total = S._count(ident, cd)
    whole = not cd
    ids = [] if whole or total == 0 else _cohort_ids(cu, cd)
    bands = spec["bands"]
    name = spec["name"]
    band_by = {"name": name, "groups": "in groups"}
    status: dict = {}
    band_n = [0] * len(bands)
    cat = None
    if len(items) == 2:
        cvar = _by_var(ident, items[1 - bi])
        concept = cvar.concept
        S._require_concept_viewable(ident, concept, "broken down by")
        can_use, reason = concept.user_can_use_concept_in_cohort_def(cu)
        if not can_use:
            raise AccessError(f"Not permitted to use {cvar.label()!r}: {reason}")
        proc = concept.get_cohort_def_processor(cu)
        field = S._GROUPABLE.get(type(proc).__name__) if proc else None
        if not field:
            raise AccessError(f"{cvar.label()} is not a category to break down by beside {name}; break down by "
                              f"{name} alone, or beside a category such as gender or race.")
        every = S._every_record(cd, [(concept, field)], which)[0]
        cat = {"var": cvar, "concept": concept, "every": every}
        cat_by = {"concept_id": concept.permanent_id, "name": concept.name}
        by = [band_by, cat_by] if bi == 0 else [cat_by, band_by]
    else:
        by = [band_by]
    words: dict = {}
    cells: dict = {}
    gtot: dict = {}
    groups: list = []
    omitted = 0
    cat_any = 0
    if total:
        vals, words = _band_values(ident, cu, spec, ids, whole)
        band = case(*[(_band_cond(vals.c.v, b), i) for i, b in enumerate(bands)], else_=-1) if bands else None
        engine = get_sql_alchemy_db_engine(cu.dataset)
        with engine.connect() as conn:
            for st, n in conn.execute(select(vals.c.st, func.count()).group_by(vals.c.st)):
                status[st] = int(n)
            for b, n in conn.execute(select(band.label("b"), func.count()).where(vals.c.st == "ok").group_by(band)):
                if b is not None and b >= 0:
                    band_n[int(b)] = int(n)
                else:
                    status["outside"] = status.get("outside", 0) + int(n)
            if cat is not None:
                ccd = cd
                counts = (S._value_counts_all if cat["every"] else S._value_counts)(ident, ccd, cat["concept"])
                groups, omitted = S._groups(counts, top or 6)
                pairs = S._value_pairs(ident, ccd, cat["concept"], cat["every"])
                mapping = {v: i for i, g in enumerate(groups) for v in g["values"]}
                if mapping:
                    gi = case(mapping, value=pairs.c.v, else_=-1)
                    q = (select(band.label("b"), gi.label("g"), func.count(distinct(vals.c._sid)))
                         .select_from(vals.join(pairs, pairs.c.sid == vals.c._sid))
                         .where(vals.c.st == "ok", gi >= 0, band >= 0).group_by(band, gi))
                    for b, g, n in conn.execute(q):
                        cells[(int(b), int(g))] = int(n)
                    for g, n in conn.execute(select(gi.label("g"), func.count(distinct(pairs.c.sid)))
                                             .where(gi >= 0).group_by(gi)):
                        gtot[int(g)] = int(n)
                cat_any = int(conn.execute(select(func.count(distinct(pairs.c.sid)))).scalar() or 0)
    # 'under 18' from [18, 65] is a group the person named a bound of: always shown; only
    # an empty 'under 0' (no negative numbers at all) is left out
    keep = [i for i, b in enumerate(bands) if not (b.get("auto") and band_n[i] == 0 and b["hi"] <= 0)]
    labels = [bands[i]["label"] for i in keep]
    counted = sum(status.values())
    no_value = {name: max(0, total - counted)}
    out: dict[str, Any] = {"dataset_id": ds, "cohort_total": total, "by": by}
    if cat is None:
        out.update(rows=labels, row_totals=[band_n[i] for i in keep])
    else:
        glabels = [g["label"] for g in groups]
        gt = [gtot.get(j, 0) for j in range(len(groups))]
        no_value[cat["concept"].name] = max(0, total - cat_any) if total else 0
        grid = [[cells.get((i, j), 0) for j in range(len(groups))] for i in keep]
        if bi == 0:
            out.update(rows=labels, row_totals=[band_n[i] for i in keep], cols=glabels, col_totals=gt, cells=grid,
                       omitted_cols=omitted)
        else:
            out.update(rows=glabels, row_totals=gt, cols=labels, col_totals=[band_n[i] for i in keep],
                       cells=[list(r) for r in zip(*grid)] if grid else [[] for _ in glabels], omitted_rows=omitted)
        merged = {g["label"]: g["values"] for g in groups if len(g["values"]) > 1}
        if merged:
            out["merged_variants"] = merged
        rc = S._records_counted(cd, cat["concept"], cat["every"])
        if rc:
            out["records_counted"] = {cat["concept"].name: rc}
    out["no_value"] = no_value
    out["note"] = ("Distinct patients; each patient is in one group of " + name + ". no_value counts patients with "
                   "nothing to place them by; they are in no group, so groups need not add up to cohort_total. "
                   "When a no_value count is above zero, say so in one short line."
                   + (" A patient can be in several groups of a multi-value variable." if cat else ""))
    # what the groups mean, in words for the answer
    if spec["kind"] == "age" and spec.get("var") is None:
        ref = spec["ref"]
        day = f"{ref.day} {ref:%B %Y}"
        if spec["mode"] == "today":
            died = (" (or at death, for patients who died)" if spec["death"] is not None and not words.get("no_death")
                    else "")
            out["ages"] = f"whole years today, {day}{died}, from each patient's birth date"
        elif spec["mode"] == "date":
            out["ages"] = f"whole years on {day}, from each patient's birth date"
        else:
            out["ages"] = "whole years at death, from the birth and death dates, for patients who died"
        if words.get("years_only"):
            notes.append("This account sees birth dates as years only, so ages come from the birth year (and death "
                         "year): a patient can be counted one year older than they are. Say so.")
        if words.get("no_death"):
            notes.append("This account cannot use death dates, so patients who died are counted at the age they "
                         "would be today. Say so.")
    elif spec["kind"] == "age":
        out["ages"] = words.get("source", "as recorded")
    out["age_groups" if spec["kind"] == "age" else "groups"] = labels
    reasons = {"born_after": f"born after {spec.get('ref')}", "died_before": f"had died by {spec.get('ref')}",
               "alive": "have no death date (still alive, as far as the data says)",
               "bad_dates": "have a death date before their birth date, or a birth date in the future",
               "outside": f"have {('an ' + name) if spec['kind'] == 'age' else 'a value'} outside the groups asked for"}
    left = {k: status[k] for k in reasons if status.get(k)}
    if left:
        out["not_in_any_group"] = {reasons[k]: n for k, n in left.items()}
        notes.append("Not in any group: " + "; ".join(f"{n:,} {reasons[k]}" for k, n in left.items()) + ". Say so.")
    return out


def _stats(ident, S, cd, show: dict) -> dict:
    """Smallest and largest recorded value: of a lab or vital (only its own results), or of a
    patient-level number, within the cohort."""
    # what the range is of: {'range': 'income'}, {'stats': 'income'} or {'range': true, 'of': 'income'}
    of = next((show[k] for k in ("range", "stats", "of") if isinstance(show.get(k), (str, dict))), None)
    if of is None:
        raise AccessError("Say what the range is of: {'range': 'income'} or {'range': {'lab': 'HbA1c'}}.")
    cu = identity.checked_chironuser(ident)
    prefilter = None
    if isinstance(of, dict):
        clause = parse_condition(ident, of)
        vf = D.VALUE_FIELD.get(clause.collection)
        var = _var(ident, clause.collection, vf) if vf else None
        if not var:
            raise AccessError("A range needs a lab or vital (or a numeric field).")
        prefilter = _lab_prefilter(clause)
        scope = _without_lab_set(cd, *prefilter) if prefilter else build(ident, [clause], cd)
        full = build(ident, [clause], scope) if prefilter else scope  # for the description only
    else:
        var = resolve_field(ident, of)
        full = scope = cd
    proc = var.concept.get_cohort_def_processor(cu)
    raw = _statistics(cu, var.concept, proc, copy.deepcopy(scope), prefilter) or {}
    st = raw.get("stats") or {}
    return {"variable": var.label(), "within": describe(ident, full),
            "min": _plain_value(st.get("min")), "max": _plain_value(st.get("max")),
            "average": _plain_value(st.get("avg")),
            "results": st.get("count_non_null"), "patients": st.get("unique_patients"),
            "results_without_a_value": raw.get("count_missing_values")}


# --- a patient's records, one row each (values over time, timelines) -----------------------------
RECORD_LIMIT, RECORD_MAX = 200, 500            # rows returned by default, and at most
RECORD_PATIENTS, RECORD_PATIENTS_PER = 100, 500  # patients a records call may span (plain; latest/earliest)
STREAM_ROWS = 20_000                           # rows the code tool is handed at a time
RECORDS_HELP = (
    "show={'records': {'of': {'lab': 'Diastolic Blood Pressure'}}} gives that lab's results of the "
    "patients in `where`, one row per result with its date, value and units; 'of' is a kind of record "
    "('visit', 'condition', 'medication', 'procedure', 'lab'), or an object naming one ({'visit': "
    "'emergency'}, {'lab': 'HbA1c', 'op': '>', 'value': 9}, {'condition': 'asthma', 'year': 2019}). "
    "Options: 'latest': N or 'earliest': N (per patient, by date), 'fields': [...] or 'all' (which "
    "columns), 'limit': N (rows, 200 by default, 500 at most), 'order': 'newest'.")


def _records(ident, S, cd, show: dict, count: int, notes: list, caps: tuple | None = None,
             keys: bool = False, sink=None) -> dict:
    """One row per record of one kind, for the cohort's patients, every column paired as
    recorded: a lab's date and value, a visit's start, stop and type, a diagnosis and its
    dates. For values over time, timelines, latest and first results.

    Chiron's own table engine cannot give this in the chat: a record column in a patient
    row is a list of distinct values, so dates and values arrive as two unrelated lists,
    and the rows of a record table are limited by the cohort's own conditions on it (the
    readings above 80 of the patients with a reading above 80). So the cohort's patients
    are taken first, with Chiron's query builder (cohort and permissions), and their
    records are read in a second statement from the same builder with an empty cohort:
    the record table, its lookup tables joined on the record id, the display processor's
    own in-query mapping on every column (a PHI date for a de-identified account comes
    back as a year, as in Chiron), the explicit filters of `of`, and the permission
    clause again. Identifying columns are never in the default set and refused when asked
    for. Records are for one patient or a small group, never a silent sample: more
    patients than the cap is refused with the alternatives.

    The code tool (coderun.py) reads its tables through here too, with its own `caps`
    (patients, patients with latest/earliest, rows) and `keys`: each row then starts with
    the patient's internal row id, which the tool swaps for a number of its own, instead of
    the shown patient column, and the result names the variable behind each column
    ("vars"), which the tool needs to give every name in one spelling.

    With `sink` (the code tool again) the rows are not returned: they are read from the
    database STREAM_ROWS at a time and handed to sink(columns, vars, rows) as they come, so
    a table of a million rows takes the memory of one part. A table with more rows than
    the limit then ends with a whole patient: the patient the limit falls in, and those
    after, are left out ("returned" is the rows handed on, "truncated" says so)."""
    from sqlalchemy import distinct, func, select

    from chiron import models
    from chiron.query_definition import Cohort
    from chiron.query_engine.postgres.database import get_sql_alchemy_db_engine
    from chiron.query_engine.postgres.sql_alchemy_queries.query_builder import SqlAlchemyQueryBuilder

    spec = show["records"]
    if isinstance(spec, str):
        spec = {"of": spec}
    if not isinstance(spec, dict) or spec.get("of") in (None, "", {}):
        raise AccessError("records needs 'of', the kind of record. " + RECORDS_HELP)
    unknown = sorted(set(spec) - {"of", "fields", "limit", "latest", "earliest", "order"})
    if unknown:
        raise AccessError(f"records does not take {', '.join(repr(k) for k in unknown)}. " + RECORDS_HELP)
    coll, clause = _record_target(ident, spec["of"], "records", RECORDS_HELP)
    per = None
    for key in ("latest", "earliest"):
        if spec.get(key) is not None:
            if per:
                raise AccessError("Give latest or earliest, not both.")
            n = int(_num(spec[key]))
            if n < 1:
                raise AccessError(f"'{key}' is a number of records per patient, 1 or more.")
            per = (key, n)
    try:
        limit = int(_num(spec.get("limit", RECORD_LIMIT)))
    except AccessError:
        raise AccessError("'limit' is a number of rows.") from None
    limit = max(1, min(limit, caps[2] if caps else RECORD_MAX))
    order = str(spec.get("order") or "oldest").strip().lower()
    if order not in ("oldest", "newest", "asc", "desc", "date", "date desc"):
        raise AccessError("'order' is 'oldest' (the default) or 'newest'.")
    newest = order in ("newest", "desc", "date desc")
    if caps:
        cap = caps[1] if per else caps[0]
    else:
        cap = RECORD_PATIENTS_PER if per else RECORD_PATIENTS
    kind = _record_kind(coll, clause)
    if count > cap:
        raise AccessError(
            f"Records are for one patient or a small group: this group has {count:,} patients, and "
            f"records are given for up to {cap:,}" + ("" if per else f" ({RECORD_PATIENTS_PER:,} with 'latest' or 'earliest' N per patient)")
            + ". Narrow the group in `where`, ask for latest/earliest N per patient, or ask for the "
            "range ({'range': {'lab': ...}}), a count or a breakdown instead, and say which you gave.")

    cu = identity.checked_chironuser(ident)
    coll_obj = models.Collection.objects.get(dataset=ident.dataset, permanent_id=coll)
    date_var = _var(ident, coll, D.DATE_FIELD.get(coll, "")) if D.DATE_FIELD.get(coll) else None
    if per and (date_var is None or date_var.concept.get_display_processor(cu) is None):
        raise AccessError(f"{coll} records have no date here, so latest/earliest cannot be chosen; "
                          "ask for the records without it.")
    asked, want_age = _without_age(spec.get("fields"))
    fields = _record_fields(ident, S, cu, coll, asked)
    birth = _var(ident, "subject", "birthdate") if want_age else None
    if want_age and (birth is None or date_var is None):
        raise AccessError("The age at each record needs the patient's birthdate and the record's date; "
                          "this dataset has no " + ("birthdate." if birth is None else f"date on {coll} records."))
    available = [_record_label(v) for v in _vars(ident, coll)
                 if v.concept.get_display_processor(cu) is not None and not S._identifies_person(v.concept)] + ["age"]
    labels = [_record_label(v) for v in fields] + (["age"] if want_age else [])
    empty = {"of": kind, "columns": ["patient"] + labels, "rows": [],
             "total": 0, "returned": 0, "truncated": False, "patients": 0, "patients_in_group": count,
             "available_fields": available}
    if count == 0:
        return empty

    ids = _cohort_ids(cu, cd)
    if not ids:
        return empty

    b = SqlAlchemyQueryBuilder(cu, Cohort(cu, []), target_collection=coll_obj)
    info = b.query_info
    subject = info.get_sql_alchemy_table_for_subject()
    rec = info.get_sql_alchemy_table_for_collection(coll_obj)
    core = set(info.get_core_lookup_tables().get(coll, []))
    joins: list = []
    seen: set = set()

    def table_for(var: Var):
        t = info.get_sql_alchemy_table_for_concept(var.concept)
        parent = subject if var.collection == "subject" else rec
        if t is not parent and t not in core and id(t) not in seen:
            joins.append((t, parent.c._id == t.c._collection_id))
            seen.add(id(t))
        return t

    date_col = None
    if date_var is not None and date_var.concept.get_display_processor(cu) is not None:
        date_col = getattr(table_for(date_var).c, date_var.cid)
    # Internal columns first (never shown): the patient's and the record's row ids, and the
    # record's date for ordering; then the shown ones.
    columns = [subject.c._id.label("_patient"), rec.c._id.label("_record"),
               (date_col if date_col is not None else rec.c._id).label("_date")]
    skip = len(columns)
    after = [None] * skip
    pid = _var(ident, "subject", "id")
    if pid is not None and pid.concept.get_display_processor(cu) is not None:
        columns.append(getattr(table_for(pid).c, pid.cid).label("patient"))
    else:
        columns.append(subject.c._subject_id.label("patient"))
    after.append(None)
    for v in fields:
        dp = v.concept.get_display_processor(cu)
        columns.append(dp.sql_alchemy_map_in_query(getattr(table_for(v).c, v.cid)).label(f"f{len(columns)}"))
        after.append(dp.sql_alchemy_map_after_query)
    if want_age:
        bk, bexpr = _date_expr(cu, birth, getattr(table_for(birth).c, birth.cid))
        dk, dexpr = _date_expr(cu, date_var, getattr(table_for(date_var).c, date_var.cid))
        columns.append(_years_between(bk, bexpr, dk, dexpr).label(f"f{len(columns)}"))
        after.append(None)
        if "year" in (bk, dk):
            notes.append("This account sees these dates only as years, so each age is the difference of the years.")
    where = []
    for var, f, _what in (clause.filters if clause else []):
        where.append(_sql_filter(getattr(table_for(var).c, var.cid), var, f))

    stmt = select(*columns)
    stmt = b.from_builder.modify_statement(stmt)
    stmt = b.where_builder.modify_statement(stmt)
    for t, on in joins:
        stmt = stmt.outerjoin(t, on)
    stmt = stmt.where(subject.c._id.in_(list(ids)), rec.c._id.isnot(None), *where)
    if per:
        key, n = per
        rank = func.row_number().over(
            partition_by=subject.c._id,
            order_by=[date_col.desc().nulls_last() if key == "latest" else date_col.asc().nulls_last(), rec.c._id],
        ).label("_rank")
        inner = stmt.add_columns(rank).subquery("ranked")
        stmt = select(*[inner.c[c.name] for c in columns]).where(inner.c._rank <= n)
        sel = inner.c
    else:
        sel = None
    base = stmt.subquery("all_rows")
    count_stmt = select(func.count(), func.count(distinct(base.c._patient)),
                        func.count(distinct(base.c._record))).select_from(base)
    if sel is not None:
        order_by = [sel._patient, sel._date.desc().nulls_last() if newest else sel._date.asc().nulls_last(), sel._record]
    else:
        order_by = [subject.c._id,
                    (date_col.desc().nulls_last() if newest else date_col.asc().nulls_last()) if date_col is not None else rec.c._id,
                    rec.c._id]
    paged = stmt.order_by(*order_by).limit(limit)
    engine = get_sql_alchemy_db_engine(cu.dataset)
    kinds = [None] * (skip + 1) + [v.kind for v in fields] + (["number"] if want_age else [])

    def shown(r) -> list:
        row = [r[0]] if keys else []
        for i, v in enumerate(list(r)):
            if i < skip or (keys and i == skip):
                continue
            fn = after[i]
            val = _plain_value(fn(v) if fn and v is not None else v)
            if isinstance(val, float) and val.is_integer() and kinds[i] in ("date", "year"):
                val = int(val)  # a date shown as its year (a PHI date for a de-identified account)
            row.append(val)
        return row

    returned = 0
    with engine.connect() as conn:
        total, patients, distinct_records = conn.execute(count_stmt).one()
        if sink is None:
            rows = conn.execute(paged).fetchall()
        else:
            # The code tool's tables run to hundreds of thousands of rows, and a row held here
            # takes about a kilobyte. They are read with a cursor on the database's side and
            # handed on a part at a time, so a table's memory does not grow with its length.
            rows = []
            if int(total) > limit:
                # More rows than a table may have. Cut in the middle of a patient it would give
                # wrong figures for that patient without a sign, so it ends with the last
                # patient whose rows all fit: the patient the first row past the limit belongs
                # to, and every patient after, are left out.
                past = conn.execute(stmt.order_by(*order_by).offset(limit).limit(1)).first()
                if past is not None:    # (None: the data changed under us; the plain limit stands)
                    patient = sel._patient if sel is not None else subject.c._id
                    paged = stmt.where(patient < past[0]).order_by(*order_by).limit(limit)
            head, behind = ["patient"] + labels, [None] + list(fields) + ([None] if want_age else [])
            # Every row of the cursor is read, so it is planned like a plain query: left alone,
            # the database plans a cursor for a quick first row (a tenth of the rows), which
            # made a lab's table four times slower.
            conn.exec_driver_sql("set local cursor_tuple_fraction = 1.0")
            stream = conn.execute(paged, execution_options={"stream_results": True, "max_row_buffer": STREAM_ROWS})
            for part in stream.partitions(STREAM_ROWS):
                returned += len(part)
                sink(head, behind, [shown(r) for r in part])
    out_rows = [shown(r) for r in rows]
    if sink is None:
        returned = len(out_rows)
    result = {
        "of": kind, "columns": ["patient"] + labels, "rows": out_rows,
        "total": int(total), "returned": returned, "truncated": int(total) > returned,
        "patients": int(patients), "patients_in_group": count, "available_fields": available,
        "ordered": ("by patient, then " + ("newest" if newest else "oldest") + " first") if date_col is not None else "by patient",
    }
    if keys:
        result["vars"] = [None] + list(fields) + ([None] if want_age else [])
    if per:
        result["per_patient"] = f"{per[0]} {per[1]}"
    if result["truncated"]:
        notes.append(f"Only the first {returned} of {int(total):,} rows ({kind}) are here, ordered {result['ordered']}. "
                     "Say so in the answer's first sentence, with both figures; to see the rest, narrow the "
                     "group or the records (a lab's name, a date range), or ask for latest/earliest N per patient.")
    if int(patients) < count:
        notes.append(f"{count - int(patients):,} of the group's {count:,} patients have no such record; "
                     "they have no rows here.")
    if int(distinct_records) and int(total) > int(distinct_records):
        result["records_distinct"] = int(distinct_records)
        notes.append(f"{int(total):,} rows for {int(distinct_records):,} records: a record with several values "
                     "of one column appears once per value. Count records, not rows.")
    return result


CODE_DERIVED = ("age", "died")  # the patients' own fields the code tool works out (code_patients)


def code_patients(ident, S, ids: list, asked, limit: int) -> dict:
    """The patients' own fields for the code tool (coderun.py): one row per patient (and per
    value, for a field with several), each row starting with the patient's internal row id,
    which the tool swaps for a number of its own. The fields asked for, or every field this
    account may see ("all", or none named). Read as records are: Chiron's query builder with
    an empty cohort and the permission clause, each column through Chiron's display processor.

    A field that identifies a person is never included, whatever the names switch says:
    names, ids, addresses, postcodes, and every field the dictionary marks as PHI (a birth
    date, a city). In their place the tool works out `age` (whole years today, or at death
    for a patient who died) and `died` (1 when a death date is recorded), in the database, at
    the account's own view of the dates: from the birth year alone when it sees years only,
    as the age breakdowns do."""
    from sqlalchemy import case, func, literal, select

    from chiron.query_definition import Cohort
    from chiron.query_engine.postgres.database import get_sql_alchemy_db_engine
    from chiron.query_engine.postgres.sql_alchemy_queries.query_builder import SqlAlchemyQueryBuilder

    cu = identity.checked_chironuser(ident)
    pool = [v for v in _vars(ident, "subject")
            if v.concept.get_display_processor(cu) is not None and not _identifying(v)]
    birth = _var(ident, "subject", "birthdate")
    death = _var(ident, "subject", "deathdate")
    if birth is not None and birth.concept.get_display_processor(cu) is None:
        birth = None
    if death is not None and death.concept.get_display_processor(cu) is None:
        death = None
    derived_ok = [d for d in CODE_DERIVED if (d == "age" and birth is not None) or (d == "died" and death is not None)]
    if asked in (None, "", []) or (isinstance(asked, str) and D.norm(asked) in ("all", "everything", "every field")):
        fields = sorted(pool, key=lambda v: float(v.concept.order or 0))
        derived = list(derived_ok)
    else:
        fields, derived = [], []
        for name in (asked if isinstance(asked, list) else [asked]):
            n = D.norm(str(name))
            if n in AGE_WORDS or n in ("age", "age at death", "current age", "age today"):
                if "age" not in derived_ok:
                    raise AccessError("This dataset has no birth date this account may use, so no age.")
                if "age" not in derived:
                    derived.append("age")
                continue
            if n in ("died", "dead", "deceased", "death", "has died"):
                if "died" not in derived_ok:
                    raise AccessError("This dataset has no death date this account may use.")
                if "died" not in derived:
                    derived.append("died")
                continue
            var = resolve_field(ident, str(name), "subject")
            if _identifying(var):
                instead = (" Ask for 'age' (and 'died') instead: worked out for each patient, never the date itself."
                           if var.short in ("birthdate", "deathdate") else "")
                raise AccessError(f"{var.label()} identifies people, so it is never given to code.{instead}")
            if var.concept.get_display_processor(cu) is None:
                raise AccessError(f"{var.label()} cannot be used by this account.")
            if var.cid not in [f.cid for f in fields]:
                fields.append(var)
    if not fields and not derived:
        raise AccessError("This account may see none of the patients' own fields here.")

    b = SqlAlchemyQueryBuilder(cu, Cohort(cu, []))
    info = b.query_info
    subject = info.get_sql_alchemy_table_for_subject()
    root = getattr(ident.dataset.root_collection, "permanent_id", None)
    core = set(info.get_core_lookup_tables().get(root, []))
    joins: list = []
    seen: set = set()

    def table_for(v: Var):
        t = info.get_sql_alchemy_table_for_concept(v.concept)
        if t is not subject and t not in core and id(t) not in seen:
            joins.append((t, subject.c._id == t.c._collection_id))
            seen.add(id(t))
        return t

    columns = [subject.c._id.label("_patient")]
    after: list = [None]
    for v in fields:
        dp = v.concept.get_display_processor(cu)
        columns.append(dp.sql_alchemy_map_in_query(getattr(table_for(v).c, v.cid)).label(f"f{len(columns)}"))
        after.append(dp.sql_alchemy_map_after_query)
    by_year = False
    for d in derived:
        if d == "age":
            bk, bexpr = _date_expr(cu, birth, getattr(table_for(birth).c, birth.cid))
            by_year = bk == "year"
            age = _years_between(bk, bexpr, "date", func.current_date())
            if death is not None:
                dcol = getattr(table_for(death).c, death.cid)
                dk, dexpr = _date_expr(cu, death, dcol)
                by_year = by_year or dk == "year"
                age = case((dcol.isnot(None), _years_between(bk, bexpr, dk, dexpr)), else_=age)
            columns.append(age.label(f"f{len(columns)}"))
        else:
            dcol = getattr(table_for(death).c, death.cid)
            columns.append(case((dcol.isnot(None), literal(1)), else_=literal(0)).label(f"f{len(columns)}"))
        after.append(None)
    stmt = select(*columns)
    stmt = b.from_builder.modify_statement(stmt)
    stmt = b.where_builder.modify_statement(stmt)
    for t, on in joins:
        stmt = stmt.outerjoin(t, on)
    stmt = stmt.where(subject.c._id.in_(list(ids))).order_by(subject.c._id).limit(limit + 1)
    with get_sql_alchemy_db_engine(cu.dataset).connect() as conn:
        rows = conn.execute(stmt).fetchall()
    truncated = len(rows) > limit
    rows = rows[:limit]
    kinds = [None] + [v.kind for v in fields] + ["number"] * len(derived)
    out_rows = []
    years = set()
    for r in rows:
        row = [r[0]]
        for i, v in enumerate(list(r)[1:], start=1):
            fn = after[i]
            val = _plain_value(fn(v) if fn and v is not None else v)
            if isinstance(val, float) and val.is_integer() and kinds[i] in ("date", "year", "number"):
                val = int(val)
            if kinds[i] == "date" and isinstance(val, int):
                years.add(i)
            row.append(val)
        out_rows.append(row)
    labels = [_record_label(v) for v in fields] + derived
    result = {"of": "patients", "columns": ["patient"] + labels, "rows": out_rows,
              "total": len(out_rows) + (1 if truncated else 0), "truncated": truncated,
              "vars": [None] + list(fields) + [None] * len(derived)}
    notes = []
    if years:
        notes.append("given as years only for this account (as in Chiron): " + ", ".join(labels[i - 1] for i in sorted(years)))
    if "age" in derived:
        notes.append("age is whole years today, or at death for a patient who died"
                     + (", worked out from the birth year (this account sees years only), so it can be a year off"
                        if by_year else ""))
    if len({r[0] for r in out_rows}) < len(out_rows):
        notes.append("a patient with several values of a field has one row per value")
    if notes:
        result["note"] = "; ".join(notes)
    return result


def _record_target(ident, of, word: str, help_text: str) -> tuple[str, "Clause | None"]:
    """The collection (and the parsed condition, if 'of' names one) behind the 'of' of
    records and per_patient: a kind of record, or an object naming one."""
    clause = None
    if isinstance(of, dict):
        # {"medication": "any"} or {"visit": null}: the kind alone, no name
        bare = [k for k in of if D.norm(k) in TABLE_KEYS and _is_any_name(TABLE_KEYS[D.norm(k)], of[k])]
        if len(of) == 1 and bare:
            of = bare[0]
    if isinstance(of, dict):
        clause = parse_condition(ident, of)
        if clause.collection == "subject":
            raise AccessError(f"{word} are about a patient's visits, diagnoses, prescriptions, procedures or lab "
                              "results; a patient's own fields come with show={'list': [...]}. " + help_text)
        if clause.count_rule or clause.within:
            raise AccessError(f"{word} takes the kind of record, its name and a value or date range; a count "
                              "rule or timing between records belongs in `where`, which chooses the patients.")
        coll = clause.collection
    else:
        coll = TABLE_KEYS.get(D.norm(str(of))) or _collection_named(ident, str(of))
        if coll is None or coll == "subject" or coll == getattr(ident.dataset.root_collection, "permanent_id", None):
            raise AccessError(f"{of!r} is not a kind of record. " + help_text)
    if not _vars(ident, coll):
        raise AccessError(f"This dataset has no {coll} records.")
    return coll, clause


PER_PATIENT_N, PER_PATIENT_MAX = 10, 100   # patients ranked by default, and at most
PER_PATIENT_HELP = (
    "show={'per_patient': {'of': {'lab': 'Systolic Blood Pressure'}, 'stat': 'count', 'n': 5}} ranks the "
    "patients in `where` by how many such records each has, one row per patient (patient, count), most "
    "first; 'of' is as in records (a kind of record, or an object naming one). 'stat' is 'count' (the "
    "default) or 'sum', 'average', 'min', 'max' of a number in the record named by 'field' ('total claim "
    "cost', 'value'); 'n' rows (10 by default, 100 at most); 'order': 'desc' (default) or 'asc' (fewest "
    "first); 'by': 'year' gives one row per patient and year, for one patient or a small group.")
_STATS = {"count": "count", "n": "count", "number": "count", "how many": "count",
          "sum": "sum", "total": "sum", "sum of": "sum",
          "average": "avg", "avg": "avg", "mean": "avg",
          "min": "min", "lowest": "min", "minimum": "min", "smallest": "min",
          "max": "max", "highest": "max", "maximum": "max", "largest": "max"}


def _per_patient(ident, S, cd, show: dict, count: int, notes: list) -> dict:
    """One row per patient with one figure over their records of one kind: how many (the
    patient with the most readings), or the sum, average, lowest or highest of a number in
    them (total cost per patient, the highest average pressure), ranked; or one row per
    patient and year. Chiron's count rules choose patients by a count ("at least 3
    visits") and its table engine aggregates inside a patient's row, but neither ranks
    patients by a figure, so the model used to bisect thresholds with one slow cohort
    query per step and ran out of time. Here the cohort's patients are taken with Chiron's
    builder (conditions and permissions), then one grouped statement over the record
    table with the same builder (its permission clause, the display mapping of the
    number, the filters of 'of'). The rows carry the patient id, a year and numbers, so
    they are as viewable as a patient list; an aggregate-only account is refused before
    this by chiron_query's subject-level gate."""
    from sqlalchemy import Integer, Numeric, cast, distinct, func, select

    from chiron import models
    from chiron.query_definition import Cohort
    from chiron.query_engine.postgres.database import get_sql_alchemy_db_engine
    from chiron.query_engine.postgres.sql_alchemy_queries.query_builder import SqlAlchemyQueryBuilder

    spec = show["per_patient"]
    if isinstance(spec, str):
        spec = {"of": spec}
    if not isinstance(spec, dict) or spec.get("of") in (None, "", {}):
        raise AccessError("per_patient needs 'of', the kind of record. " + PER_PATIENT_HELP)
    unknown = sorted(set(spec) - {"of", "stat", "field", "n", "order", "by", "limit"})
    if unknown:
        raise AccessError(f"per_patient does not take {', '.join(repr(k) for k in unknown)}. " + PER_PATIENT_HELP)
    coll, clause = _record_target(ident, spec["of"], "per_patient", PER_PATIENT_HELP)
    stat = _STATS.get(D.norm(str(spec.get("stat") or "count")))
    if stat is None:
        raise AccessError(f"'stat' is count, sum, average, min or max, not {spec.get('stat')!r}. " + PER_PATIENT_HELP)
    try:
        n = int(_num(spec.get("n", spec.get("limit", PER_PATIENT_N))))
    except AccessError:
        raise AccessError("'n' is a number of patients.") from None
    n = max(1, min(n, PER_PATIENT_MAX))
    order = str(spec.get("order") or "desc").strip().lower()
    if order in ("desc", "descending", "highest", "most", "top", "largest"):
        asc = False
    elif order in ("asc", "ascending", "lowest", "fewest", "bottom", "smallest"):
        asc = True
    else:
        raise AccessError("'order' is 'desc' (most first, the default) or 'asc' (fewest first).")
    by = spec.get("by")
    if by not in (None, "", "year"):
        raise AccessError("'by' is 'year' or left out.")
    by_year = by == "year"
    if by_year and count > RECORD_PATIENTS:
        raise AccessError(
            f"Rows per patient and year are for one patient or a small group: this group has {count:,} "
            f"patients, and they are given for up to {RECORD_PATIENTS:,}. Narrow the group in `where`, or "
            "leave out 'by' to rank the patients by their total.")

    cu = identity.checked_chironuser(ident)
    coll_obj = models.Collection.objects.get(dataset=ident.dataset, permanent_id=coll)
    date_var = _var(ident, coll, D.DATE_FIELD.get(coll, "")) if D.DATE_FIELD.get(coll) else None
    if by_year and (date_var is None or date_var.concept.get_display_processor(cu) is None):
        raise AccessError(f"{coll} records have no date here, so they cannot be counted per year.")
    field_var = None
    if stat != "count":
        name = spec.get("field") or D.VALUE_FIELD.get(coll)
        if not name:
            raise AccessError(f"'{stat}' needs 'field', the number in each {coll} record to {stat} "
                              "(for visits 'total claim cost'; for lab results 'value').")
        field_var = resolve_field(ident, str(name), coll)
        if field_var.collection != coll:
            raise AccessError(f"{field_var.label()} is not a field of {coll} records.")
        if field_var.kind != "number":
            raise AccessError(f"{field_var.label()} is not a number, so it cannot be {'summed' if stat == 'sum' else 'averaged'}; "
                              "per_patient with 'count' counts the records instead.")
        if field_var.concept.get_display_processor(cu) is None:
            raise AccessError(f"{field_var.label()} cannot be used here.")
        S._require_columns_viewable(ident, [field_var.concept])
    kind = _record_kind(coll, clause)
    stat_word = {"count": "count", "sum": "total", "avg": "average", "min": "lowest", "max": "highest"}[stat]
    field_words = _record_label(field_var) if field_var else None
    label = stat_word if stat == "count" else f"{stat_word} {field_words}"
    columns = ["patient"] + (["year"] if by_year else []) + [label]
    empty = {"of": kind, "stat": stat_word, "field": field_words,
             "columns": columns, "rows": [], "returned": 0, "patients": 0, "patients_in_group": count}
    if count == 0:
        return empty
    whole = isinstance(cd, list) and not cd
    ids = [] if whole else _cohort_ids(cu, cd)
    if not whole and not ids:
        return empty

    b = SqlAlchemyQueryBuilder(cu, Cohort(cu, []), target_collection=coll_obj)
    info = b.query_info
    subject = info.get_sql_alchemy_table_for_subject()
    rec = info.get_sql_alchemy_table_for_collection(coll_obj)
    core = set(info.get_core_lookup_tables().get(coll, []))
    joins: list = []
    seen: set = set()

    def table_for(var: Var):
        t = info.get_sql_alchemy_table_for_concept(var.concept)
        parent = subject if var.collection == "subject" else rec
        if t is not parent and t not in core and id(t) not in seen:
            joins.append((t, parent.c._id == t.c._collection_id))
            seen.add(id(t))
        return t

    pid = _var(ident, "subject", "id")
    if pid is not None and pid.concept.get_display_processor(cu) is not None:
        patient_col = getattr(table_for(pid).c, pid.cid)
    else:
        patient_col = subject.c._subject_id
    if stat == "count":
        figure = func.count(distinct(rec.c._id))
    else:
        dp = field_var.concept.get_display_processor(cu)
        value_col = dp.sql_alchemy_map_in_query(getattr(table_for(field_var).c, field_var.cid))
        figure = {"sum": func.sum, "avg": func.avg, "min": func.min, "max": func.max}[stat](value_col)
    group = [subject.c._id, patient_col]
    cols = [subject.c._id.label("_sid"), patient_col.label("patient")]
    if by_year:
        year_col = cast(func.date_part("year", getattr(table_for(date_var).c, date_var.cid)), Integer)
        group.append(year_col)
        cols.append(year_col.label("year"))
    cols.append(figure.label("figure"))
    where = []
    for var, f, _what in (clause.filters if clause else []):
        where.append(_sql_filter(getattr(table_for(var).c, var.cid), var, f))

    stmt = select(*cols)
    stmt = b.from_builder.modify_statement(stmt)
    stmt = b.where_builder.modify_statement(stmt)
    for t, on in joins:
        stmt = stmt.outerjoin(t, on)
    stmt = stmt.where(rec.c._id.isnot(None), *where)
    if not whole:
        stmt = stmt.where(subject.c._id.in_(list(ids)))
    grouped = stmt.group_by(*group).subquery("per_patient")
    if by_year:
        paged = select(grouped).order_by(grouped.c._sid, grouped.c.year).limit(RECORD_MAX)
    else:
        paged = select(grouped).order_by(grouped.c.figure.asc().nulls_last() if asc else grouped.c.figure.desc().nulls_last(),
                                         grouped.c._sid).limit(n)
    summary = select(func.count(distinct(grouped.c._sid)), func.count(), func.sum(grouped.c.figure),
                     func.min(grouped.c.figure), func.max(grouped.c.figure), func.avg(grouped.c.figure),
                     func.percentile_cont(0.5).within_group(grouped.c.figure)).select_from(grouped)
    engine = get_sql_alchemy_db_engine(cu.dataset)
    with engine.connect() as conn:
        patients, groups, total, lo, hi, mean, median = conn.execute(summary).one()
        rows = conn.execute(paged).fetchall()
        tied = 0
        if rows and not by_year and rows[-1].figure is not None:
            last = round(float(rows[-1].figure), 6)
            same = func.round(cast(grouped.c.figure, Numeric), 6) == last
            at_cutoff = conn.execute(select(func.count()).select_from(grouped).where(same)).scalar()
            tied = max(0, int(at_cutoff or 0) - sum(1 for r in rows if r.figure is not None and round(float(r.figure), 6) == last))

    num = _figure
    out_rows = []
    for r in rows:
        row = [r.patient]
        if by_year:
            row.append(int(r.year) if r.year is not None else None)
        row.append(num(r.figure))
        out_rows.append(row)
    result = {
        "of": kind, "stat": stat_word, "field": field_words,
        "columns": columns, "rows": out_rows, "returned": len(out_rows),
        "patients": int(patients or 0), "patients_in_group": count,
        "order": "by patient, then year" if by_year else (f"{'lowest' if asc else 'highest'} {label} first"),
    }
    if stat == "count":
        result["records"] = int(total or 0)
    if patients:
        result["across_patients"] = {"lowest": num(lo), "median": num(median), "mean": num(mean), "highest": num(hi)}
    if by_year:
        result["truncated"] = int(groups or 0) > len(out_rows)
        if result["truncated"]:
            notes.append(f"Only the first {len(out_rows)} of {int(groups):,} patient-year rows are here; narrow the group.")
    else:
        result["tied_at_cutoff"] = int(tied)
        if tied:
            notes.append(f"{tied:,} more patient{'s share' if tied != 1 else ' shares'} the last row's {label} "
                         f"({num(rows[-1].figure)}), so the last place is shared; say so.")
    if int(patients or 0) < count:
        notes.append(f"{count - int(patients or 0):,} of the group's {count:,} patients have no such record and no row here"
                     + ("; for 'fewest', they have zero." if asc else "."))
    notes.append("The figures come from every record of these patients in one query; the patient id is the "
                 "dataset's pseudonymous id. Name the patient by it when asked which patient.")
    return result


def _figure(v):
    """A computed figure as JSON: a whole number as an int, others to three places."""
    v = _plain_value(v)
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return round(v, 3) if isinstance(v, float) else v


AGE_WORDS = {"age", "age at the time", "age then", "age at event", "age at the event", "age at record",
             "age at the record", "age at visit", "age at the visit", "age at diagnosis", "age at time",
             "age at that time", "patient age", "age at each record", "age when recorded"}


def _without_age(asked):
    """(the fields asked for without the age, whether the age at each record was asked)."""
    if isinstance(asked, str) and D.norm(asked) in AGE_WORDS:
        return None, True
    if isinstance(asked, list):
        keep = [f for f in asked if D.norm(f) not in AGE_WORDS]
        if len(keep) != len(asked):
            return (keep or None), True
    return asked, False


def _date_expr(cu, var: Var, col) -> tuple[str, Any]:
    """A date column as this account may use it: ('date', col) when its display keeps the
    whole date, ('year', expression) when it shows only the year (a PHI date for a
    de-identified account, or a year variable). Refused when it shows less (a decade)."""
    dp = var.concept.get_display_processor(cu)
    if dp is None:
        raise AccessError(f"{var.label()} cannot be used by this account.")
    mapped = dp.sql_alchemy_map_in_query(col)
    if var.kind == "year":
        return "year", mapped
    if mapped is col:
        return "date", col
    method = ((getattr(dp, "get_map_settings", None) or (lambda: {}))() or {}).get("method")
    if method == "to_year":
        return "year", mapped
    raise AccessError(f"{var.label()} is shown to this account only by decade, so a time between dates cannot be given.")


def _years_between(ka: str, a, kb: str, b):
    """Whole years from a to b: as an age when both are whole dates, else from the years."""
    from sqlalchemy import Date, Integer, cast, func

    if ka == "date" and kb == "date":
        return cast(func.date_part("year", func.age(cast(b, Date), cast(a, Date))), Integer)
    ya = a if ka == "year" else func.date_part("year", a)
    yb = b if kb == "year" else func.date_part("year", b)
    return cast(yb - ya, Integer)


BETWEEN_N, BETWEEN_MAX = 10, 100
BETWEEN_HELP = (
    "show={'time_between': {'from': {'condition': 'asthma'}, 'to': {'medication': 'albuterol'}}} gives, for the "
    "patients in `where`, the time from each one's first 'from' record to their first 'to' record on or after "
    "it: a row per patient (both dates and the time) and the spread across patients. 'from' and 'to' are a "
    "kind of record or an object naming one, as 'of' in records ('which': 'last' takes the latest), or "
    "'birth' or 'death'. 'unit': 'days' (default), 'months' or 'years' (whole years, as an age); 'n' rows "
    "(10 by default, 100 at most); 'order': 'asc' (shortest first, default) or 'desc'. Age at a diagnosis: "
    "{'from': 'birth', 'to': {'condition': 'asthma'}, 'unit': 'years'}; diagnosis to death: {'from': "
    "{'condition': 'lung cancer'}, 'to': 'death'}.")


def _between_end(ident, end) -> dict:
    """One end of time_between: a patient's own date (birth, death) or their first (or
    last) record of a kind."""
    which = "first"
    if isinstance(end, dict) and "which" in end:
        end = dict(end)
        w = D.norm(end.pop("which") or "first")
        if w in ("first", "earliest", "1st"):
            which = "first"
        elif w in ("last", "latest", "most recent", "newest"):
            which = "last"
        else:
            raise AccessError("'which' is 'first' or 'last'. " + BETWEEN_HELP)
    if isinstance(end, dict) and set(end) == {"field"}:
        end = str(end["field"])
    if isinstance(end, str) and D.norm(end) not in TABLE_KEYS and _collection_named(ident, end) is None:
        try:
            var = resolve_field(ident, end, "subject")
        except AccessError:
            raise AccessError(f"{end!r} is neither a kind of record nor one of the patient's dates "
                              "(birth, death). " + BETWEEN_HELP) from None
        if var.collection != "subject" or var.kind not in ("date", "year"):
            raise AccessError(f"{var.label()} is not a date. " + BETWEEN_HELP)
        words = {"birthdate": "birth", "deathdate": "death"}.get(var.short, var.label())
        return {"subject": var, "words": words}
    coll, clause = _record_target(ident, end, "time_between", BETWEEN_HELP)
    short = D.DATE_FIELD.get(coll)
    date_var = _var(ident, coll, short) if short else None
    if date_var is None:
        raise AccessError(f"{coll} records have no date here, so no time can be measured from them.")
    kind = _record_kind(coll, clause)
    return {"coll": coll, "clause": clause, "which": which, "date": date_var,
            "words": f"{which} {kind.replace(' records', '', 1)}"}


def _end_query(ident, cu, end: dict, ids, whole: bool, patient: bool = False, after=None, value_expr=None):
    """(subquery of _sid[, patient], d; 'date' or 'year') for one end of time_between:
    each patient's date for it, with Chiron's builder (permissions) and the display
    mapping of the date. `after` (a subquery and its kind) keeps only records on or after
    that patient's date there."""
    from sqlalchemy import Date, cast, func, select

    from chiron import models
    from chiron.query_definition import Cohort
    from chiron.query_engine.postgres.sql_alchemy_queries.query_builder import SqlAlchemyQueryBuilder

    if "subject" in end:
        b = SqlAlchemyQueryBuilder(cu, Cohort(cu, []))
        rec, coll = None, "subject"
    else:
        coll = end["coll"]
        coll_obj = models.Collection.objects.get(dataset=ident.dataset, permanent_id=coll)
        b = SqlAlchemyQueryBuilder(cu, Cohort(cu, []), target_collection=coll_obj)
        rec = b.query_info.get_sql_alchemy_table_for_collection(coll_obj)
    info = b.query_info
    subject = info.get_sql_alchemy_table_for_subject()
    core = set(info.get_core_lookup_tables().get(coll, []))
    joins: list = []
    seen: set = set()

    def table_for(var: Var):
        t = info.get_sql_alchemy_table_for_concept(var.concept)
        parent = subject if var.collection == "subject" else rec
        if t is not parent and t not in core and id(t) not in seen:
            joins.append((t, parent.c._id == t.c._collection_id))
            seen.add(id(t))
        return t

    var = end.get("subject") or end["date"]
    kind, dexpr = (value_expr or _date_expr)(cu, var, getattr(table_for(var).c, var.cid))
    pick = func.max if end.get("which") == "last" else func.min
    cols, group = [subject.c._id.label("_sid")], [subject.c._id]
    if patient:
        pid = _var(ident, "subject", "id")
        if pid is not None and pid.concept.get_display_processor(cu) is not None:
            pcol = getattr(table_for(pid).c, pid.cid)
        else:
            pcol = subject.c._subject_id
        cols.append(pcol.label("patient"))
        group.append(pcol)
    cols.append(pick(dexpr).label("d"))
    # Every table a column or a filter needs is known before the statement is built, so
    # each is joined on its record (a lookup table left out of the joins would be a cross
    # join, and its filter would then match any record).
    conds = [dexpr.isnot(None)]
    if rec is not None:
        conds.append(rec.c._id.isnot(None))
        for v, f, _w in (end["clause"].filters if end.get("clause") else []):
            conds.append(_sql_filter(getattr(table_for(v).c, v.cid), v, f))
    stmt = select(*cols)
    stmt = b.from_builder.modify_statement(stmt)
    stmt = b.where_builder.modify_statement(stmt)
    for t, on in joins:
        stmt = stmt.outerjoin(t, on)
    if not whole:
        conds.append(subject.c._id.in_(list(ids)))
    if after is not None:
        sub, sub_kind = after
        stmt = stmt.join(sub, sub.c._sid == subject.c._id)
        if kind == "date" and sub_kind == "date":
            conds.append(cast(dexpr, Date) >= cast(sub.c.d, Date))
        else:
            mine = dexpr if kind == "year" else func.date_part("year", dexpr)
            theirs = sub.c.d if sub_kind == "year" else func.date_part("year", sub.c.d)
            conds.append(mine >= theirs)
    return stmt.where(*conds).group_by(*group).subquery(), kind


def _time_between(ident, S, cd, show: dict, count: int, notes: list) -> dict:
    """Per patient, the time from one event to another: a first diagnosis to the first
    prescription on or after it, birth to a diagnosis (the age at it), a diagnosis to
    death, the first visit to the last. One row per patient (both dates and the time) for
    the first `n`, ordered by the time, and the spread across every patient with both.
    Each end is read with Chiron's builder (its permission clause) and the account's own
    display mapping of the date: a date this account sees only as a year gives whole
    years from the years. Agg accounts never get here (chiron_query's subject-level gate)."""
    from sqlalchemy import Date, Integer, case, cast, func, select

    from chiron.query_engine.postgres.database import get_sql_alchemy_db_engine

    spec = show["time_between"]
    if not isinstance(spec, dict) or spec.get("from") in (None, "", {}) or spec.get("to") in (None, "", {}):
        raise AccessError("time_between needs 'from' and 'to'. " + BETWEEN_HELP)
    unknown = sorted(set(spec) - {"from", "to", "unit", "n", "order", "limit"})
    if unknown:
        raise AccessError(f"time_between does not take {', '.join(repr(k) for k in unknown)}. " + BETWEEN_HELP)
    unit = {"day": "days", "days": "days", "d": "days", "month": "months", "months": "months",
            "year": "years", "years": "years", "age": "years", "y": "years"}.get(D.norm(spec.get("unit") or "days"))
    if unit is None:
        raise AccessError("'unit' is 'days', 'months' or 'years'.")
    try:
        n = int(_num(spec.get("n", spec.get("limit", BETWEEN_N))))
    except AccessError:
        raise AccessError("'n' is a number of patients.") from None
    n = max(1, min(n, BETWEEN_MAX))
    order = str(spec.get("order") or "asc").strip().lower()
    if order not in ("asc", "desc", "shortest", "longest", "ascending", "descending"):
        raise AccessError("'order' is 'asc' (shortest first, the default) or 'desc' (longest first).")
    asc = order in ("asc", "shortest", "ascending")
    a = _between_end(ident, spec["from"])
    b = _between_end(ident, spec["to"])
    constrained = "subject" not in b
    words_to = b["words"] + (" on or after it" if constrained and "subject" not in a else "")
    cu = identity.checked_chironuser(ident)
    result = {"from": a["words"], "to": words_to, "unit": unit, "columns": ["patient", "from", "to", unit],
              "rows": [], "returned": 0, "patients_in_group": count, "patients_with_from": 0, "patients_with_both": 0}
    if count == 0:
        return result
    whole = isinstance(cd, list) and not cd
    ids = [] if whole else _cohort_ids(cu, cd)
    if not whole and not ids:
        return result
    fa, ka = _end_query(ident, cu, a, ids, whole, patient=True)
    fb, kb = _end_query(ident, cu, b, ids, whole, after=(fa, ka) if constrained else None)
    exact = ka == "date" and kb == "date"
    if not exact and unit != "years":
        unit = "years"
        result["unit"] = unit
        result["columns"][-1] = unit
        notes.append("This account sees these dates only as years, so the time is in whole years, from the years.")
    if exact and unit == "days":
        diff = cast(fb.c.d, Date) - cast(fa.c.d, Date)
    elif exact and unit == "months":
        span = func.age(cast(fb.c.d, Date), cast(fa.c.d, Date))
        diff = cast(func.date_part("year", span) * 12 + func.date_part("month", span), Integer)
    else:
        diff = _years_between(ka, fa.c.d, kb, fb.c.d)
    pairs = (select(fa.c._sid, fa.c.patient, fa.c.d.label("from_date"), fb.c.d.label("to_date"), diff.label("diff"))
             .select_from(fa.join(fb, fb.c._sid == fa.c._sid)).subquery("pairs"))
    summary = select(func.count(), func.min(pairs.c.diff), func.percentile_cont(0.5).within_group(pairs.c.diff),
                     func.avg(pairs.c.diff), func.max(pairs.c.diff),
                     func.sum(case((pairs.c.diff < 0, 1), else_=0))).select_from(pairs)
    rows_q = select(pairs).order_by(pairs.c.diff.asc() if asc else pairs.c.diff.desc(), pairs.c._sid).limit(n)
    engine = get_sql_alchemy_db_engine(cu.dataset)
    with engine.connect() as conn:
        with_from = conn.execute(select(func.count()).select_from(fa)).scalar()
        both, lo, median, mean, hi, negative = conn.execute(summary).one()
        rows = conn.execute(rows_q).fetchall()
    result["rows"] = [[r.patient, _figure(r.from_date), _figure(r.to_date), _figure(r.diff)] for r in rows]
    result["returned"] = len(result["rows"])
    result["patients_with_from"] = int(with_from or 0)
    result["patients_with_both"] = int(both or 0)
    result["order"] = "shortest first" if asc else "longest first"
    if both:
        result["across_patients"] = {"shortest": _figure(lo), "median": _figure(median),
                                     "mean": _figure(mean), "longest": _figure(hi)}
    if negative:
        result["negative"] = int(negative)
        notes.append(f"{int(negative):,} patient{'s have' if negative != 1 else ' has'} '{b['words']}' before "
                     f"'{a['words']}' (a negative time); say so, it is how the data is recorded.")
    if int(both or 0) < count:
        notes.append(f"{int(both or 0):,} of the group's {count:,} patients have both; the others have no row "
                     f"({count - int(with_from or 0):,} have no '{a['words']}').")
    return result


OVER_TIME_MAX = 600   # periods returned at most (50 years of months)
OVER_TIME_HELP = (
    "show={'over_time': {'of': {'condition': 'asthma'}}} gives, for the patients in `where`, one row per year: "
    "how many of them have such a record in that year, and how many records. 'of' is as in records. "
    "'by': 'year' (default) or 'month'; 'first': true counts each patient once, in the year of their first "
    "such record (new cases per year).")


def _over_time(ident, S, cd, show: dict, count: int, notes: list) -> dict:
    """Patients (and records) of one kind per year or month, for a group: diagnoses per
    year, visits per month, new cases per year. One grouped statement with Chiron's
    builder (permissions) and the date as this account may see it; Chiron's breakdown
    groups only by categories, so this used to take one count per year."""
    from sqlalchemy import Integer, cast, distinct, func, select

    from chiron import models
    from chiron.query_definition import Cohort
    from chiron.query_engine.postgres.database import get_sql_alchemy_db_engine
    from chiron.query_engine.postgres.sql_alchemy_queries.query_builder import SqlAlchemyQueryBuilder

    spec = show["over_time"]
    if isinstance(spec, str):
        spec = {"of": spec}
    if not isinstance(spec, dict) or spec.get("of") in (None, "", {}):
        raise AccessError("over_time needs 'of', the kind of record. " + OVER_TIME_HELP)
    unknown = sorted(set(spec) - {"of", "by", "first"})
    if unknown:
        raise AccessError(f"over_time does not take {', '.join(repr(k) for k in unknown)}. " + OVER_TIME_HELP)
    by = D.norm(spec.get("by") or "year")
    if by not in ("year", "month"):
        raise AccessError("'by' is 'year' or 'month'.")
    first = bool(spec.get("first"))
    coll, clause = _record_target(ident, spec["of"], "over_time", OVER_TIME_HELP)
    short = D.DATE_FIELD.get(coll)
    date_var = _var(ident, coll, short) if short else None
    if date_var is None:
        raise AccessError(f"{coll} records have no date here, so they cannot be counted over time.")
    cu = identity.checked_chironuser(ident)
    kind = _record_kind(coll, clause)
    result = {"of": kind, "by": by, "columns": [by, "new patients" if first else "patients"] + ([] if first else ["records"]),
              "rows": [], "patients_in_group": count}
    if count == 0:
        return result
    whole = isinstance(cd, list) and not cd
    ids = [] if whole else _cohort_ids(cu, cd)
    if not whole and not ids:
        return result
    coll_obj = models.Collection.objects.get(dataset=ident.dataset, permanent_id=coll)
    b = SqlAlchemyQueryBuilder(cu, Cohort(cu, []), target_collection=coll_obj)
    info = b.query_info
    subject = info.get_sql_alchemy_table_for_subject()
    rec = info.get_sql_alchemy_table_for_collection(coll_obj)
    core = set(info.get_core_lookup_tables().get(coll, []))
    joins: list = []
    seen: set = set()

    def table_for(var: Var):
        t = info.get_sql_alchemy_table_for_concept(var.concept)
        parent = subject if var.collection == "subject" else rec
        if t is not parent and t not in core and id(t) not in seen:
            joins.append((t, parent.c._id == t.c._collection_id))
            seen.add(id(t))
        return t

    dkind, dexpr = _date_expr(cu, date_var, getattr(table_for(date_var).c, date_var.cid))
    if dkind == "year" and by == "month":
        raise AccessError("This account sees these dates only as years, so they can be counted per year, not per month.")
    year = dexpr if dkind == "year" else func.date_part("year", dexpr)
    conds = [dexpr.isnot(None), rec.c._id.isnot(None)]
    for v, f, _w in (clause.filters if clause else []):
        conds.append(_sql_filter(getattr(table_for(v).c, v.cid), v, f))
    if not whole:
        conds.append(subject.c._id.in_(list(ids)))

    def statement(*cols):
        st = select(*cols)
        st = b.from_builder.modify_statement(st)
        st = b.where_builder.modify_statement(st)
        for t, on in joins:
            st = st.outerjoin(t, on)
        return st.where(*conds)

    if first:
        firsts = statement(subject.c._id.label("_sid"), func.min(dexpr).label("d")).group_by(subject.c._id).subquery("firsts")
        y = cast(firsts.c.d if dkind == "year" else func.date_part("year", firsts.c.d), Integer)
        if by == "month":
            per = func.to_char(firsts.c.d, "YYYY-MM")
        else:
            per = y
        stmt = select(per.label("period"), func.count().label("patients")).select_from(firsts).group_by(per).order_by(per)
    else:
        per = func.to_char(dexpr, "YYYY-MM") if by == "month" else cast(year, Integer)
        stmt = statement(per.label("period"), func.count(distinct(subject.c._id)).label("patients"),
                         func.count(distinct(rec.c._id)).label("records")).group_by(per).order_by(per)
    engine = get_sql_alchemy_db_engine(cu.dataset)
    with engine.connect() as conn:
        rows = conn.execute(stmt.limit(OVER_TIME_MAX + 1)).fetchall()
    out_rows = [[_figure(r.period), int(r.patients)] + ([] if first else [int(r.records)]) for r in rows[:OVER_TIME_MAX]]
    result["rows"] = out_rows
    if len(rows) > OVER_TIME_MAX:
        result["truncated"] = True
        notes.append(f"Only the first {OVER_TIME_MAX} periods are here; ask per year, or for a shorter span.")
    if out_rows:
        result["span"] = [out_rows[0][0], out_rows[-1][0]]
    notes.append("Each row counts distinct patients with such a record in that period"
                 + (" for the first time (each patient once)." if first else "; a patient seen in several periods is in each."))
    return result


def _record_label(v: Var) -> str:
    """A column's name as the dictionary says it ("visit type" for encounterclass), else
    the variable's own name."""
    words = D.FIELDS.get(v.collection, {}).get(v.short)
    if words and D.norm(v.name) == D.norm(v.short):
        return words[0]
    return v.name


def _record_kind(coll: str, clause) -> str:
    words = {"observation": "lab result", "encounter": "visit", "condition": "condition",
             "medication": "prescription", "procedure": "procedure"}.get(coll, coll)
    if clause is None or not clause.filters:
        return f"{words} records"
    return f"{words} records: " + "; ".join(what for _, _, what in clause.filters)


def _record_fields(ident, S, cu, coll: str, asked) -> list[Var]:
    """The columns of a records row: the dataset's usual ones for that kind of record
    (dates, name, value, units), every displayable one with 'all', or the ones asked for.
    An identifying column is never in the defaults and is refused when asked for."""
    pool = [v for v in _vars(ident, coll) if v.concept.get_display_processor(cu) is not None]
    if asked in (None, "", []):
        wanted = list(D.RECORD_FIELDS.get(coll) or [])
        chosen = [v for short in wanted for v in pool if v.short == short]
        if not chosen:
            dated = [D.DATE_FIELD.get(coll), D.NAME_FIELD.get(coll), D.VALUE_FIELD.get(coll)]
            chosen = [v for short in dated if short for v in pool if v.short == short]
            chosen += [v for v in sorted(pool, key=lambda v: float(v.concept.order or 0)) if v not in chosen][:8 - len(chosen)]
        return [v for v in chosen if not S._identifies_person(v.concept)]
    if isinstance(asked, str) and D.norm(asked) in ("all", "everything", "every field"):
        return [v for v in sorted(pool, key=lambda v: float(v.concept.order or 0)) if not S._identifies_person(v.concept)]
    names = asked if isinstance(asked, list) else [asked]
    chosen = []
    for name in names:
        try:
            var = resolve_field(ident, str(name), coll)
        except AccessError as exc:
            try:
                var = resolve_field(ident, str(name), "subject")  # the patient's own field, beside the record's
            except AccessError:
                raise exc from None
        if var.concept.get_display_processor(cu) is None:
            raise AccessError(f"{var.label()} cannot be shown as a column.")
        if var.cid not in [c.cid for c in chosen]:
            chosen.append(var)
    S._require_columns_viewable(ident, [v.concept for v in chosen])
    return chosen


def _collection_named(ident, text: str) -> str | None:
    """A collection of the dataset by its own id or name, for dictionaries whose tables
    are not Synthea's (dataset1's lab_result)."""
    from chiron import models

    n = D.norm(text)
    if not n:
        return None
    for c in models.Collection.objects.filter(dataset=ident.dataset):
        if n in (D.norm(c.permanent_id), D.norm(c.name)):
            return c.permanent_id
    return None


def _subject_ids(cu, cd: list) -> list:
    """The cohort's patients (Chiron's row ids), with Chiron's own query builder: the
    cohort's conditions and the permission clause."""
    from sqlalchemy import select

    from chiron.query_definition import Cohort
    from chiron.query_engine.postgres.database import get_sql_alchemy_db_engine
    from chiron.query_engine.postgres.sql_alchemy_queries.query_builder import SqlAlchemyQueryBuilder

    b = SqlAlchemyQueryBuilder(cu, Cohort(cu, copy.deepcopy(cd)))
    subject = b.query_info.get_sql_alchemy_table_for_subject()
    stmt = select(subject.c._id).distinct()
    stmt = b.from_builder.modify_statement(stmt)
    stmt = b.where_builder.modify_statement(stmt)
    with get_sql_alchemy_db_engine(cu.dataset).connect() as conn:
        return [r[0] for r in conn.execute(stmt).fetchall()]


def _sql_filter(col, var: Var, f: dict):
    """One of chiron_query's own filter dicts (as _filter_for makes them) as a SQLAlchemy
    condition on the record's column: a name (every spelling), a number range, a date range."""
    from sqlalchemy import and_, func, or_

    if "selected_categories" in f:
        cond = col.in_(list(f["selected_categories"]))
        return ~cond if f.get("exclude_selected") else cond
    if "chiron_text_field_selection" in f:
        values = [v for v in str(f["chiron_text_field_selection"]).split("\n") if v != ""]
        cond = or_(*[func.lower(col) == v.lower() for v in values]) if values else col.isnot(None)
        return ~cond if f.get("exclude_selected") else cond
    parts = []
    if f.get("query_type") == "date_range":
        lo, hi = f.get("cd_numeric_min"), f.get("cd_numeric_max")
        if var.kind == "year":
            year = func.date_part("year", col)
            if lo is not None:
                parts.append(year >= int(lo))
            if hi is not None:
                parts.append(year <= int(hi))
        else:
            if lo is not None:
                parts.append(col >= datetime.strptime(str(lo), "%m/%d/%Y").date())
            if hi is not None:
                parts.append(col <= datetime.strptime(str(hi), "%m/%d/%Y").date())
    else:
        if f.get("cd_numeric_min") is not None:
            parts.append(col >= float(f["cd_numeric_min"]))
        if f.get("cd_numeric_max") is not None:
            parts.append(col <= float(f["cd_numeric_max"]))
    if not parts:
        raise AccessError(f"A filter on {var.label()} cannot be applied to records; put it in `where`.")
    return and_(*parts)


def _plain_value(v):
    """A database value as JSON: dates as YYYY-MM-DD, decimals as numbers."""
    import decimal

    if isinstance(v, datetime):
        return v.date().isoformat() if (v.hour, v.minute, v.second) == (0, 0, 0) else v.isoformat(sep=" ")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        return v
    return v


def _lab_prefilter(clause: Clause) -> tuple | None:
    """(name concept, stored name) when the clause is one lab or vital by name and nothing
    else; then its results are kept by Chiron's prefilter predicate (_statistics_statement)."""
    name_field = D.NAME_FIELD.get(clause.collection)
    if clause.count_rule or len(clause.filters) != 1 or not name_field:
        return None
    var, fields, _ = clause.filters[0]
    values = fields.get("selected_categories") if set(fields) == {"selected_categories"} else None
    if var.short != name_field or not isinstance(values, list) or len(values) != 1:
        return None
    return (var.concept, values[0])


def _without_lab_set(cd: list, name_concept, value: str) -> list:
    """The cohort without a group that only says "has a <value> result": with the results
    already kept to that lab by the prefilter, such a group changes nothing about which
    results are counted, and Chiron would check it with another pass over every result
    (the same vital in `where` and in the range: minutes instead of seconds). A group with a
    count rule, another filter or several names stays."""
    def redundant(g: dict) -> bool:
        if g.get("entry_type") != "criteria_set" or g.get("collection_id") != name_concept.collection.permanent_id:
            return False
        if g.get("subcol_count_restriction") not in (None, {"type": "at least", "value": 1}):
            return False
        entries = g.get("list") or []
        if len(entries) != 1:
            return False
        e = entries[0]
        return (e.get("concept_id") == name_concept.permanent_id and e.get("categories") == [value]
                and not e.get("exclude_selected") and not e.get("include_null_and_missing")
                and set(e) <= {"entry_id", "entry_type", "concept_id", "categories", "exclude_selected",
                               "include_null_and_missing", "prefilter_value"})

    return [g for g in cd if not redundant(g)]


def _statistics(cu, concept, proc, cd: list, prefilter: tuple | None = None) -> dict:
    """Chiron's statistics for a numeric variable within a cohort, in the shape Chiron's own
    get_statistics returns: {"stats": {min, max, avg, count_non_null, unique_patients},
    "count_missing_values", ...}.

    Chiron's get_statistics answers from its cache when it has the entry. Otherwise it runs
    eight statements, and each of min, max and average first gathers every value into one
    JSON array (json_agg over all the rows, then array functions on it). Over the 3.6 million
    systolic blood pressure readings in Synthea 100k each of those took minutes, so the range
    of a common vital could never be answered in time. The same numbers come from one plain
    aggregate over the same rows: Chiron's query builder supplies the FROM and WHERE exactly as
    for its own statistics (the cohort, the user's permissions, and only the lab's own
    results), and Postgres's min, max, avg and count do the rest in one pass."""
    from chiron.cache import hashing
    from chiron.cache.cached_concept_stats import CachedConceptStatsWrapper
    from chiron.query_definition import Cohort

    cohort = Cohort(cu, cd)
    value = prefilter[1] if prefilter else proc.prefilter_value
    cached = CachedConceptStatsWrapper(cu, cohort, concept, value).find_matching_cache_entry()
    if cached:
        return cached.get_stats()
    # Kept on disk like value lists (until the dataset is next loaded), keyed by the cohort's
    # meaning, the patients the user may see and the variable: the same question from another
    # conversation, or from three models at once, runs the query once. A vital's range over
    # 3.6 million readings takes about a minute; while one process computes it the others
    # wait for its result instead of running the same query against the same database.
    dataset_id = cu.dataset.unique_id
    key = f"range__{concept.permanent_id}__{hashing.create_subject_permission_hash(cu)[:12]}__{_cohort_key([cd, value])}"
    path = _value_cache_file(dataset_id, key)
    stamp = _etl_stamp(dataset_id)

    def fresh():
        try:
            cached = json.loads(path.read_text())
            if cached.get("stamp") == stamp and time.time() - cached.get("made", 0) < 7 * 86400:
                return cached["stats"]
        except (OSError, ValueError, KeyError):
            pass
        return None

    stats = fresh()
    if stats is None:
        with _computing(path):
            stats = fresh()  # another process may have finished it while this one waited
            if stats is None:
                stats = _aggregate_statistics(cu, concept, proc, cohort, prefilter, aggregate=False)
                try:
                    tmp = path.with_suffix(".tmp")
                    tmp.write_text(json.dumps({"stamp": stamp, "made": time.time(), "stats": stats}, default=str))
                    os.chmod(tmp, 0o600)
                    os.replace(tmp, path)
                except OSError:
                    pass
    if cu.access_level == cu.AccessLevel.AGG:
        stats = proc.aggregate_stats(copy.deepcopy(stats))
    return stats


def _cohort_key(cd) -> str:
    """A cohort definition's meaning as a short hash: the same filters, groups and count rules
    give the same key whatever entry ids Chiron handed out (any JSON-able structure holding
    cohort definitions may be given)."""
    import hashlib

    ids: dict[str, str] = {}

    def canon(x):
        if isinstance(x, dict):
            out = {}
            for k in sorted(x):
                v = x[k]
                if k == "entry_id" and isinstance(v, str):
                    v = ids.setdefault(v, f"e{len(ids) + 1}")
                out[k] = canon(v)
            return out
        if isinstance(x, list):
            return [canon(v) for v in x]
        return x

    return hashlib.md5(json.dumps(canon(cd), sort_keys=True, default=str).encode()).hexdigest()[:16]


@contextlib.contextmanager
def _computing(path):
    """An exclusive lock on <path>.lock while this process computes the cached value; any
    other process wanting the same value waits here, then finds it on disk."""
    import fcntl

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        f = open(path.with_suffix(".lock"), "w")
    except OSError:
        yield
        return
    try:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(f, fcntl.LOCK_UN)
        finally:
            f.close()


def _statistics_statement(cu, concept, proc, cohort, prefilter: tuple | None = None):
    """The one SQL statement behind _aggregate_statistics: min, max, average, the number of
    results with a value, of patients with one, of results without one, and of patients with
    a result without one. Its FROM and WHERE are Chiron's own, from the same query builder
    Chiron's statistics use, with the same arguments.

    prefilter = (name concept, stored name) keeps only the lab's own results the way Chiron's
    own lab statistics do: a plain predicate on the name (Chiron's "prefilter"), with the
    cohort left as it is. A criteria set for the lab in the cohort gives the same rows but
    costs a second pass over every result, and a third when the cohort already names the lab."""
    from sqlalchemy import Date, cast, distinct, func, select, tuple_

    from chiron.query_engine.postgres.sql_alchemy_queries.query_builder import SqlAlchemyQueryBuilder

    prefilters = proc.collection_prefilters
    if prefilter:
        name_concept, value = prefilter
        prefilters = {name_concept.collection.permanent_id: {
            "concept_id": name_concept.permanent_id,
            "full_database_field_name": name_concept.get_full_database_field_name(),
            "value": value}}
    b = SqlAlchemyQueryBuilder(cu, cohort, target_collection=concept.collection, prefilters=prefilters)
    info = b.query_info
    col_table = info.get_sql_alchemy_table_for_concept(concept)
    coll_table = info.get_sql_alchemy_table_for_collection(concept.collection)
    subject = info.get_sql_alchemy_table_for_subject()
    stored = getattr(col_table.c, concept.permanent_id)
    column = concept.get_display_processor(cu).sql_alchemy_map_in_query(stored)
    has, missing = column != None, column == None  # noqa: E711  (SQL "is not null" / "is null")
    # A date shown as a date (not mapped to a year) has no SQL average: Postgres refuses
    # avg(date), and the whole range failed with it ("function avg(date) does not exist").
    # Its average is the middle date: the average of the dates as moments, as a date again.
    if column is stored and KINDS.get(type(proc).__name__) == "date":
        average = cast(func.to_timestamp(func.avg(func.extract("epoch", column))), Date)
    else:
        average = func.avg(column)
    stmt = select(func.min(column), func.max(column), average,
                  func.count(distinct(tuple_(coll_table.c._id, column))).filter(has),
                  func.count(distinct(subject.c._id)).filter(has),
                  func.count(distinct(coll_table.c._id)).filter(missing),
                  func.count(distinct(subject.c._id)).filter(missing))
    stmt = b.from_builder.modify_statement(stmt)
    stmt = b.where_builder.modify_statement(stmt)
    if concept.multivalue and col_table not in info.get_core_lookup_tables()[concept.collection.permanent_id]:
        stmt = stmt.outerjoin(col_table, coll_table.c._id == col_table.c._collection_id)
    return stmt


def _aggregate_statistics(cu, concept, proc, cohort, prefilter: tuple | None = None, aggregate: bool = True) -> dict:
    """The statistics of _statistics in one SQL pass (_statistics_statement). The numbers are
    Chiron's own: the average is rounded to three significant digits, as Chiron's is. With
    aggregate=False the counts are left exact for an aggregate-level user (for the cache; the
    caller applies the user's level)."""
    from chiron import helpers
    from chiron.query_engine.postgres.database import get_sql_alchemy_db_engine

    stmt = _statistics_statement(cu, concept, proc, cohort, prefilter)
    with get_sql_alchemy_db_engine(cu.dataset).connect() as conn:
        lo, hi, avg, n, patients, missing, subjects_missing = conn.execute(stmt).one()
    if isinstance(avg, (date, datetime)):
        avg = avg.isoformat()  # a date's average is a date (see _statistics_statement)
    elif avg is not None:
        avg = helpers.round_sig_3(float(avg), round_whole_number=False)
    stats = {
        "stats": {"min": lo, "max": hi,
                  "avg": avg,
                  "count_non_null": n, "unique_patients": patients},
        "count_missing_values": missing,
        "count_subjects_with_missing_values": subjects_missing,
        "histogram_data": [],
    }
    if aggregate and cu.access_level == cu.AccessLevel.AGG:
        stats = proc.aggregate_stats(stats)
    return stats


if __name__ == "__main__":
    import sys

    from chiron_mcp.bootstrap import ensure_django

    ensure_django()
    if len(sys.argv) == 3 and sys.argv[1] == "--warm":
        for line in warm(sys.argv[2]):
            print(line)
    else:
        print("python -m chiron_mcp.query --warm <dataset_id>")
