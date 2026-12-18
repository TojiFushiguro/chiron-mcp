"""Chiron MCP server.

Runs in-process against Chiron rather than over its REST API, because
`QueryToolsViewSet._get_cohort_def` (chiron/api/viewsets/query_tools.py:204-214)
discards any caller-supplied cohort_def and returns the caller's active server-side
snapshot instead.  An HTTP wrapper would therefore have to mutate a researcher's
live workspace on every turn -- and `CohortDefSnapshot.save` deletes their redo
stack (chiron/models/user_models.py:189-193).

The design is stateless by choice: every tool takes a cohort_def and returns one,
so the model holds the working query and Chiron holds none.  No tool in this server
writes a snapshot.
"""

from __future__ import annotations

import bisect
import copy
import json
import os
import sys
from typing import Any

from chiron_mcp.bootstrap import ensure_django

ensure_django()

from mcp.server.mcpserver import MCPServer  # noqa: E402

from chiron_mcp import filters, identity  # noqa: E402
from chiron_mcp import pg  # noqa: E402,F401  (the connection hook for the shared-memory retry)
from chiron_mcp.config import CONFIG  # noqa: E402
from chiron_mcp.identity import AccessError  # noqa: E402

if CONFIG.oauth:
    # The HTTP endpoint with a Chiron login in front of it: each caller is identified by
    # their token and every tool acts as that person (chiron_mcp.oauth).
    from chiron_mcp import oauth  # noqa: E402

    mcp = MCPServer("chiron", **oauth.server_kwargs())
    oauth.register_routes(mcp)
else:
    mcp = MCPServer("chiron")


# Ask puts a word joiner (U+2060, invisible) after every "@" of a prompt, so that the CLI
# never takes "@path" for a file of the server's to attach (webapp.cli_prompt). A model may
# copy it into what it passes a tool ("@\u2060gmail.com"), where it would match nothing: no
# tool argument keeps one. It is no part of any value, name or code in Chiron.
_JOINER = "\u2060"


def _without_joiner(value):
    if isinstance(value, str):
        return value.replace(_JOINER, "") if _JOINER in value else value
    if isinstance(value, dict):
        return {_without_joiner(k): _without_joiner(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(_without_joiner(v) for v in value)
    return value


def _argument_error(name: str, exc) -> str:
    """What the model is told when its arguments do not fit a tool: which argument, what was
    expected, and what kind of thing it gave. Never the value itself. The tool library's own
    wording quotes the value, the model program keeps a tool's error in a file of its own
    (its notes about the tool server), and a value can be a patient's name."""
    tool = mcp._tool_manager.get_tool(name)
    known = set(((getattr(tool, "parameters", None) or {}).get("properties") or {}))
    parts = []
    for err in exc.errors(include_url=False, include_context=False)[:12]:
        loc = list(err.get("loc") or ())
        where = str(loc[0]) if loc and str(loc[0]) in known else "an argument this tool does not have"
        where += "".join(f"[{p}]" for p in loc[1:] if isinstance(p, int))
        kind = str(err.get("type") or "")
        given = "" if kind == "missing" or "input" not in err else f" (a {type(err['input']).__name__} was given)"
        said = {"missing": "is required", "extra_forbidden": "is not one of its arguments",
                "unexpected_keyword_argument": "is not one of its arguments"}.get(kind) or str(err.get("msg") or "does not fit")
        parts.append(f"{where}: {said}{given}")
    return f"Error executing tool {name}: the arguments do not fit. " + "; ".join(parts or ["see the tool's description"])


def _clean_tool_arguments() -> None:
    """Every tool call's arguments pass _without_joiner first, and a call that fails before
    or outside its tool says so without the values it was given (_argument_error) and
    without the error's own words (a fault line instead: faults.fault). Done where the
    library hands a call to its tool (its manager), so no tool, present or future, is left
    out; tests/cli_walls.py calls one through the real transport to prove it still holds."""
    from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
    from pydantic import ValidationError

    from chiron_mcp import faults

    manager = mcp._tool_manager
    if getattr(manager, "_chiron_clean", False):
        return
    inner = manager.call_tool

    async def call_tool(name, arguments, *args, **kwargs):
        try:
            return await inner(name, _without_joiner(arguments), *args, **kwargs)
        except UnexpectedToolError as exc:
            # a tool failed in a way it did not expect: the library would print the whole
            # error (with what it was working on) to this server's error output
            cause = exc.__cause__ or exc
            faults.fault("tool", cause)
            raise ToolError(f"Error executing tool {name}: it failed in a way it did not expect "
                            f"({type(cause).__name__}). Try once more, or another way.") from None
        except ToolError as exc:
            if isinstance(exc.__cause__, ValidationError):
                raise ToolError(_argument_error(name, exc.__cause__)) from None
            raise

    manager.call_tool = call_tool
    manager._chiron_clean = True


_clean_tool_arguments()


# --- helpers -----------------------------------------------------------------


def _err(exc: Exception) -> dict:
    return {"error": str(exc)}


def _again_without_parallel_workers(call, may_repeat=lambda: True) -> dict:
    """A tool's result. When Postgres had no shared memory left for parallel workers (big
    queries at the same time), the same call once more without them: slower, but it needs
    none (chiron_mcp.pg)."""
    from chiron_mcp import pg

    out = call()
    if isinstance(out, dict) and "error" in out and pg.out_of_shared_memory(json.dumps(out, default=str)) \
            and may_repeat():
        with pg.without_parallel_workers():
            out = call()
    return out


def _concept_by_name(ident, text: str):
    """A published concept of the dataset whose id, short id or name is `text` (case and
    punctuation aside), or whose name is a close spelling of it."""
    import difflib

    from chiron import models
    from chiron_mcp import dictionary as D

    want = D.norm(text)
    pool = list(models.Concept.objects.filter(collection__dataset=ident.dataset, published=True)
                .select_related("collection"))
    names = {}
    for c in pool:
        for key in (c.permanent_id, c.permanent_id.split("__")[-1], c.name or ""):
            if key:
                names.setdefault(D.norm(key), c)
    hit = names.get(want)
    if hit is None:
        close = difflib.get_close_matches(want, list(names), n=1, cutoff=0.86)
        hit = names[close[0]] if close else None
    if hit is None:
        raise AccessError(
            f"No published concept {text!r} in dataset {ident.dataset_id!r}; give a concept_id "
            "(or a variable's exact name)."
        )
    return hit


def _concept(ident, concept_id: str):
    from chiron import models

    oConcept = models.Concept.objects.filter(
        permanent_id=concept_id, collection__dataset=ident.dataset, published=True
    ).first()
    if not oConcept:
        raise AccessError(
            f"No published concept {concept_id!r} in dataset {ident.dataset_id!r}."
        )
    return oConcept


# --- strict inputs ---------------------------------------------------------------------
#
# Chiron reads only the fields it knows and silently ignores the rest, and it stores any
# count-rule type it is given while counting every unknown one as "exactly". A model that
# guesses a field ("criteria_set_id", "min_count") or writes "at_least" therefore gets a
# normal-looking wrong number. These checks turn each such guess into an error that says
# what to do instead, or, for a count rule spelled another common way, into the rule it
# plainly meant (and the reply says so).

COUNT_RULES = ("at least", "at most", "exactly")
_RULE_ALIASES = {
    **{k: "at least" for k in ("at_least", "atleast", "at-least", "least", "min", "minimum",
                               ">=", "≥", "gte", "ge", "more than or equal", "or more")},
    **{k: "at most" for k in ("at_most", "atmost", "at-most", "most", "max", "maximum",
                              "<=", "≤", "lte", "le", "or fewer", "or less")},
    **{k: "exactly" for k in ("exact", "=", "==", "eq", "equal", "equals", "equal to",
                              "exactly_n")},
}

# The filter fields Chiron's filter processors read (chiron/processors/cohort_def/*.py);
# which of them a given variable takes is in chiron_describe_concept's filter_input.
FILTER_FIELDS = frozenset({
    "selected_categories", "exclude_selected", "include_null_and_missing", "cd_numeric_min",
    "cd_numeric_max", "query_type", "days_ago", "ignore_warnings", "include_ontology_unknown",
    "chiron_text_field_selection", "chiron_ontology_field_selection", "cd_age_min_year",
    "cd_age_min_day", "cd_age_max_year", "cd_age_max_day",
})
# Fields each transformation reads (chiron/api/utils/cohort_def.py), besides "type".
TRANSFORM_FIELDS = {
    "add_entry": frozenset({"concept_id", "entry_id", "prefilter_value", "validate_only"}) | FILTER_FIELDS,
    "delete_entry": frozenset({"entry_id", "remove_empty_criteria_sets"}),
    "add_criteria_set": frozenset({"collection_id"}),
    "delete_criteria_set": frozenset({"entry_id"}),
    "change_to_boolean_or": frozenset({"entry_id"}),
    "change_to_boolean_and": frozenset({"entry_id"}),
    "sort_cd_entries": frozenset({"entry_id", "child_ids"}),
    "clear_all": frozenset(),
    "add_criteria_set_count_rule": frozenset({"entry_id", "rule_operator", "rule_count"}),
    "set_criteria_set_alias": frozenset({"entry_id", "alias"}),
    "create_event_rule": frozenset({"entry_id"}),
    "delete_event_rule": frozenset({"entry_id"}),
    # modify_event_rule also takes the chosen option's own fields (chiron_event_rule_options)
}
TRANSFORM_REQUIRED = {
    "add_entry": ("concept_id",),
    "delete_entry": ("entry_id",),
    "add_criteria_set": ("collection_id",),
    "delete_criteria_set": ("entry_id",),
    "change_to_boolean_or": ("entry_id",),
    "change_to_boolean_and": ("entry_id",),
    "sort_cd_entries": ("entry_id", "child_ids"),
    "add_criteria_set_count_rule": ("entry_id", "rule_operator", "rule_count"),
    "set_criteria_set_alias": ("entry_id", "alias"),
    "create_event_rule": ("entry_id",),
    "modify_event_rule": ("entry_id", "option_type"),
    "delete_event_rule": ("entry_id",),
}

PLACE_IN_GROUP = (
    "A new filter always goes into the FIRST group (criteria set) of its table, so two "
    "filters on one table describe ONE record. To ask about two different records of the "
    "same table (asthma AND, separately, COPD; an HbA1c of 6.5 or more and, at another "
    "time, one below 5.7): add_criteria_set with that table's collection_id, add_entry "
    "the second filter, then sort_cd_entries with entry_id = the new group's entry_id and "
    "child_ids = [the new group's filters..., the new filter's entry_id], which moves it "
    "into the new group. Groups combine with AND."
)
_KEY_HINTS = (
    (("criteria_set_id", "criteria_set", "criteria_set_entry_id", "parent_id", "parent_entry_id",
      "set_id", "set_entry_id", "target_entry_id", "group_id", "group", "target_set"),
     PLACE_IN_GROUP),
    (("min_count", "max_count", "count", "rule", "rule_type", "subcol_count_restriction",
      "at_least", "at_most", "exactly", "times", "occurrences"),
     "Counting records (\"at least 3 emergency visits\") is its own transformation: "
     "{'type': 'add_criteria_set_count_rule', 'entry_id': <the group's entry_id>, "
     "'rule_operator': 'at least' | 'at most' | 'exactly', 'rule_count': 3}."),
    (("min", "max", "minimum", "maximum", "value", "values", "gt", "gte", "lt", "lte", "operator", "op"),
     "Number and date limits are cd_numeric_min / cd_numeric_max (both inclusive); "
     "category values go in selected_categories. Check chiron_describe_concept's filter_input."),
)
_HAS_VALUE_WORDS = ("has_value", "is_not_missing", "not_missing", "not_null", "is_not_null",
                    "exists", "present", "has_date", "not_empty", "notnull")
HAS_VALUE_HINT = (
    "To require that a date is present (\"has died\" = has a death date), use "
    "query_type 'date_range' with only cd_numeric_min set long before any record: "
    "'01/01/1800', or the year 1800 where chiron_describe_concept says the date takes "
    "years (de-identified dates). For a number, use cd_numeric_min below any possible "
    "value. Chiron has no separate has-value filter."
)


def normalize_count_rule(rule) -> tuple[str, str | None]:
    """A count-rule operator as Chiron reads it, and a note when it was spelled another way."""
    text = str(rule or "").strip()
    if text in COUNT_RULES:
        return text, None
    canon = _RULE_ALIASES.get(text.lower()) or (text.lower() if text.lower() in COUNT_RULES else None)
    if canon is None:
        raise AccessError(f"Unknown count rule {rule!r}. Chiron's count rules are "
                          f"{', '.join(repr(r) for r in COUNT_RULES)} (with a space).")
    return canon, f"Count rule {rule!r} read as {canon!r}; Chiron spells it {canon!r}."


def check_transformation(transformation: dict) -> tuple[dict, list[str]]:
    """The transformation as Chiron should receive it, plus notes; raises AccessError with
    the fix when it carries a field no transformation reads, misses a required field, or
    asks for a filter Chiron does not have."""
    if not isinstance(transformation, dict):
        raise AccessError("transformation must be an object with a 'type'.")
    t = dict(transformation)
    ttype = t.get("type")
    notes: list[str] = []
    missing = [k for k in TRANSFORM_REQUIRED.get(ttype, ()) if t.get(k) in (None, "", [])]
    if missing:
        raise AccessError(f"{ttype} needs {', '.join(missing)}.")
    allowed = TRANSFORM_FIELDS.get(ttype)
    if allowed is not None:
        unknown = sorted(set(t) - allowed - {"type"})
        if unknown:
            hints = [h for keys, h in _KEY_HINTS if any(k.lower() in keys for k in unknown)]
            raise AccessError(
                f"{ttype} does not read {', '.join(repr(k) for k in unknown)}: Chiron would "
                f"silently ignore {'it' if len(unknown) == 1 else 'them'}. "
                + (" ".join(dict.fromkeys(hints)) + " " if hints else "")
                + f"Fields {ttype} reads: {', '.join(sorted(allowed))}.")
    if ttype == "add_criteria_set_count_rule":
        t["rule_operator"], note = normalize_count_rule(t.get("rule_operator"))
        if note:
            notes.append(note)
        try:
            n = int(str(t.get("rule_count")).strip())
        except ValueError:
            raise AccessError(f"rule_count must be a whole number, not {t.get('rule_count')!r}.") from None
        if n < 0:
            raise AccessError("rule_count cannot be negative.")
        t["rule_count"] = n
    if ttype == "add_entry":
        qt = str(t.get("query_type") or "").strip().lower()
        if qt in _HAS_VALUE_WORDS or str(t.get("chiron_text_field_selection") or "").lower() in _HAS_VALUE_WORDS:
            raise AccessError(f"There is no {qt or 'has-value'!r} filter. " + HAS_VALUE_HINT)
    return t, notes


def normalize_cohort_rules(cohort_def: list) -> tuple[list, list[str]]:
    """The cohort with every count rule spelled the way Chiron reads it (a definition
    written by hand may say "at_least"), plus notes; raises on an unknown rule."""
    cd = copy.deepcopy(cohort_def or [])
    notes: list[str] = []
    for entry in cd:
        rule = (entry or {}).get("subcol_count_restriction") if isinstance(entry, dict) else None
        if isinstance(rule, dict) and rule.get("type") not in (None, *COUNT_RULES):
            rule["type"], note = normalize_count_rule(rule.get("type"))
            notes.append(note)
    return cd, notes


def _validated_cohort(ident, cohort_def: list):
    """Build a Cohort and refuse to proceed if it has errors.

    This guard is load-bearing: `clean_cohort_def` replaces an errored definition
    with an EMPTY list (chiron/query_definition/cohort_def_functions.py:72-75), and
    an empty cohort_def matches EVERY subject.  Running an errored definition would
    therefore silently return the whole dataset instead of failing.

    Count rules spelled another common way are corrected first (normalize_cohort_rules);
    the corrections are added to the cohort's warnings so the caller sees them.
    """
    from chiron import query_definition as qdef

    cohort_def, rule_notes = normalize_cohort_rules(cohort_def)
    _require_cohort_viewable(ident, cohort_def)
    try:
        cohort = qdef.Cohort(identity.checked_chironuser(ident), cohort_def or [])
    except Exception as exc:  # noqa: BLE001
        raise AccessError(
            f"Malformed cohort_def ({type(exc).__name__}: {exc}). Build it with "
            "chiron_edit_cohort rather than by hand -- entries carry required keys such as "
            "entry_type, entry_id and collection_id."
        ) from exc
    if cohort.errors:
        raise AccessError(
            "Cohort definition has errors, refusing to run it (an errored definition is "
            "reduced to an empty one, which would match every subject in the dataset). "
            f"Errors: {cohort.errors}"
        )
    if rule_notes:
        cohort.warnings = list(cohort.warnings or []) + rule_notes
    return cohort


# --- table columns -------------------------------------------------------------------
#
# A column is {"concept_id", "aggregation"?, "settings"?, "alias"?}. Chiron groups result
# rows by the columns that are NOT aggregated ("stack"), and combines aggregated columns
# within each row: a list, a count, a sum. So stacking only gender gives one row per
# gender, with every aggregated column summed over that gender; patient-level columns
# such as birthdate are what make one row per patient. With no aggregation given a
# column gets Chiron's own default, exactly as when added in the UI: stack for
# patient-level variables, list_distinct for everything else.

def _apply_td(cu, table_def: dict, transformation: dict) -> dict:
    """One Chiron table_def transformation, on copies (some of them edit their input)."""
    from chiron.api.utils import table_def as td_utils

    result = td_utils.transformation_function_lookup[transformation["type"]](
        cu, copy.deepcopy(table_def or {}), copy.deepcopy(transformation)
    )
    if not result.get("transformation_successful"):
        raise AccessError(f"Chiron rejected the column change: {result.get('transformation_errors')}")
    return copy.deepcopy(result["table_def"])


def _aggregation_id(col: dict) -> str | None:
    """The aggregation a column spec asks for, accepting the older spelling too."""
    agg = col.get("aggregation")
    if agg is None and col.get("aggregation_method"):
        agg = col["aggregation_method"]
    if agg is None and col.get("aggregate") is False:
        agg = "stack"
    if agg is None:
        return None
    return str(agg).strip().lower().replace(" ", "_").replace("-", "_")


_COLUMN_HELP = (
    'A column here is {"concept_id": ..., "aggregation"?: ..., "settings"?: {...}}, where concept_id may be the variable\'s '
    'plain name ("birthdate", "medication description"): chiron_saved_reports(report_id=...) and chiron_results list a '
    'table\'s columns. To show a column that is already there another way, '
    'pass set_aggregation [{"column": <its name>, "aggregation": ..., "settings"?: {...}}]; for yes/no (does the patient '
    'have this value) that is "aggregation": "has_value" with "settings": {"values": ["albuterol"], "return_value": '
    '"boolean"}, where a value may be a plain word: every recorded spelling of it is looked for.')


def _column_specs(columns) -> list[dict]:
    """Column specs as the tools take them, or a refusal that says what a column is. (A
    model that has just used chiron_query's plain columns writes one of those here.) The
    variable may be given as "name" or "column" in place of "concept_id"."""
    if not isinstance(columns, list):
        raise AccessError("Columns are a list. " + _COLUMN_HELP)
    out = []
    for col in columns:
        ref = next((col[k] for k in ("concept_id", "name", "column") if isinstance(col.get(k), str) and col[k].strip()), None) \
            if isinstance(col, dict) else None
        if ref is None:
            raise AccessError(f"Not a column: {json.dumps(col, default=str)[:160]}. " + _COLUMN_HELP)
        out.append(col if col.get("concept_id") == ref else {**col, "concept_id": ref})
    return out


def _column_concept(ident, text):
    """The variable a column names: its concept_id, or failing that the plain words
    chiron_query takes for a column ("birthdate", "medication description"), so a column
    can be added by the name the user said. An id with the right variable and the wrong
    table before it is read by its last words."""
    from chiron import models

    text = str(text or "").strip()
    oConcept = models.Concept.objects.filter(permanent_id=text, collection__dataset=ident.dataset, published=True).first()
    if oConcept:
        return oConcept
    from chiron_mcp import query as Q

    parts = [part for part in text.split("__") if part]
    first = None
    for phrase in [text] + ([" ".join(parts[-2:]), parts[-1]] if len(parts) >= 2 else []):
        try:
            return Q._column_var(ident, phrase.replace("_", " ")).concept
        except AccessError as exc:
            first = first or exc
    raise first


def _spellings(ident, oConcept, values: list) -> list:
    """The recorded values a yes/no column looks for. A value written as it is recorded is
    kept as it is. A plain word ("albuterol") becomes every recorded spelling chiron_query
    would match for it, so the column can be asked for in the user's own words; a word that
    matches nothing is refused with the values there are, where it used to be saved and
    the column was then false for everyone."""
    from chiron_mcp import query as Q

    var = next((v for v in Q.catalogue(ident) if v.cid == oConcept.permanent_id), None)
    if var is None:
        return values
    recorded = {str(k) for k in Q._groups(ident, var)[1]}
    out: list = []
    for value in values:
        found = [value] if str(value) in recorded else Q.resolve_values(ident, var, [str(value)])[0]
        out += [x for x in found if x not in out]
    return out


def _column_transformation(cu, oConcept, col: dict, ident=None) -> dict:
    """The add_entry transformation for one column, its aggregation checked first.

    Chiron's own form validation accepts any aggregation name and saves it, and the table
    then fails when it runs; so the name is checked against the methods Chiron offers
    for this variable, and the settings against the inputs that method takes.
    """
    dp = oConcept.get_display_processor(cu)
    if dp is None:
        raise AccessError(f"{oConcept.permanent_id!r} cannot be shown as a column.")
    transformation = {"type": "add_entry", "concept_id": oConcept.permanent_id}
    agg = _aggregation_id(col)
    if agg is not None:
        methods = {m.id: m for m in dp.aggregation_methods}
        if agg != "stack" and agg not in methods:
            raise AccessError(
                f"{oConcept.name!r} cannot be shown as {agg!r}. Choose from: stack, "
                + ", ".join(methods) + " (chiron_column_options explains each)."
            )
        transformation["aggregation_method"] = agg
        if agg != "stack":
            allowed = {i["id"] for i in methods[agg].get_inputs(
                cu, {"concept_id": oConcept.permanent_id})}
            settings = dict(col.get("settings") or {})
            for key in ("aggregation_criteria_set", "only_records_in"):
                if key in settings and key not in col:  # passed among the settings
                    col = {**col, key: settings.pop(key)}
            for key in allowed:  # settings passed at the top level, the older way
                if key in col and key not in settings:
                    settings[key] = col[key]
            unknown = sorted(set(settings) - allowed)
            if unknown:
                raise AccessError(
                    f"Aggregation {agg!r} takes the settings {sorted(allowed) or 'none'}, "
                    f"not {unknown}."
                )
            if isinstance(settings.get("values"), str):
                settings["values"] = [settings["values"]]
            if agg == "has_value" and ident is not None and isinstance(settings.get("values"), list) and settings["values"]:
                settings["values"] = _spellings(ident, oConcept, settings["values"])
            transformation.update(settings)
    # Summarise only the records one group of the cohort matches ("highest HbA1c" = max of
    # the value over the HbA1c group's results), Chiron's aggregation_criteria_set. It is
    # a column option, not one of the aggregation's own settings.
    only_in = col.get("aggregation_criteria_set") or col.get("only_records_in")
    if only_in:
        if agg in (None, "stack"):
            raise AccessError("aggregation_criteria_set needs an aggregation such as max, min or has_value.")
        transformation["aggregation_criteria_set"] = only_in
    if col.get("alias"):
        transformation["entry_alias"] = col["alias"]
    return transformation


# Variables whose values identify a person outright. A dictionary marks such a concept
# has_phi; these short names cover one that does not (a synthetic dataset's "first" and
# "last"). The patient id is a pseudonymous key and stays, as in Chiron's own Results tab.
_DIRECT_IDENTIFIERS = {"first", "last", "name", "firstname", "lastname", "fullname", "maiden",
                       "ssn", "drivers", "passport", "address", "phone", "email"}


def _identifies_person(oConcept) -> bool:
    short = str(getattr(oConcept, "permanent_id", "") or "").split("__")[-1].lower()
    return bool(getattr(oConcept, "has_phi", False)) or short in _DIRECT_IDENTIFIERS


_LEVEL_WORDS = {"agg": "aggregate only", "deid": "de-identified", "phi": "full access"}


def _names_off(ident) -> str:
    """Why a name is refused, in words the model can pass on: names follow their own
    switch on the account's row (Chiron's can_view_subject_details, "may see identifying
    columns" on Ask's Admin page), not its level, so a full-access account without the
    switch is refused like a de-identified one. Saying "de-identified" to such a person
    is wrong, and they are often the admin who can turn it on."""
    if _group_names_off():
        # A question in a group chat made to show no names, or in someone's conversation
        # whose access shows none: the switch is the group's (the owner's), so pointing at
        # the account's own switch would be wrong.
        owner = _cap_owner()
        if owner:
            return (f"names and other identifying columns are off in this conversation: it is {owner}'s, and "
                    f"every answer in it uses {owner}'s access, which shows no names, whoever asks.")
        return ("names and other identifying columns are off in this group chat: it was made to show "
                "no names, so nobody in it is shown them, whatever their own access.")
    level = getattr(ident, "access_level", None)
    raw = getattr(getattr(ident, "chironuser", None), "access_level", None) or level
    words = _LEVEL_WORDS.get(raw, raw)
    if raw and level and raw != level:
        words += f" (Ask uses at most {_LEVEL_WORDS.get(level, level)})"
    try:
        admin = bool(ident.chironuser.user.is_superuser)
    except Exception:  # noqa: BLE001  (a stand-in identity, or no user row)
        admin = False
    who = ("This account is an admin, so it can switch them on for itself"
           if admin else "An admin can switch them on for this account")
    return ("names and other identifying columns are switched off for this account on this dataset. "
            + (f"That switch is separate from its access level, which is {words}. " if words else "")
            + f"{who} on the People tab of Ask's Admin page (Edit, 'may see identifying columns').")


def _group_names_off() -> bool:
    """Whether names are off because this question is in a group chat that shows none."""
    from chiron_mcp import identity as _identity

    return bool(CONFIG.names_off or not _identity.current_cap()[1])


def _cap_owner() -> str:
    """Whose conversation a capped question is in ("" for a group chat): identity.cap_owner."""
    from chiron_mcp import identity as _identity

    return _identity.cap_owner()


def _names_how_to_say() -> str:
    if _group_names_off():
        owner = _cap_owner()
        if owner:
            return (f"Say that this conversation, {owner}'s, shows no names, and offer columns that do not "
                    "identify anyone (birthdate, gender, city) or counts.")
        return ("Say that this group chat shows no names, and offer columns that do not identify "
                "anyone (birthdate, gender, city) or counts.")
    return ("Say that in these terms (the switch, not a level, and who can switch it on where), and "
            "offer columns that do not identify anyone (birthdate, gender, city) or counts.")


def _require_columns_viewable(ident, concepts: list) -> None:
    """An identity that may not view subject details gets no column that identifies a
    person, in a list, in Results or in a report: refused outright, as Chiron's own
    patient-detail page is for that identity, rather than shown and left to the model."""
    if ident.can_view_subject_details:
        return
    hidden = [c for c in concepts if _identifies_person(c)]
    if hidden:
        names = ", ".join(str(getattr(c, "name", None) or str(c.permanent_id).split("__")[-1]) for c in hidden)
        raise AccessError(
            f"{names}: these identify people, and {_names_off(ident)} "
            + ("So they cannot be" if _group_names_off() else "Until then they cannot be")
            + " listed, put in Results or saved in a report. " + _names_how_to_say())


def _require_concept_viewable(ident, oConcept, how: str) -> None:
    """An identity that may not view subject details may not list, describe, break down
    by or filter on a concept that identifies a person either: its values are a list of
    people, and a filter on it turns any count into "does this person have asthma"."""
    if ident.can_view_subject_details or not _identifies_person(oConcept):
        return
    name = str(getattr(oConcept, "name", None) or str(oConcept.permanent_id).split("__")[-1])
    raise AccessError(
        f"{name} identifies people, and {_names_off(ident)} "
        + (f"So it cannot be {how}. " if _group_names_off() else f"Until then it cannot be {how}. ")
        + _names_how_to_say())


def _cohort_concept_ids(cohort_def) -> list[str]:
    """Every concept_id a cohort_def names, at any depth."""
    found: list[str] = []

    def walk(node):
        if isinstance(node, dict):
            cid = node.get("concept_id")
            if isinstance(cid, str) and cid:
                found.append(cid)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk(cohort_def)
    return list(dict.fromkeys(found))


def _require_cohort_viewable(ident, cohort_def) -> None:
    """No filter on a concept that identifies a person, for an identity without details,
    wherever the cohort_def came from: a tool, a saved report, or written by hand."""
    if ident.can_view_subject_details:
        return
    from chiron import models

    for cid in _cohort_concept_ids(cohort_def):
        oConcept = models.Concept.objects.filter(permanent_id=cid, collection__dataset=ident.dataset).first()
        if oConcept is not None:
            _require_concept_viewable(ident, oConcept, "filtered on")


def _withheld_columns(ident, cu, table_def: dict) -> tuple[dict, list[str]]:
    """A table_def without the columns that identify a person, for an identity without
    details, and the names withheld. Chiron's own pages let such an account add a name
    column when the dictionary marks no has_phi on it; it is still not shown here."""
    if ident.can_view_subject_details:
        return table_def, []
    from chiron import models

    td = copy.deepcopy(table_def or {})
    withheld: list[str] = []
    for entry in list(td.get("fields") or []):
        oConcept = models.Concept.objects.filter(
            permanent_id=entry.get("concept_id"), collection__dataset=ident.dataset).first()
        if oConcept is not None and _identifies_person(oConcept):
            td = _apply_td(cu, td, {"type": "delete_entry", "entry_id": entry["entry_id"]})
            withheld.append(str(getattr(oConcept, "name", None) or entry.get("concept_id")))
    return td, withheld


def _table_def_from_columns(ident, cohort_def: list, columns: list[dict]) -> dict:
    """Turn a plain column list into a real table_def via Chiron's own transformations."""
    cu = identity.checked_chironuser(ident)
    columns = _column_specs(columns)
    concepts = [_column_concept(ident, col["concept_id"]) for col in columns]
    _require_columns_viewable(ident, concepts)
    table_def: dict = {}
    for col, oConcept in zip(columns, concepts):
        table_def = _apply_td(cu, table_def, _column_transformation(cu, oConcept, col, ident))
    return table_def


def _column_name(entry: dict) -> str:
    """A column's label: its alias, else the variable's name, with its collection when that
    is not the patient record ("medication description" and "condition description" are
    both just "description" in Chiron)."""
    from chiron import models

    if entry.get("alias"):
        return entry["alias"]
    oConcept = models.Concept.objects.filter(
        permanent_id=entry.get("concept_id")).select_related("collection").first()
    if not oConcept:
        return entry.get("concept_id")
    coll = oConcept.collection
    if coll.is_root_collection:
        return oConcept.name
    return f"{coll.permanent_id.split('__')[-1]} {oConcept.name}"


def _describe_columns(table_def: dict) -> tuple[list[dict], list[dict]]:
    """The columns and sort of a table_def, in the terms the tools take."""
    columns = [{
        "entry_id": f.get("entry_id"),
        "concept_id": f.get("concept_id"),
        "name": _column_name(f),
        "aggregation": f.get("aggregation_method") if f.get("aggregate") else "stack",
        "settings": f.get("aggregation_settings") or {},
    } for f in (table_def or {}).get("fields") or []]
    by_id = {c["entry_id"]: c["name"] for c in columns}
    sort = [{"column": by_id.get(s.get("entry_id"), s.get("entry_id")),
             "entry_id": s.get("entry_id"),
             "direction": "desc" if s.get("direction") == -1 else "asc"}
            for s in (table_def or {}).get("sort") or []]
    return columns, sort


def _find_entry(table_def: dict, ref: str) -> dict:
    """A column by entry_id or concept_id (or its name), refusing anything ambiguous."""
    fields = (table_def or {}).get("fields") or []
    want = str(ref).strip().lower()
    hits = [f for f in fields if f.get("entry_id") == ref] \
        or [f for f in fields if f.get("concept_id") == ref] \
        or [f for f in fields if _column_name(f).lower() == want] \
        or [f for f in fields if _column_name(f).lower().split(" ", 1)[-1] == want] \
        or [f for f in fields if " " in _column_name(f) and _column_name(f).lower().split(" ", 1)[0] == want]
    if not hits:
        names = ", ".join(f"{_column_name(f)} ({f.get('entry_id')})" for f in fields) or "none"
        raise AccessError(f"There is no column {ref!r}. The columns are: {names}.")
    if len(hits) > 1:
        raise AccessError(f"{ref!r} matches {len(hits)} columns; pass one entry_id: "
                          + ", ".join(f.get("entry_id") for f in hits))
    return hits[0]


def _edit_columns(ident, table_def: dict, add=None, remove=None, aggregation=None,
                  order=None, sort=None) -> tuple[dict, list[str]]:
    """Apply column changes to a table_def, the same transformations the UI applies.

    add: column specs. remove: columns (entry_id, concept_id or name).
    aggregation: [{"column", "aggregation", "settings"?}]. order: columns, first first;
    the rest keep their order after them. sort: [{"column", "direction": asc|desc}],
    replacing the current sort ([] clears it).
    """
    cu = identity.checked_chironuser(ident)
    td = copy.deepcopy(table_def or {})
    td.setdefault("fields", [])
    changed: list[str] = []
    for ref in remove or []:
        entry = _find_entry(td, ref)
        td = _apply_td(cu, td, {"type": "delete_entry", "entry_id": entry["entry_id"]})
        changed.append(f"removed {_column_name(entry)}")
    for col in _column_specs(add or []):
        oConcept = _column_concept(ident, col["concept_id"])
        _require_columns_viewable(ident, [oConcept])
        td = _apply_td(cu, td, _column_transformation(cu, oConcept, col, ident))
        changed.append(f"added {oConcept.name}")
    for change in aggregation or []:
        if not isinstance(change, dict) or not change.get("column"):
            raise AccessError('Each set_aggregation item is {"column": <a column of this table>, "aggregation": ..., '
                              '"settings"?: {...}}.')
        entry = _find_entry(td, change.get("column", ""))
        oConcept = _concept(ident, entry["concept_id"])
        spec = {"concept_id": entry["concept_id"], "aggregation": change.get("aggregation"),
                "settings": change.get("settings"), "alias": entry.get("alias")}
        if _aggregation_id(spec) is None:
            raise AccessError("Each aggregation change needs an \"aggregation\".")
        transformation = _column_transformation(cu, oConcept, spec, ident)
        transformation["entry_id"] = entry["entry_id"]
        td = _apply_td(cu, td, transformation)
        changed.append(f"{_column_name(entry)} shown as {_aggregation_id(spec)}")
    if order:
        first = [_find_entry(td, ref)["entry_id"] for ref in order]
        rest = [f["entry_id"] for f in td["fields"] if f["entry_id"] not in first]
        td = _apply_td(cu, td, {"type": "resort_columns", "entry_ids": first + rest})
        changed.append("column order")
    if sort is not None:
        td = _apply_td(cu, td, {"type": "clear_sort_entries"})
        for item in sort:
            entry = _find_entry(td, item.get("column", ""))
            td = _apply_td(cu, td, {"type": "add_sort_entry", "entry_id": entry["entry_id"]})
            if str(item.get("direction", "asc")).lower().startswith("desc"):
                # Chiron reverses a column's sort when it is added a second time.
                td = _apply_td(cu, td, {"type": "add_sort_entry", "entry_id": entry["entry_id"]})
        changed.append("sort")
    return td, changed


def _plain_filters(ident, cohort_def: list) -> str:
    """Chiron's description of the filters, without its HTML."""
    import re as _re

    if not cohort_def:
        return "no filters: the whole dataset"
    text = _re.sub(r"<[^>]+>", " ", str(cohort_describe(ident, cohort_def)))
    return " ".join(text.split())


def _preview(cu, cohort_def: list, table_def: dict, rows: int = 5) -> dict:
    """The first rows of a table, with Chiron's own row and patient counts."""
    from chiron import query_definition as qdef
    from chiron.api.utils.export import get_paginated_preview

    if not (table_def or {}).get("fields"):
        return {"header": [], "rows": [], "record_count": 0, "subject_count": None}
    response = get_paginated_preview(
        cohort_def, table_def, cu,
        {"page": 1, "records_per_page": max(1, min(int(rows), 50)), "output_type": "json"},
    )
    if response.get("preview_failed"):
        raise AccessError(f"Chiron could not run this table: {response.get('errors')}")
    table = qdef.Table(cu, cohort_def, table_def)
    return {
        "header": _header_from(table),
        "rows": response.get("data"),
        "record_count": response.get("record_count"),
        "subject_count": response.get("subject_count"),
    }


def _header_from(table) -> list[str]:
    """Build the header the way Chiron does, skipping errored fields.

    Mirrors chiron/api/utils/export.py:152-159.  Fields flagged has_errors are
    omitted from the header AND from the rows, so a naive header would be wider
    than the data.
    """
    names = []
    for entry in table.extended_table_def.get("fields", []):
        if not entry.get("has_errors", False):
            names.append(entry.get("alias") or entry["label"])
    return names


def cohort_describe(ident, cohort_def: list):
    """Chiron's own plain-English rendering of a cohort definition."""
    from chiron.query_definition import cohort_def_functions as cdfuncs

    try:
        cd_info = cdfuncs.clean_cohort_def(
            cohort_def, identity.checked_chironuser(ident), include_metadata=True
        )
        return cdfuncs.describe_cohort_def(cd_info["extended_cohort_def"])
    except Exception:  # noqa: BLE001
        return None


# --- orientation -------------------------------------------------------------


@mcp.tool()
def chiron_datasets(dataset_id: str | None = None) -> dict:
    """List the Chiron datasets this identity can actually use, or describe one.

    Datasets the bound identity has no ChironUser on are reported as refused rather
    than silently provisioned. Start here.
    """
    from chiron import models

    try:
        out = []
        for oDataset in models.Dataset.objects.all().order_by("unique_id"):
            if dataset_id and oDataset.unique_id != dataset_id:
                continue
            row: dict[str, Any] = {
                "dataset_id": oDataset.unique_id,
                "name": oDataset.display_name,
                "description": oDataset.description,
            }
            try:
                ident = identity.resolve(oDataset.unique_id)
            except AccessError as exc:
                row["accessible"] = False
                row["reason"] = str(exc)
                out.append(row)
                continue
            from chiron_mcp import query as Q

            row.update(
                accessible=True,
                last_loaded=(Q.last_load(oDataset.unique_id) or {}).get("date"),
                access_level=ident.access_level,
                raw_access_level=ident.row_access_level,
                can_view_workspace=ident.can_view_workspace,
                can_view_subject_details=ident.can_view_subject_details,
                subject_level_data=ident.access_level in ("phi", "deid"),
            )
            out.append(row)
        if dataset_id and not out:
            return _err(AccessError(f"No dataset {dataset_id!r}."))
        return {"identity": identity.bound_username(),
                "access_ceiling": CONFIG.max_access_level, "datasets": out}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def chiron_find_concepts(
    dataset_id: str,
    search: str | None = None,
    collection: str | None = None,
    limit: int = 50,
) -> dict:
    """Find concepts (queryable variables) in a dataset.

    `search` matches the concept's name and description. Only concepts this identity
    is permitted to use in a cohort definition are returned.
    """
    from django.db.models import Q

    from chiron import models

    try:
        ident = identity.resolve(dataset_id)
        identity.require_workspace(ident)
        cu = identity.checked_chironuser(ident)

        qs = models.Concept.objects.filter(
            collection__dataset=ident.dataset, published=True
        ).select_related("collection")
        if collection:
            qs = qs.filter(collection__permanent_id=collection)
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(description__icontains=search))

        out = []
        for oConcept in qs.order_by("collection__permanent_id", "name"):
            can_use, reason = oConcept.user_can_use_concept_in_cohort_def(cu)
            if not can_use:
                continue
            out.append(
                {
                    "concept_id": oConcept.permanent_id,
                    "name": oConcept.name,
                    "collection": oConcept.collection.permanent_id,
                    "description": oConcept.description,
                    "has_phi": oConcept.has_phi,
                    "multivalue": oConcept.multivalue,
                }
            )
            if len(out) >= limit:
                break
        return {
            "dataset_id": dataset_id,
            "count": len(out),
            "concepts": out,
            "note": (
                "multivalue concepts live in their own lookup table joined one-to-many, so a "
                "filter matches a subject if ANY of their values match."
            ),
        }
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def chiron_describe_concept(
    dataset_id: str,
    concept_id: str,
    cohort_def: list | None = None,
    prefilter_value: str | None = None,
    include_statistics: bool = True,
) -> dict:
    """Describe one concept, including THE EXACT FIELD NAMES needed to filter on it.

    Chiron publishes no machine-readable schema for filter inputs, so the `filter_input`
    block here is the authoritative answer to "what arguments does chiron_edit_cohort
    take for this concept?". Call this before building any filter.
    """
    try:
        ident = identity.resolve(dataset_id)
        identity.require_workspace(ident)
        cu = identity.checked_chironuser(ident)
        oConcept = _concept(ident, concept_id)
        _require_concept_viewable(ident, oConcept, "described, listed or filtered on")

        can_use, reason = oConcept.user_can_use_concept_in_cohort_def(cu)
        processor = oConcept.get_cohort_def_processor(cu, prefilter_value)
        if processor is None:
            raise AccessError(
                f"No cohort_def processor available for {concept_id!r} as this identity: {reason}"
            )

        out: dict[str, Any] = {
            "concept_id": oConcept.permanent_id,
            "name": oConcept.name,
            "description": oConcept.description,
            "collection": oConcept.collection.permanent_id,
            "has_phi": oConcept.has_phi,
            "multivalue": oConcept.multivalue,
            "can_use_in_cohort_def": can_use,
            "reason": reason,
            "filter_input": filters.describe(processor),
        }

        if include_statistics:
            identity.require_subject_level(ident)
            try:
                out["statistics"] = processor.get_statistics(cohort_def or [])
            except Exception as exc:  # noqa: BLE001
                out["statistics_error"] = str(exc)
        return out
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def chiron_concept_values(
    dataset_id: str,
    concept_id: str,
    cohort_def: list | None = None,
    limit: int = 100,
) -> dict:
    """List the distinct values of a concept with subject counts.

    The direct answer to "what can I filter this field on?".
    """
    from chiron.query_engine import get_stattool

    try:
        ident = identity.resolve(dataset_id)
        identity.require_workspace(ident)
        # StatTool performs NO permission check of its own -- verified by grep across
        # stattool.py and abstract_stattool.py -- so the gate has to happen here.
        identity.require_subject_level(ident)
        cu = identity.checked_chironuser(ident)
        oConcept = _concept(ident, concept_id)
        _require_concept_viewable(ident, oConcept, "listed")

        can_use, reason = oConcept.user_can_use_concept_in_cohort_def(cu)
        if not can_use:
            raise AccessError(f"Not permitted to use {concept_id!r}: {reason}")

        stats = get_stattool(chironuser=cu, cohort_def=cohort_def or [], concept=oConcept)
        values = stats.get_unique_values_with_counts(sort_by="count")
        if limit:
            values = values[:limit]
        return {"concept_id": concept_id, "values": values}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


# --- cohort building ---------------------------------------------------------


@mcp.tool()
def chiron_edit_cohort(
    dataset_id: str,
    cohort_def: list,
    transformation: dict,
) -> dict:
    """Apply one transformation to a cohort definition and return the new one.

    Purely functional: nothing is saved, and the caller's Chiron workspace is untouched.
    Pass the cohort_def you are holding (use [] to start).

    `transformation` must carry a "type". Common types: add_entry, delete_entry,
    add_criteria_set, change_to_boolean_or, change_to_boolean_and, clear_all,
    create_event_rule, modify_event_rule, delete_event_rule.

    For "add_entry" also pass "concept_id" plus that concept's filter fields --
    get them from chiron_describe_concept's `filter_input`. Field names are HTML form
    names such as cd_numeric_min / selected_categories / chiron_text_field_selection,
    NOT cohort_def keys. Limits (cd_numeric_min, cd_numeric_max) are inclusive.

    A new filter goes into the FIRST group (criteria set) of its table, so two filters on
    one table describe one record. For two different records of one table, add a group
    (add_criteria_set), add the filter, then move it into the new group with
    sort_cd_entries. "At least N" records: add_criteria_set_count_rule with rule_operator
    'at least' | 'at most' | 'exactly'. A field no transformation reads is refused,
    rather than silently ignored.
    """
    from chiron.api.utils import cohort_def as cd_utils
    from chiron.query_definition import cohort_def_functions as cdfuncs

    try:
        ident = identity.resolve(dataset_id)
        identity.require_workspace(ident)
        identity.require_subject_level(ident)
        cu = identity.checked_chironuser(ident)

        ttype = (transformation or {}).get("type") if isinstance(transformation, dict) else None
        lookup = cd_utils.transformation_function_lookup
        if ttype not in lookup:
            raise AccessError(
                f"Unknown transformation type {ttype!r}. Available: {sorted(lookup)}"
            )
        transformation, notes = check_transformation(transformation)
        _require_cohort_viewable(ident, cohort_def or [])
        cid = transformation.get("concept_id")
        if isinstance(cid, str) and cid:
            try:
                oConcept = _concept(ident, cid)
            except AccessError:
                oConcept = None  # an unknown id: Chiron's own error below says so
            if oConcept is not None:
                _require_concept_viewable(ident, oConcept, "filtered on")

        # Chiron's transformations are not all pure: apply_transformation_add_entry
        # mutates the list it is handed (unlike create_event_rule, which deepcopies).
        # This tool promises to be functional, and a caller branching two cohorts from
        # one base would otherwise silently corrupt the base, so copy before applying.
        result = lookup[ttype](cu, copy.deepcopy(cohort_def or []), transformation)
        successful = result.get("transformation_successful", False)

        if not successful:
            # Deliberately do NOT return a `cohort_def` key on failure. Chiron hands back
            # the unchanged definition, and an unchanged (often empty) definition matches
            # EVERY subject -- so a caller that chained it would silently query the whole
            # dataset instead of seeing an error.
            out = {
                "successful": False,
                "unchanged_cohort_def": result.get("cohort_def", cohort_def or []),
                "errors": result.get("transformation_errors"),
                "warnings": result.get("transformation_warnings"),
            }
            out["hint"] = (
                "If this failed with 'Entry X not found' on a text or ontology filter, the "
                "term is absent from this dataset. Pass ignore_warnings=true in the "
                "transformation to accept it anyway. If it said 'Please select at least "
                "one value', you used the wrong field name -- call chiron_describe_concept "
                "and use the exact names in its filter_input block. DO NOT reuse "
                "unchanged_cohort_def as if the filter had applied."
            )
            if any("minimum or maximum" in str(e) for e in out["errors"] or []):
                out["hint"] = HAS_VALUE_HINT + " " + out["hint"]
            return out

        # Copy the result too, not just the input: unpatched Chiron hands back filter
        # entries that share one dict across calls (a mutable default argument in
        # CohortDefProcessor._generate_cd_entry_template), so without this a second
        # cohort built in the same process rewrites the first one the caller is holding.
        out = {
            "successful": True,
            "cohort_def": copy.deepcopy(result.get("cohort_def", cohort_def or [])),
        }
        if result.get("entry_id"):
            out["entry_id"] = result["entry_id"]
        if notes:
            out["notes"] = notes
        try:
            cd_info = cdfuncs.clean_cohort_def(out["cohort_def"], cu, include_metadata=True)
            out["describe"] = cdfuncs.describe_cohort_def(cd_info["extended_cohort_def"])
            out["validation_errors"] = cd_info["errors"]
            out["validation_warnings"] = cd_info["warnings"]
        except Exception as exc:  # noqa: BLE001
            out["describe_error"] = str(exc)
        return out
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def chiron_query(
    dataset: str,
    where: list[dict] | None = None,
    match: str = "all",
    start_from: str | None = None,
    show: dict | None = None,
    label: str | None = None,
) -> dict:
    """Answer a question about patients in one call: describe it in plain terms and Chiron
    MCP builds the query, checks it and counts with Chiron's engine. Use this first.

    dataset: its name as the user says it ("Synthea 100k", "Synthea 300"). An unknown name
        is refused: then say that dataset is not available, never answer from another.
    where: the conditions, all of which must hold (match="any": at least one; across
        different variables that gives the count, a breakdown, records, per_patient,
        time_between or over_time, not a list). Each is
        one object; plain words are fine, every spelling of a value is found for you:
          {"condition": "asthma"}                      has asthma (any record)
          {"condition": "COPD", "never": true}         has never had COPD
          {"medication": "metformin"}                  ever prescribed metformin
          {"procedure": "throat culture", "at_least": 5}
          {"visit": "emergency", "at_least": 3}        3 or more ER visits
          {"visit": "urgent care", "exactly": 1}       also at_most, more_than, fewer_than
          {"condition": "any", "at_least": 3}          3 or more diagnoses of any kind (records:
                                                       the same one recorded twice counts twice)
          {"visit": "any", "never": true}              no visits at all
          {"lab": "HbA1c", "op": ">=", "value": 6.5}   one result of 6.5 or more
          {"lab": "TSH", "op": ">", "value": 4.5}      ">" means strictly above
          {"lab": "total cholesterol", "between": [200, 239]}
          {"condition": "hypothyroidism", "year_between": [2010, 2015]}   diagnosed then
          {"visit": "emergency", "year": 2019}         a visit in 2019
          {"medication": "atorvastatin", "before": "2010-01-01"}           started before
          {"visit": "self-pay", "with": [{"field": "cost", "op": ">", "value": 1000}]}
                                                       payer and cost on the SAME visit
          {"field": "gender", "is": "female"}          also "is": ["a", "b"], "is_not"
          {"field": "income", "op": ">", "value": 150000}
          {"field": "death date", "has_value": true}   has died
          {"field": "death date", "year": 2020}        died in 2020
          {"field": "birthdate", "before": "1945-01-01"}
          {"field": "county", "is": "Hamilton"}
          {"medication": "metformin", "within": {"days_after": 90, "of": {"condition": "type 2 diabetes"}}}
                                                       started within 90 days after that diagnosis
          {"visit": "emergency", "within": {"days_before": 30, "of": {"procedure": "colonoscopy"}}}
                                                       also both, or "days" for either side, and
                                                       "from": "end" to count from the other
                                                       record's end date (a discharge)
        Two conditions on the same kind of record are two different records ("asthma" and
        "COPD"; an HbA1c >= 6.5 and, separately, one < 5.7): just list both. Timing between
        two records ("within") needs event dates on both tables; where the dataset has
        none, it is refused and says so.
    start_from: a group from an earlier answer ("g1") to narrow down, for follow-ups such
        as "how many of them...". Every reply names its group. Or a saved report:
        "report:<name>" or "report:latest". Or "results": the query open in the user's
        Results tab now (a report saved from it without columns keeps the tab's own).
    show: what to return besides the count (default: just the count), one kind per call:
          {"breakdown": ["gender", "ethnicity"]}      patients per group (one or two)
          {"breakdown": ["age", "gender"], "age_groups": [18, 65]}
                                                      age groups (10-year groups by default;
                                                      [18, 65] is under 18, 18 to 64, 65 and
                                                      over; or ["0-17", "18-64", "65+"]), today
                                                      or at death; {"field": "age", "as_of":
                                                      "2020-12-31"} on a day, "as_of": "death";
                                                      {"field": "income", "groups": [50000]}
          {"top": 5, "of": "condition"}              most common conditions/medications
                                                      of these patients, over all their
                                                      records of that kind. A field of the
                                                      very records `where` picks (the reason
                                                      of those emergency visits) counts those
                                                      records only; "which_records": "all" or
                                                      "matching" says which (records_counted
                                                      in the reply tells)
          {"list": ["birthdate", "death date", "city"], "limit": 10}   patient rows
          {"range": {"lab": "HbA1c"}}                 lowest and highest recorded value
          {"values": "lab"}                           the labs recorded (also "units",
                                                      "visit type", "condition", ...)
          {"records": {"of": {"lab": "HbA1c"}}}        one row per record of these patients,
                                                      dated: a lab's date, value and units
                                                      together; also "visit", "condition",
                                                      "medication", "procedure", a name or
                                                      a value/date range in "of";
                                                      "latest": N / "earliest": N per
                                                      patient; "fields": [...] or "all";
                                                      "limit" (200, at most 500). For values
                                                      over time, timelines, latest results.
                                                      One patient or a small group only.
                                                      "fields": [..., "age"] adds the
                                                      patient's age at each record.
          {"per_patient": {"of": {"lab": "Systolic Blood Pressure"}, "n": 5}}
                                                      patients ranked by how many such
                                                      records each has ("which patient has
                                                      the most"); "stat": "sum", "average",
                                                      "min", "max" of "field" ("total claim
                                                      cost", "value"); "order": "asc" for
                                                      the fewest; "by": "year" for counts
                                                      per patient and year (small groups).
          {"time_between": {"from": {"condition": "asthma"}, "to": {"medication": "albuterol"}}}
                                                      per patient, the time from the first
                                                      'from' record to the first 'to' record
                                                      on or after it, and its spread;
                                                      "from": "birth" (an age at an event),
                                                      "to": "death"; "which": "last";
                                                      "unit": "days", "months", "years".
          {"over_time": {"of": {"condition": "asthma"}, "first": true}}
                                                      patients (and records) per year, or
                                                      "by": "month"; "first": true counts
                                                      each patient once (new cases).
          {"results": {"columns": [...], "sort": [...]}}   put them in the Results tab
          {"report": {"name": "X", "columns": [...]}}      save them as a report
          {"report": {"name": "X"}} with start_from="results"   save the Results tab as it
                                                      is: its filters, columns and sort
          {"report": {"name": "X", "update": true}}         change that report's filters
          {"query_builder": true}                     load them into the query builder
    label: a short name for this group, for later follow-ups.

    Returns count (distinct patients), what_was_counted (Chiron's own words), matched (the
    values and spellings used), group, and the cohort_def for chiron_update_results,
    chiron_open_in_ui or a report. It refuses, with the reason, anything it cannot express.
    """
    from chiron_mcp import query

    def once() -> dict:
        try:
            return query.run(dataset, where, match, start_from, show, label)
        except Exception as exc:  # noqa: BLE001
            return _err(exc)

    return _again_without_parallel_workers(once, lambda: query.may_repeat(dataset, show))


@mcp.tool()
def chiron_run_code(
    dataset: str,
    language: str,
    code: str,
    tables: list | None = None,
    where: list[dict] | None = None,
    match: str = "all",
    start_from: str | None = None,
) -> dict:
    """Run Python or R on this person's own data, in a locked box: statistical tests
    (chi-square, t-test, regression, odds ratios, survival curves), exact percentages and
    rates, clustering, charts chiron_query cannot give (interactive ones too), and heavy
    per-patient work. Use chiron_query for counts, breakdowns, top lists and records; use
    this when the question needs a test, a model, a custom chart or work across every
    patient's records.

    dataset: as in chiron_query.
    language: "python" (pandas, numpy, scipy, statsmodels, scikit-learn, lifelines,
        matplotlib, seaborn, plotly) or "r" (survival, ggplot2, plotly, htmlwidgets, dplyr,
        tidyr, broom, readr, jsonlite).
    code: the whole program. The data is in the folder in/ (the CSV files of `tables`, and
        in/tables.json describing them). Save charts and files in the current folder. Every
        chart interactive, one HTML file each: Python fig.write_html("name.html",
        include_plotlyjs=False) with plotly; R htmlwidgets::saveWidget(p, "name.html",
        selfcontained = TRUE) with plot_ly or ggplotly. The page draws the chart itself from
        the plotly figure in that file (its traces and layout), so only the figure counts: a
        page or script of your own is not shown, and links, pictures from web addresses and
        maps are left out (show places as bars). No fixed width: the page fits it. A PNG only
        when a static picture is asked for; CSV for a table. Print the figures the answer
        needs. There is no network, so nothing can be downloaded or installed. Limits: 60
        seconds, 768 MB, 1 CPU.
    tables: the data to load, each a CSV file in in/ named after its "of" exactly as you
        write it ("condition" is in/condition.csv, "patients" in/patients.csv, {"lab": "HbA1c"}
        in/lab.csv) or after its "name", each with a 'patient' column, a number of this run
        that joins the tables (not a real id):
          {"of": "patients", "fields": ["gender", "age", "died", "income"]}
                                    one row per patient; every field this account may see
                                    when none are named. "age" is worked out for each patient
                                    (whole years today, or at death), "died" is 1 or 0
          {"of": "condition"}      every condition record of these patients (date, name)
          {"of": {"lab": "HbA1c"}, "fields": ["date", "value", "age"]}
                                    records as in chiron_query's show.records ("age" is the
                                    patient's age at each record); "latest": 1 per patient
          {"of": {"medication": "any"}, "name": "meds.csv"}
        Default: the patients' own fields. Fields that identify people (names, ids,
        addresses, postcodes, and any the dictionary marks as PHI, such as a birth date) are
        never given: use "age" instead of a birth date.
        A name or coded value recorded in several spellings ("Asthma", "ASTHMA", "Asthm"; "F",
        "f") comes in one, the most common, as chiron_query counts it: match a name exactly
        as the table has it (look at the values first). "as_recorded": true on a table keeps
        the recorded spellings, for a question about the spellings themselves.
    where, match, start_from: which patients, as in chiron_query; all of them by default.

    Returns printed (what the code printed), errors, problem (a time, memory or box problem),
    files (what it made; the page shows them under the answer), patients (how many match
    `where`) and data (each file's rows and columns, and patients: how many of them have rows
    in it; empty: the rows with no value in a column, which fall out of a
    groupby or a comparison, so say how many when it matters; spellings_merged: the names
    given in one spelling).
    """
    from chiron_mcp import coderun

    try:
        return coderun.run(dataset, language, code, tables, where, match, start_from)
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def chiron_event_rule_options(dataset_id: str, cohort_def: list, entry_id: str) -> dict:
    """List the event-rule (date/age restriction) options available for one criteria set.

    Event rules are how you say "diagnosed between 2015 and 2020" or "before age 5".
    Which options apply depends on the collection's date concepts, so ask here rather
    than guessing, then pass the option_id as `type` plus its fields to
    chiron_edit_cohort with transformation type create_event_rule.

    `entry_id` is the criteria-set entry_id returned by chiron_edit_cohort.
    """
    from chiron.query_definition.event_options import EventOptionCollection

    try:
        ident = identity.resolve(dataset_id)
        identity.require_workspace(ident)
        identity.require_subject_level(ident)
        cu = identity.checked_chironuser(ident)

        collection = EventOptionCollection(cu, cohort_def or [], entry_id)
        options = []
        for opt in collection.options:
            options.append(
                {
                    "option_id": opt.get_unique_name(),
                    "title": opt.get_option_title(),
                    "fields": list(getattr(opt, "fields", None) or []),
                }
            )
        return {
            "entry_id": entry_id,
            "options": options,
            "usage": (
                "Two steps. 1) create a blank rule: transformation={'type': "
                "'create_event_rule', 'entry_id': <entry_id>}. 2) set it: "
                "transformation={'type': 'modify_event_rule', 'entry_id': <entry_id>, "
                "'option_type': <option_id>, ...that option's fields}. Note the key is "
                "option_type, and date_min/date_max take YEARS for the date_range option."
            ),
        }
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def chiron_count_cohort(dataset_id: str, cohort_def: list) -> dict:
    """Count the distinct subjects matching a cohort definition.

    The cheapest way to check a cohort is the right size before pulling rows.
    Refuses to run a definition that has errors.
    """
    from chiron.query_engine import get_querytool

    try:
        ident = identity.resolve(dataset_id)
        identity.require_workspace(ident)
        identity.require_subject_level(ident)
        cu = identity.checked_chironuser(ident)
        cohort = _validated_cohort(ident, cohort_def)
        count = get_querytool(cu, cohort.cohort_def).get_cohort_count()
        out = {
            "dataset_id": dataset_id,
            "subject_count": int(count),
            "warnings": cohort.warnings,
            "is_whole_dataset": not cohort.cohort_def,
        }
        if not cohort.cohort_def:
            out["note"] = "No filters: this is every patient in the dataset."
        return out
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


# --- running -----------------------------------------------------------------


@mcp.tool()
def chiron_run_table(
    dataset_id: str,
    cohort_def: list,
    columns: list[dict],
    page: int = 1,
    records_per_page: int = 10,
) -> dict:
    """Run a cohort and return one page of rows.

    `columns` is a list of {concept_id, aggregate?, aggregation_method?, alias?} --
    you never author table_def JSON. Use chiron_count_cohort first to check size.
    """
    from chiron import query_definition as qdef
    from chiron.api.utils.export import get_paginated_preview

    try:
        ident = identity.resolve(dataset_id)
        identity.require_workspace(ident)
        identity.require_subject_level(ident)
        cu = identity.checked_chironuser(ident)
        cohort = _validated_cohort(ident, cohort_def)

        table_def = _table_def_from_columns(ident, cohort.cohort_def, columns)
        response = get_paginated_preview(
            cohort.cohort_def,
            table_def,
            cu,
            {"page": page, "records_per_page": records_per_page, "output_type": "json"},
        )
        if response.get("preview_failed"):
            return {"error": "Preview failed.", "errors": response.get("errors")}

        table = qdef.Table(cu, cohort.cohort_def, table_def)
        return {
            "header": _header_from(table),
            "records": response.get("data"),
            "record_count": response.get("record_count"),
            "subject_count": response.get("subject_count"),
            "paginator": response.get("paginator"),
            "warnings": response.get("warnings"),
            "table_def": table_def,
        }
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def chiron_export_table(
    dataset_id: str,
    cohort_def: list,
    columns: list[dict],
    acknowledged_record_count: int,
) -> dict:
    """Return the COMPLETE unpaginated result set for a cohort.

    Chiron applies no LIMIT anywhere in this path, so you must first call
    chiron_run_table (or chiron_count_cohort) and pass the record count you saw as
    `acknowledged_record_count`. Output is capped at CHIRON_MCP_MAX_EXPORT_ROWS and
    flagged `truncated` if the cap is hit.
    """
    from chiron.api.utils.export import generate_cohort_json

    try:
        ident = identity.resolve(dataset_id)
        identity.require_workspace(ident)
        identity.require_subject_level(ident)
        cu = identity.checked_chironuser(ident)
        cohort = _validated_cohort(ident, cohort_def)

        if acknowledged_record_count <= 0:
            raise AccessError(
                "Pass acknowledged_record_count from a prior chiron_run_table or "
                "chiron_count_cohort call. This export is otherwise unbounded."
            )

        table_def = _table_def_from_columns(ident, cohort.cohort_def, columns)
        result = generate_cohort_json(cohort.cohort_def, table_def, cu, "json")
        records = result.get("records") or []
        truncated = False
        if isinstance(records, list) and len(records) > CONFIG.max_export_rows:
            records = records[: CONFIG.max_export_rows]
            truncated = True
        return {
            "header": result.get("header"),
            "records": records,
            "row_count": len(records) if isinstance(records, list) else None,
            "truncated": truncated,
            "cap": CONFIG.max_export_rows,
        }
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def chiron_crosstab(
    dataset_id: str,
    cohort_def: list,
    rows: list[str],
    cols: list[str],
) -> dict:
    """Cross-tabulate a cohort: subject counts broken down by row and column concepts.

    The aggregate-safe path -- this is the only analysis surface Chiron applies
    small-count masking to, so it is available to aggregate-level identities.
    """
    from chiron import models
    from chiron.api.utils import analysis_def as ad_utils
    from chiron.query_definition import Analysis
    from chiron.query_engine import get_querytool

    try:
        ident = identity.resolve(dataset_id)
        identity.require_workspace(ident)
        identity.require_analysis_view()
        cu = identity.checked_chironuser(ident)

        # run_analysis reads dataset.root_collection.event_id_field
        # (chiron/query_engine/abstract_querytool.py:155) and dereferences it without a
        # null check, so an unconfigured root collection would surface as AttributeError.
        root = ident.dataset.root_collection
        if root is None or root.event_id_field is None:
            raise AccessError(
                f"Dataset {dataset_id!r} cannot be cross-tabulated: its root collection "
                f"({getattr(root, 'permanent_id', 'unset')!r}) has no event_id_field "
                "configured in the data dictionary, which Chiron's analysis view requires. "
                "Use chiron_concept_values for single-variable counts instead."
            )

        cohort = _validated_cohort(ident, cohort_def)

        # Build through Chiron's own transformation so entries get the entry_id the
        # rest of the analysis pipeline requires (chiron/api/utils/analysis_def.py:26).
        analysis_def: dict = {}
        add = ad_utils.transformation_function_lookup["add_entry"]
        for role, concept_ids in (("rows", rows), ("cols", cols)):
            for concept_id in concept_ids:
                known = models.Concept.objects.filter(
                    permanent_id=concept_id, collection__dataset=ident.dataset).first()
                if known is not None:
                    _require_concept_viewable(ident, known, "cross-tabulated by")
                    # Chiron's add_entry dereferences the processor it is refused (a
                    # variable a permission group blocks, PHI, one kept out of aggregates)
                    can_use, reason = known.user_can_use_concept_in_table_def(cu)
                    if not can_use:
                        raise AccessError(f"Not permitted to use {concept_id!r}: {reason}")
                result = add(cu, analysis_def, {
                    "type": "add_entry", "concept_id": concept_id, "role": role,
                })
                if not result.get("transformation_successful"):
                    raise AccessError(
                        f"Could not add {concept_id!r} to {role}: "
                        f"{result.get('transformation_errors')}"
                    )
                analysis_def = result["analysis_def"]
        analysis = Analysis(cu, analysis_def)
        result = get_querytool(cu, cohort.cohort_def).run_analysis(analysis)
        return {
            "dataset_id": dataset_id,
            "analysis_def": analysis_def,
            "result": result,
            "note": (
                "For aggregate-level identities Chiron masks small counts by replacing any "
                "cell whose string value is 1-5 (CHIRON_AGG_SUBJECT_COUNT_MIN_LIMIT)."
            ),
        }
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


# --- breakdowns ---------------------------------------------------------------

# Processors whose values are discrete enough to group by.
_GROUPABLE = {
    "CohortDefCategory": "selected_categories",
    "CohortDefBoolean": "selected_categories",
    "CohortDefText": "chiron_text_field_selection",
    "CohortDefTextCustomSort": "chiron_text_field_selection",
}


def _add_filter(ident, cohort_def: list, oConcept, values: list[str], field: str) -> list:
    """Return cohort_def AND (concept in values), built with Chiron's own transformation.

    Both the input and the output are copied: Chiron's filter entries share one dict
    across calls unless patched (see the note in chiron_edit_cohort).
    """
    from chiron.api.utils import cohort_def as cd_utils

    transformation = {"type": "add_entry", "concept_id": oConcept.permanent_id}
    if field == "selected_categories":
        transformation["selected_categories"] = [str(v) for v in values]
    else:
        transformation["chiron_text_field_selection"] = "\n".join(str(v) for v in values)
        transformation["ignore_warnings"] = True
    result = cd_utils.transformation_function_lookup["add_entry"](
        identity.checked_chironuser(ident), copy.deepcopy(cohort_def or []), transformation
    )
    if not result.get("transformation_successful"):
        raise AccessError(
            f"Could not filter on {oConcept.permanent_id}: "
            f"{result.get('transformation_errors')}"
        )
    return copy.deepcopy(result["cohort_def"])


def _count(ident, cohort_def: list) -> int:
    from chiron.query_engine import get_querytool

    cohort = _validated_cohort(ident, cohort_def)
    return int(get_querytool(identity.checked_chironuser(ident), cohort.cohort_def)
               .get_cohort_count())


def _value_counts(ident, cohort_def: list, oConcept) -> dict:
    """{raw value: distinct patients} for one variable within a cohort."""
    from chiron.query_engine import get_stattool

    # Chiron picks a table's records by ANY of the cohort's groups on that table, so a
    # group with no filter (any record of the kind: "at least 3 conditions") would let
    # every record through beside a named one ("asthma"). The records the conditions
    # pick are then those of the named groups, for the cohort's own patients.
    coll = oConcept.collection.permanent_id
    sets = [s for s in cohort_def or [] if s.get("entry_type") == "criteria_set" and s.get("collection_id") == coll]
    if not oConcept.collection.is_root_collection and any(s.get("list") for s in sets) \
            and any(not s.get("list") for s in sets):
        return _value_counts_all(ident, cohort_def, oConcept, records=[s for s in sets if s.get("list")])
    _require_concept_viewable(ident, oConcept, "listed")
    rows = get_stattool(
        chironuser=identity.checked_chironuser(ident),
        cohort_def=copy.deepcopy(cohort_def or []),
        concept=oConcept,
    ).get_unique_values_with_counts(sort_by="count")
    out = {}
    for row in rows:
        value = row.get("category")
        if value is None or str(value).strip() == "":
            continue
        out[value] = int(row.get("uniquePatientCount") or 0)
    return out


def _value_counts_all(ident, cohort_def: list, oConcept, records: list | None = None) -> dict:
    """{raw value: distinct patients} for one variable over EVERY record of the cohort's
    patients, not only the records the cohort's own filters on that table pick.

    Chiron's count (_value_counts) reads a table the cohort filters on through those very
    filters, so "the most common conditions of women with obesity" came back as obesity
    alone, and "the medications of metformin users" as metformin alone (genoquery, 8 Dec).
    Here the patients are Chiron's, from its own builder (the cohort and the user's
    permissions), and their records are read with the same builder for an empty cohort, so
    the permission clause applies to them too. `records`: groups on the variable's table
    that the records must match instead (any one of them, as Chiron reads a table's groups)."""
    from sqlalchemy import distinct, func, select

    from chiron.query_definition import Cohort
    from chiron.query_engine.postgres.database import get_sql_alchemy_db_engine
    from chiron.query_engine.postgres.sql_alchemy_queries.query_builder import SqlAlchemyQueryBuilder

    _require_concept_viewable(ident, oConcept, "listed")
    cu = identity.checked_chironuser(ident)
    pb = SqlAlchemyQueryBuilder(cu, Cohort(cu, copy.deepcopy(cohort_def or [])))
    psubject = pb.query_info.get_sql_alchemy_table_for_subject()
    patients = pb.where_builder.modify_statement(
        pb.from_builder.modify_statement(select(psubject.c._id).distinct())).correlate(None)
    b = SqlAlchemyQueryBuilder(cu, Cohort(cu, copy.deepcopy(records or [])), target_collection=oConcept.collection)
    info = b.query_info
    column_table = info.get_sql_alchemy_table_for_concept(oConcept)
    collection_table = info.get_sql_alchemy_table_for_collection(oConcept.collection)
    subject = info.get_sql_alchemy_table_for_subject()
    column = b._get_column(column_table, oConcept)
    stmt = select(column, func.count(distinct(subject.c._subject_id)))
    stmt = b.from_builder.modify_statement(stmt)
    stmt = b.where_builder.modify_statement(stmt)
    if oConcept.multivalue and column_table not in info.get_core_lookup_tables()[oConcept.collection.permanent_id]:
        stmt = stmt.outerjoin(column_table, collection_table.c._id == column_table.c._collection_id)
    stmt = stmt.where(column.isnot(None), subject.c._id.in_(patients)).group_by(column)
    out = {}
    with get_sql_alchemy_db_engine(cu.dataset).connect() as conn:
        for value, n in conn.execute(stmt):
            if value is None or str(value).strip() == "":
                continue
            out[value] = int(n or 0)
    return out


def _value_pairs(ident, cohort_def: list, oConcept, every: bool):
    """(sid, v): each patient of the cohort with each value they have of one variable, as
    a subquery to join on (a breakdown by age beside a category). The same records as the
    breakdown counts: every record of the patients (every=True, as _value_counts_all), or
    the records the cohort's own groups on that table pick (as Chiron's count, which reads
    them through the cohort), groups with no filter aside (as _value_counts). Chiron's
    builder throughout, so the permission clause applies."""
    from sqlalchemy import select

    from chiron.query_definition import Cohort
    from chiron.query_engine.postgres.sql_alchemy_queries.query_builder import SqlAlchemyQueryBuilder

    _require_concept_viewable(ident, oConcept, "listed")
    cu = identity.checked_chironuser(ident)
    coll = oConcept.collection
    root = coll.is_root_collection
    sets = [s for s in cohort_def or [] if s.get("entry_type") == "criteria_set"
            and s.get("collection_id") == coll.permanent_id]
    if every:
        records = []
    elif not root and any(s.get("list") for s in sets) and any(not s.get("list") for s in sets):
        records = [s for s in sets if s.get("list")]
    else:
        records = cohort_def or []
    pb = SqlAlchemyQueryBuilder(cu, Cohort(cu, copy.deepcopy(cohort_def or [])))
    psubject = pb.query_info.get_sql_alchemy_table_for_subject()
    patients = pb.where_builder.modify_statement(
        pb.from_builder.modify_statement(select(psubject.c._id).distinct())).correlate(None)
    b = (SqlAlchemyQueryBuilder(cu, Cohort(cu, copy.deepcopy(records))) if root else
         SqlAlchemyQueryBuilder(cu, Cohort(cu, copy.deepcopy(records)), target_collection=coll))
    info = b.query_info
    subject = info.get_sql_alchemy_table_for_subject()
    parent = subject if root else info.get_sql_alchemy_table_for_collection(coll)
    column_table = info.get_sql_alchemy_table_for_concept(oConcept)
    column = b._get_column(column_table, oConcept)
    stmt = select(subject.c._id.label("sid"), column.label("v")).distinct()
    stmt = b.from_builder.modify_statement(stmt)
    stmt = b.where_builder.modify_statement(stmt)
    # every table the column needs is joined on its record: one left out would be a cross join
    if column_table is not parent and column_table not in info.get_core_lookup_tables().get(coll.permanent_id, []):
        stmt = stmt.outerjoin(column_table, parent.c._id == column_table.c._collection_id)
    return stmt.where(column.isnot(None), subject.c._id.in_(patients)).subquery("pairs")


def _add_set(ident, cohort_def: list, oConcept, values: list[str], field: str) -> list:
    """cohort_def AND (the patient has a record with the concept in values), as a criteria
    set of its own: any record of that table, not the one the cohort's own filters pick
    (_add_filter puts the filter in the first criteria set of the table, which makes it
    the same record)."""
    alone = _add_filter(ident, [], oConcept, values, field)
    return copy.deepcopy(cohort_def or []) + [s for s in alone if s.get("collection_id") == oConcept.collection.permanent_id]


def _groups(counts: dict, top: int) -> tuple[list[dict], int]:
    """Merge spelling variants ("F", "f", "Asthm") and keep the largest groups.

    Returns groups as {"label", "values", "approx"} where approx is the sum of the
    variants' counts (exact when there is a single variant), plus how many groups were
    left out.
    """
    merged: dict[str, dict] = {}
    for value, n in counts.items():
        key = str(value).strip().lower()
        g = merged.setdefault(key, {"values": [], "approx": 0, "best": (-1, None)})
        g["values"].append(value)
        g["approx"] += n
        if n > g["best"][0]:
            g["best"] = (n, value)
    # Fold a cut-off spelling into the name it cuts short ("asthm" into "asthma",
    # "essential hypertensio" into "essential hypertension"), so a ranking agrees with a
    # direct count. A cut-off spelling is 5+ characters covering at least 80% of exactly
    # one longer name, and is rare next to it (at most a tenth as many). "prov-14" next
    # to "prov-140".."prov-149", or "prov-40" with as many patients as "prov-400", is a
    # value of its own.
    # The names a spelling could cut short all start with it, so in sorted order they follow
    # it in one run: found by position, not by comparing every name with every other. With
    # tens of thousands of values (a variable of codes or ids) that is the difference
    # between a moment and minutes.
    in_order = sorted(merged)
    for key in sorted(merged, key=len):
        if key not in merged or len(key) < 5:
            continue
        longer = []
        at = bisect.bisect_left(in_order, key)
        while at < len(in_order) and in_order[at].startswith(key) and len(longer) < 2:
            k = in_order[at]
            at += 1
            if k != key and k in merged and len(key) >= 0.8 * len(k):
                longer.append(k)
        if len(longer) == 1 and merged[longer[0]]["approx"] >= 10 * merged[key]["approx"]:
            g, host = merged.pop(key), merged[longer[0]]
            host["values"] += g["values"]
            host["approx"] += g["approx"]
    ordered = sorted(merged.values(), key=lambda g: -g["approx"])
    kept = [{"label": str(g["best"][1]), "values": g["values"], "approx": g["approx"]}
            for g in ordered[:top]]
    return kept, max(0, len(ordered) - top)


def _group_count(ident, cohort_def, oConcept, field, group, counts, every: bool = False) -> int:
    """Exact distinct patients in cohort AND group.

    A single-variant group reads straight from the value counts, which are already
    distinct patients. A merged group runs a real count, because a patient recorded
    under two variants ("Asthma" and "ASTHMA") would be counted twice by adding them up.
    every: the counts are over all the patients' records (_value_counts_all), and so is this.
    """
    if len(group["values"]) == 1:
        return counts.get(group["values"][0], 0)
    add = _add_set if every else _add_filter
    return _count(ident, add(ident, cohort_def, oConcept, group["values"], field))


def _no_value(ident, cohort_def, oConcept, field, counts, total, every: bool = False) -> int | None:
    """Patients in the cohort with no recorded value for the variable.

    They fall in no group, which is why rows can add up to less than the cohort total
    (synthea has 5 patients with no gender, one of whom has asthma). Skipped for
    variables with very many distinct values, where the filter itself would be huge.
    """
    if not counts:
        return total
    if len(counts) > 500:
        return None
    add = _add_set if every else _add_filter
    return total - _count(ident, add(ident, cohort_def, oConcept, list(counts), field))


BREAKDOWN_RECORDS = ("auto", "all", "matching")


def _every_record(base: list, dims: list, records: str) -> list[bool]:
    """Per variable of a breakdown, whether to count over every record of the patients
    (True) or, as Chiron does, over the records the cohort's own filters on that table pick
    (False). 'auto' counts every record for a variable the cohort itself filters on, where
    the matching records could only repeat the filter ("conditions of patients with
    obesity"), and the matching records for another field of a filtered table ("the
    reasons of their emergency visits"). Two variables of one table are counted alike."""
    named = set(_cohort_concept_ids(base))
    out = []
    for c, _ in dims:
        sets = [s for s in base or [] if s.get("entry_type") == "criteria_set"
                and s.get("collection_id") == c.collection.permanent_id]
        if c.collection.is_root_collection:
            out.append(False)  # a patient's own field: the same either way
        elif sets and not any(s.get("list") for s in sets):
            # only groups with no filter (any record of the kind): they pick every record,
            # so both readings agree; and a value filter must never go into such a group
            out.append(True)
        elif records == "all":
            out.append(True)
        elif records == "matching":
            out.append(False)
        else:
            out.append(c.permanent_id in named)
    for i, (c, _) in enumerate(dims):
        for j, (c2, _) in enumerate(dims):
            if i != j and c.collection == c2.collection and out[j]:
                out[i] = True
    return out


def _records_counted(base: list, oConcept, every: bool) -> str | None:
    """Which records a breakdown's figures count, when the cohort filters that table (and
    so either reading is possible); None otherwise."""
    coll = oConcept.collection
    # a group with no filter (any record of the kind) picks every record: nothing to tell apart
    if coll.is_root_collection or not any(s.get("collection_id") == coll.permanent_id and s.get("list")
                                          for s in base or []):
        return None
    kind = str(coll.name or coll.permanent_id).lower()
    if every:
        return (f"every {kind} record of these patients, not only the ones the conditions pick; "
                "which_records='matching' counts only those")
    return (f"only the {kind} records the conditions pick (each must match them); which_records='all' "
            f"counts every {kind} record of these patients")


@mcp.tool()
def chiron_breakdown(
    dataset_id: str,
    cohort_def: list,
    by: list[str],
    top: int = 0,
    which_records: str = "auto",
) -> dict:
    """Break a cohort down by one or two variables: distinct patients in each group.

    Use it for "split by", "broken down by", "by gender and race", "per ethnicity".
    Works on every dataset, including ones where chiron_crosstab is unavailable.

    `cohort_def` is the cohort to split ([] for the whole dataset). `by` is one or two
    concept_ids of Category or Text variables, such as a gender, race or condition
    description. Spelling variants of a value are merged into one group, labelled with
    the most common spelling.

    `which_records`, for a variable of a kind of record the cohort itself filters on: "all"
    counts every such record of the patients ("the most common conditions of patients with
    obesity"); "matching" only the records the cohort's filters pick ("the reasons of their
    emergency visits"). "auto" (the default) is "all" for a variable the cohort filters on
    itself and "matching" for another field of those records. records_counted says which.

    Every figure is distinct patients, computed with Chiron's own engine and the caller's
    permissions. With a multi-value variable a patient can fall in several groups, and
    patients with no recorded value fall in none, so groups need not add up to the total.
    For aggregate-only accounts small counts are masked the way Chiron's analysis view
    masks them.
    """
    from chiron import chiron_settings

    try:
        ident = identity.resolve(dataset_id)
        identity.require_workspace(ident)
        aggregate_only = ident.access_level not in ("phi", "deid")
        if aggregate_only:
            identity.require_analysis_view()
        cu = identity.checked_chironuser(ident)

        if not by or len(by) > 2:
            raise AccessError("Pass one or two concept_ids in `by`.")
        which = str(which_records or "auto").strip().lower()
        if which not in BREAKDOWN_RECORDS:
            raise AccessError("which_records is 'all' (every record of the patients), 'matching' (only the records the "
                              "cohort's own filters pick) or 'auto'.")
        base = _validated_cohort(ident, cohort_def or []).cohort_def

        dims = []
        for concept_id in by:
            try:
                oConcept = _concept(ident, concept_id)
            except AccessError:
                # A name rather than an id ("encounter type"): find it among the dataset's
                # published concepts by name, whatever the account's access level.
                oConcept = _concept_by_name(ident, str(concept_id))
                concept_id = oConcept.permanent_id
            _require_concept_viewable(ident, oConcept, "broken down by")
            can_use, reason = oConcept.user_can_use_concept_in_cohort_def(cu)
            if not can_use:
                raise AccessError(f"Not permitted to use {concept_id!r}: {reason}")
            proc = oConcept.get_cohort_def_processor(cu)
            field = _GROUPABLE.get(type(proc).__name__) if proc else None
            if not field:
                raise AccessError(
                    f"{concept_id!r} is a {type(proc).__name__ if proc else 'unknown'} "
                    "variable. Break down by a category such as gender or race; for a "
                    "number or date, filter on ranges and count each one instead."
                )
            dims.append((oConcept, field))

        limit = top or (10 if len(dims) == 1 else 6)
        total = _count(ident, base)
        every = _every_record(base, dims, which)

        def counts_in(cd, i):
            c = dims[i][0]
            return _value_counts_all(ident, cd, c) if every[i] else _value_counts(ident, cd, c)

        (c1, f1) = dims[0]
        counts1 = counts_in(base, 0)
        groups1, omitted1 = _groups(counts1, limit)
        row_totals = [_group_count(ident, base, c1, f1, g, counts1, every[0]) for g in groups1]
        no_value = {c1.name: _no_value(ident, base, c1, f1, counts1, total, every[0])}

        out: dict[str, Any] = {
            "dataset_id": dataset_id,
            "cohort_total": total,
            "by": [{"concept_id": c.permanent_id, "name": c.name} for c, _ in dims],
            "rows": [g["label"] for g in groups1],
            "row_totals": row_totals,
            "merged_variants": {g["label"]: g["values"] for g in groups1
                                if len(g["values"]) > 1},
            "omitted_rows": omitted1,
            "no_value": no_value,
            "note": (
                "Distinct patients. With a multi-value variable a patient can be in several "
                "groups. no_value counts cohort patients with no recorded value for that "
                "variable; they are in no group, so groups need not add up to cohort_total. "
                "When a no_value count is above zero, say so in one short line."
            ),
        }

        if len(dims) == 2:
            (c2, f2) = dims[1]
            counts2 = counts_in(base, 1)
            groups2, omitted2 = _groups(counts2, limit)
            no_value[c2.name] = _no_value(ident, base, c2, f2, counts2, total, every[1])
            cells = []
            for g1 in groups1:
                sub = (_add_set if every[0] else _add_filter)(ident, base, c1, g1["values"], f1)
                sub_counts = counts_in(sub, 1)
                cells.append([_group_count(ident, sub, c2, f2, g2, sub_counts, every[1])
                              for g2 in groups2])
            out.update({
                "cols": [g["label"] for g in groups2],
                "col_totals": [_group_count(ident, base, c2, f2, g, counts2, every[1]) for g in groups2],
                "cells": cells,
                "omitted_cols": omitted2,
            })
            for g in groups2:
                if len(g["values"]) > 1:
                    out["merged_variants"][g["label"]] = g["values"]

        counted = {c.name: w for (c, _), e in zip(dims, every) if (w := _records_counted(base, c, e))}
        if counted:
            out["records_counted"] = counted
        out["every_record"] = every  # per variable of `by`, for a group's own cohort (_add_set)

        if aggregate_only:
            limit_n = chiron_settings.CHIRON_AGG_SUBJECT_COUNT_MIN_LIMIT

            def mask(n):
                return f"<{limit_n}" if 1 <= n <= limit_n else n

            out["row_totals"] = [mask(n) for n in out["row_totals"]]
            if "cells" in out:
                out["cells"] = [[mask(n) for n in row] for row in out["cells"]]
                out["col_totals"] = [mask(n) for n in out["col_totals"]]
            out["cohort_total"] = mask(out["cohort_total"])
            out["no_value"] = {k: v if v is None else mask(v) for k, v in no_value.items()}
            out["masked"] = f"counts of 1 to {limit_n} are shown as <{limit_n}"
        return out
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


# --- saved reports -----------------------------------------------------------


@mcp.tool()
def chiron_saved_reports(
    dataset_id: str,
    report_id: int | None = None,
    search: str | None = None,
    scope: str = "all",
) -> dict:
    """List saved reports, or fetch one report's stored cohort_def and table_def.

    `scope` "mine" lists only reports you created, which are the ones you can change
    with chiron_update_report or delete with chiron_delete_report. Each report says
    whether it is yours.
    """
    try:
        ident = identity.resolve(dataset_id)
        identity.require_subject_level(ident)
        cu = identity.checked_chironuser(ident)
        qs = cu.get_viewable_reports()

        if report_id is not None:
            oReport = qs.filter(pk=report_id).first()
            if not oReport:
                raise AccessError(f"No viewable report {report_id} on {dataset_id!r}.")
            definition = oReport.get_definition() or {}
            return {
                "report_id": oReport.pk,
                "name": oReport.name,
                "description": oReport.description,
                "public": oReport.public,
                "mine": oReport.creator_id == cu.pk,
                "cohort_def": definition.get("cohort_def"),
                "table_def": definition.get("table_def"),
                # the columns as chiron_update_report names and changes them
                "columns": _describe_columns(definition.get("table_def") or {})[0],
                "sort": _describe_columns(definition.get("table_def") or {})[1],
            }

        out = []
        for oReport in qs.order_by("-id"):
            if search and search.lower() not in (oReport.name or "").lower():
                continue
            mine = oReport.creator_id == cu.pk
            if scope == "mine" and not mine:
                continue
            out.append(
                {
                    "report_id": oReport.pk,
                    "name": oReport.name,
                    "description": oReport.description,
                    "public": oReport.public,
                    "mine": mine,
                    "owner": "you" if mine else "another user (public)",
                }
            )
        yours = sum(1 for r in out if r["mine"])
        return {"dataset_id": dataset_id, "count": len(out), "yours": yours, "others_public": len(out) - yours,
                "reports": out,
                "note": ("Only your own reports can be changed or deleted; the others are other users' public "
                         "reports. Several reports may share a name: refer to one by id, 'report:<id>'."
                         if len(out) > yours else None)}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def chiron_run_saved_report(
    dataset_id: str, report_id: int, page: int = 1, records_per_page: int = 10
) -> dict:
    """Run a saved report by id, using its own stored definitions."""
    return _again_without_parallel_workers(
        lambda: _run_saved_report(dataset_id, report_id, page, records_per_page))


def _run_saved_report(dataset_id: str, report_id: int, page: int, records_per_page: int) -> dict:
    from chiron import query_definition as qdef
    from chiron.api.utils.export import get_paginated_preview

    try:
        ident = identity.resolve(dataset_id)
        identity.require_workspace(ident)
        identity.require_subject_level(ident)
        cu = identity.checked_chironuser(ident)

        # Scope to reports this identity may actually view. Chiron's own
        # report_tools endpoints omit UserCreatedContentPermission and fetch by pk
        # alone (chiron/api_v2/viewsets/report_tools.py:28); that hole is not copied here.
        oReport = cu.get_viewable_reports().filter(pk=report_id).first()
        if not oReport:
            raise AccessError(f"No viewable report {report_id} on {dataset_id!r}.")

        definition = oReport.get_definition() or {}
        cohort_def = definition.get("cohort_def") or []
        table_def = definition.get("table_def") or {}
        table_def, withheld = _withheld_columns(ident, cu, table_def)
        cohort = _validated_cohort(ident, cohort_def)

        response = get_paginated_preview(
            cohort.cohort_def,
            table_def,
            cu,
            {"page": page, "records_per_page": records_per_page, "output_type": "json"},
        )
        if response.get("preview_failed"):
            return {"error": "Preview failed.", "errors": response.get("errors")}
        table = qdef.Table(cu, cohort.cohort_def, table_def)
        return {
            "report_id": oReport.pk,
            "name": oReport.name,
            **({"withheld": withheld} if withheld else {}),
            "header": _header_from(table),
            "records": response.get("data"),
            "record_count": response.get("record_count"),
            "subject_count": response.get("subject_count"),
            "paginator": response.get("paginator"),
        }
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


# --- hand-off to the Chiron UI -----------------------------------------------


# What one answer under Ask may change in Chiron. Ask sets CHIRON_MCP_MAY_CHANGE for every
# answer it starts: the kinds of change the person's own message asked for
# (webapp.asked_changes), which for most questions is none. A model reads far more than that
# message (the data, the names of saved reports, what other people wrote in a group chat),
# and any of it can be written to look like an instruction to save or delete something. So
# what the model is able to change is settled from the person's words alone, before it has
# read anything else, and deleting is never done here at all: the model proposes it and the
# person presses a button (webapp: /report/delete). Unset (this server used straight from an
# MCP client, which shows each call for approval), CHIRON_MCP_ALLOW_SAVE alone governs.
CHANGES = {
    "results": ("change the Results tab or the query builder", "Put these patients in my Results tab"),
    "save": ("save a new report", "Save this as a report called ..."),
    "report": ("change a saved report", "In my report ..., add the column ..."),
    "public": ("make a report public or private", "Make my report ... public"),
    "delete": ("delete a report", "Delete my report ..."),
}


def under_ask() -> bool:
    return os.environ.get("CHIRON_MCP_MAY_CHANGE") is not None


def may_change(kind: str) -> None:
    """Raise unless this answer may make that kind of change (see CHANGES)."""
    allowed = os.environ.get("CHIRON_MCP_MAY_CHANGE")
    if allowed is None:
        return
    if kind not in {k.strip() for k in allowed.split(",")}:
        what, how = CHANGES[kind]
        raise AccessError(
            f"Not done, and nothing was changed: the person's message did not ask to {what}. Ask makes "
            "a change only when their own message asks for it. Say so in one sentence and how to ask "
            f"(for example: \"{how}\"). Do not try another way."
        )


def _own_report(ident, report_id: int):
    """The report, if it exists on this dataset and the caller created it.

    Mirrors Chiron's UserCreatedContentPermission: anyone who can view a report may read
    it, only its creator may change or delete it.
    """
    from chiron import models

    cu = identity.checked_chironuser(ident)
    oReport = cu.get_viewable_reports().filter(pk=report_id).first()
    if not oReport:
        raise AccessError(f"No report {report_id} you can see on {ident.dataset_id!r}.")
    if oReport.creator_id != cu.pk:
        raise AccessError(
            f"Report {report_id} ({oReport.name!r}) belongs to someone else; only its "
            "creator can change or delete it."
        )
    return oReport


@mcp.tool()
def chiron_update_report(
    dataset_id: str,
    report_id: int,
    name: str | None = None,
    description: str | None = None,
    cohort_def: list | None = None,
    columns: list[dict] | None = None,
    public: bool | None = None,
    add_columns: list[dict] | None = None,
    remove_columns: list[str] | None = None,
    set_aggregation: list[dict] | None = None,
    order: list[str] | None = None,
    sort: list[dict] | None = None,
) -> dict:
    """Change a report you created: rename it, reword it, change its filters, its
    columns or how each column is shown, or make it public or private. Only what you pass
    changes.

    Columns, the same as for chiron_update_results: `columns` replaces them all;
    `add_columns` [{concept_id (or the variable's plain name, "birthdate"), aggregation?,
    settings?}], `remove_columns` [column],
    `set_aggregation` [{column, aggregation, settings?}], `order` [column, ...] and
    `sort` [{column, direction: asc|desc}] edit the current ones. A column is named by its
    entry_id, concept_id or name (chiron_saved_reports lists them). Aggregation is
    "stack" (a row per value) or a method from chiron_column_options. Yes/no for a value:
    {"column": "medication description", "aggregation": "has_value", "settings": {"values":
    ["albuterol"], "return_value": "boolean"}}; a value may be a plain word, every recorded
    spelling of it is looked for.

    To change a report's filters, read its cohort_def with
    chiron_saved_reports(report_id=...), modify it with chiron_edit_cohort, and pass the
    result here. Only the report's creator can change it, as in Chiron.
    Requires CHIRON_MCP_ALLOW_SAVE=1.
    """
    import json as _json

    try:
        if not CONFIG.allow_save:
            raise AccessError("Writing to Chiron is disabled (CHIRON_MCP_ALLOW_SAVE).")
        if public is not None:
            may_change("public")
        if public is None or any(x is not None for x in (name, description, cohort_def, columns, add_columns,
                                                         remove_columns, set_aggregation, order, sort)):
            may_change("report")
        ident = identity.resolve(dataset_id)
        identity.require_workspace(ident)
        identity.require_subject_level(ident)
        oReport = _own_report(ident, report_id)

        definition = oReport.get_definition() or {}
        cd = definition.get("cohort_def") or []
        td = definition.get("table_def") or {}
        changed = []

        if name is not None:
            clean = name.strip()
            if not clean:
                raise AccessError("A report name cannot be empty.")
            oReport.name = clean[:255]
            changed.append("name")
        if description is not None:
            oReport.description = description.strip()
            changed.append("description")
        if public is not None:
            oReport.public = bool(public)
            changed.append("public" if public else "private")
        if cohort_def is not None:
            # Same guard as every other write: never store a definition that fails
            # validation, because an errored one collapses to "every patient".
            cd = _validated_cohort(ident, cohort_def).cohort_def
            changed.append("filters")
        if columns is not None:
            td = _table_def_from_columns(ident, cd, _columns_or_default(ident, cd, columns))
            changed.append("columns")
        elif cohort_def is not None and not (td.get("fields")):
            td = _table_def_from_columns(ident, cd, _columns_or_default(ident, cd, None))
        if any(x is not None for x in (add_columns, remove_columns, set_aggregation, order, sort)):
            td, column_changes = _edit_columns(ident, td, add_columns, remove_columns,
                                               set_aggregation, order, sort)
            changed.extend(column_changes)

        if not changed:
            raise AccessError("Nothing to change: pass a name, description, filters, "
                              "columns or public.")
        cu = identity.checked_chironuser(ident)
        _preview(cu, cd, td, 1)  # never save a table Chiron cannot run
        oReport.definition = _json.dumps({**definition, "cohort_def": cd, "table_def": td})
        oReport.save()

        report_columns, report_sort = _describe_columns(td)
        return {
            "report_id": oReport.pk,
            "name": oReport.name,
            "public": oReport.public,
            "changed": changed,
            "columns": report_columns,
            "sort": report_sort,
            "subject_count": _count(ident, cd),
            "mode": "report",
            "url": f"{CONFIG.ui_url}/{ident.dataset_id}/reports/{oReport.pk}",
            "describe": cohort_describe(ident, cd),
        }
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def chiron_delete_report(dataset_id: str, report_id: int, confirm_name: str) -> dict:
    """Permanently delete a report you created. This cannot be undone.

    Only call it when the user has explicitly asked to delete that report.
    `confirm_name` must equal the report's current name exactly; it guards against
    deleting the wrong report from a mistyped id. Only the creator can delete a report.
    Requires CHIRON_MCP_ALLOW_SAVE=1.

    In Ask this does not delete: it puts a Delete button under the answer, and the report
    is deleted when the person presses it. Say that in one sentence.
    """
    try:
        if not CONFIG.allow_save:
            raise AccessError("Writing to Chiron is disabled (CHIRON_MCP_ALLOW_SAVE).")
        may_change("delete")
        if under_ask():
            oReport = _deletable(dataset_id, report_id, confirm_name)
            return {
                "deleted": False, "needs_click": True, "report_id": oReport.pk, "name": oReport.name,
                "dataset_id": dataset_id,
                "note": ("Not deleted yet. A Delete button for this report is now under the answer: it is "
                         "deleted when the person presses it. Say that in one sentence, and nothing else "
                         "about deleting."),
            }
        return delete_report(dataset_id, report_id, confirm_name)
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


def _deletable(dataset_id: str, report_id: int, confirm_name: str, *, username: str | None = None,
               allow_superuser: bool = False):
    """The report, if this person may delete it and named it exactly."""
    ident = identity.resolve(dataset_id, username=username, allow_superuser=allow_superuser)
    identity.require_workspace(ident)
    oReport = _own_report(ident, report_id)
    if (confirm_name or "").strip() != (oReport.name or "").strip():
        raise AccessError(
            f"confirm_name {confirm_name!r} does not match report {report_id}'s name "
            f"{oReport.name!r}. Nothing was deleted."
        )
    return oReport


def delete_report(dataset_id: str, report_id: int, confirm_name: str, *, username: str | None = None,
                  allow_superuser: bool = False) -> dict:
    """Delete a report its creator named exactly. `username` is passed only by the Ask web
    server, for the person who pressed Delete in their browser (as open_in_ui); no tool
    takes it."""
    try:
        if not CONFIG.allow_save:
            raise AccessError("Writing to Chiron is disabled (CHIRON_MCP_ALLOW_SAVE).")
        oReport = _deletable(dataset_id, report_id, confirm_name, username=username,
                             allow_superuser=allow_superuser)
        name = oReport.name
        oReport.delete()  # sharing and flags cascade
        return {"deleted": True, "report_id": report_id, "name": name}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def chiron_column_options(dataset_id: str, concept_id: str) -> dict:
    """How a variable can be shown as a column in Results or a report.

    "stack" gives a row per value, and rows are grouped by the stacked columns. Every
    other option combines values within a row: list_distinct, count_distinct, list_all,
    count_all, most_frequent, has_value (pick values; true/false or a count), and for
    numbers average, median, std_dev, min, max and sum; for dates min_date and max_date.
    Each option lists the settings it takes. `default` is what Chiron uses if you say
    nothing.
    """
    try:
        ident = identity.resolve(dataset_id)
        identity.require_workspace(ident)
        cu = identity.checked_chironuser(ident)
        oConcept = _concept(ident, concept_id)
        dp = oConcept.get_display_processor(cu)
        if dp is None:
            raise AccessError(f"{concept_id!r} cannot be shown as a column.")
        default = dp.get_default_aggregation_settings()
        options = [{"id": "stack", "label": "stack: one row per value", "settings": []}]
        for m in dp.aggregation_methods:
            settings = []
            for i in m.get_inputs(cu, {"concept_id": oConcept.permanent_id}):
                opts = [o[0] if isinstance(o, (list, tuple)) else o for o in i.get("options") or []]
                settings.append({"id": i["id"], "label": i.get("label"), "type": i.get("type"),
                                 "choices": opts[:40], "more_choices": max(0, len(opts) - 40),
                                 "default": i.get("selected")})
            options.append({"id": m.id, "label": m.label, "settings": settings})
        return {
            "dataset_id": dataset_id,
            "concept_id": oConcept.permanent_id,
            "name": oConcept.name,
            "default": default["aggregation_method"] if default["aggregate"] else "stack",
            "options": options,
        }
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def chiron_results(dataset_id: str, rows: int = 5) -> dict:
    """What the user's Results tab shows right now.

    The filters open in their query builder, the columns (each with its aggregation),
    the sort, how many rows and patients, and the first `rows` rows. Rows are grouped by
    the stacked columns, so record_count can be far below subject_count.
    """
    return _again_without_parallel_workers(lambda: _results_now(dataset_id, rows))


def results_state(dataset_id: str) -> dict:
    """The asker's open query, as their Results tab holds it: its filters (checked), its
    table (columns, how each is shown, the sort) without the columns this person may not
    see, and the names of those. For chiron_query's start_from="results"."""
    from chiron import models

    ident = identity.resolve(dataset_id)
    identity.require_workspace(ident)
    identity.require_subject_level(ident)
    cu = identity.checked_chironuser(ident)
    cohort = _validated_cohort(ident, models.CohortDefSnapshot.get_active_cohort_def(cu) or [])
    table_def, withheld = _withheld_columns(ident, cu, models.TableDefSnapshot.get_active_table_def(cu))
    return {"cohort_def": cohort.cohort_def, "table_def": table_def or {}, "withheld": withheld}


def _results_now(dataset_id: str, rows: int) -> dict:
    from chiron import models

    try:
        ident = identity.resolve(dataset_id)
        identity.require_workspace(ident)
        identity.require_subject_level(ident)
        cu = identity.checked_chironuser(ident)
        cohort_def = models.CohortDefSnapshot.get_active_cohort_def(cu) or []
        cohort = _validated_cohort(ident, cohort_def)
        table_def = models.TableDefSnapshot.get_active_table_def(cu)
        table_def, withheld = _withheld_columns(ident, cu, table_def)
        columns, sort = _describe_columns(table_def)
        return {
            "dataset_id": dataset_id,
            "url": f"{CONFIG.ui_url}/{ident.dataset_id}/results",
            **({"withheld": withheld} if withheld else {}),
            "filters": _plain_filters(ident, cohort.cohort_def),
            "cohort_def": cohort.cohort_def,
            "columns": columns,
            "sort": sort,
            **_preview(cu, cohort.cohort_def, table_def, rows),
        }
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def chiron_update_results(
    dataset_id: str,
    cohort_def: list | None = None,
    columns: list[dict] | None = None,
    add_columns: list[dict] | None = None,
    remove_columns: list[str] | None = None,
    set_aggregation: list[dict] | None = None,
    order: list[str] | None = None,
    sort: list[dict] | None = None,
) -> dict:
    """Change the user's Results tab, the way they would in Chiron.

    `cohort_def` replaces the filters open in their query builder (and so the patients
    in Results). `columns` replaces all columns; `add_columns` [{concept_id,
    aggregation?, settings?, aggregation_criteria_set?}], `remove_columns` [column],
    `set_aggregation` [{column, aggregation, settings?}], `order` [column, ...] and `sort`
    [{column, direction: asc|desc}] edit the current ones. aggregation_criteria_set (the
    entry_id of one group in the cohort) limits a summary to that group's records: the
    highest HbA1c is max of the lab value over an HbA1c group. chiron_query's
    show={"results": ...} builds all of this from plain columns. A column is named by its entry_id, concept_id or
    name (chiron_results lists them). Aggregation is "stack" or a method from
    chiron_column_options. Every change is saved as a new step in Chiron's history, so
    the user's undo still works. Requires CHIRON_MCP_ALLOW_SAVE=1.
    """
    from chiron import models

    try:
        if not CONFIG.allow_save:
            raise AccessError("Writing to Chiron is disabled (CHIRON_MCP_ALLOW_SAVE).")
        may_change("results")
        ident = identity.resolve(dataset_id)
        identity.require_workspace(ident)
        identity.require_subject_level(ident)
        cu = identity.checked_chironuser(ident)

        current_cd = models.CohortDefSnapshot.get_active_cohort_def(cu) or []
        cd = _validated_cohort(ident, current_cd).cohort_def
        td = models.TableDefSnapshot.get_active_table_def(cu)
        changed: list[str] = []
        if cohort_def is not None:
            cd = _validated_cohort(ident, cohort_def).cohort_def
            changed.append("filters")
        if columns is not None:
            td = _table_def_from_columns(ident, cd, _columns_or_default(ident, cd, columns))
            changed.append("columns")
        elif cohort_def is not None and not td.get("fields"):
            td = _table_def_from_columns(ident, cd, _columns_or_default(ident, cd, None))
        if any(x is not None for x in (add_columns, remove_columns, set_aggregation, order, sort)):
            td, column_changes = _edit_columns(ident, td, add_columns, remove_columns,
                                               set_aggregation, order, sort)
            changed.extend(column_changes)
        if not changed:
            raise AccessError("Nothing to change: pass filters, columns, column changes or a sort.")

        # The tab may already hold a column that identifies a person (Chiron's own pages let
        # an account add a name where the dictionary flags nothing). It stays in the user's
        # table, which is theirs in Chiron, but what comes back here leaves it out, as
        # chiron_results does: editing the tab must not be a way to read it.
        shown_td, withheld = _withheld_columns(ident, cu, td)
        if withheld:
            _preview(cu, cd, td, 1)  # still run the table that is saved, so a broken one never lands
        preview = _preview(cu, cd, shown_td)  # run it before saving, so a broken table never lands
        if cohort_def is not None:
            oCohort = models.CohortDefSnapshot(chironuser=cu)
            oCohort.set_cohort_def(cd)
            oCohort.save()  # a new step: Chiron keeps the earlier ones for undo
        oTable = models.TableDefSnapshot(chironuser=cu)
        oTable.set_table_def(td)
        oTable.save()

        result_columns, result_sort = _describe_columns(shown_td)
        return {
            "dataset_id": dataset_id,
            "mode": "results",
            "url": f"{CONFIG.ui_url}/{ident.dataset_id}/results",
            "changed": changed,
            **({"withheld": withheld} if withheld else {}),
            "filters": _plain_filters(ident, cd),
            "columns": result_columns,
            "sort": result_sort,
            **preview,
        }
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def chiron_open_in_ui(
    dataset_id: str,
    cohort_def: list,
    columns: list[dict] | None = None,
    name: str | None = None,
    mode: str = "report",
    description: str | None = None,
    sort: list[dict] | None = None,
) -> dict:
    """Hand a cohort built here over to the real Chiron web UI, and return a link.

    Use this when the user says "open this in Chiron", "let me keep working on this in the
    UI", or "send me the filters". The cohort you built in conversation becomes real Chiron
    filters the researcher can see and edit.

    Two modes:

    * mode="report" (default, SAFE) saves the cohort and columns as a Chiron report. The link
      opens that report. Nothing the user is currently working on is touched.
    * mode="workspace" (DESTRUCTIVE) loads the cohort straight into the user's live query
      workspace, so the link opens the filter builder with these filters already applied.
      This REPLACES whatever cohort and table they currently have open and ERASES their
      undo history, exactly as Chiron's own "load report as active" does. Ask the user
      before using it.

    `columns` take an aggregation and settings as in chiron_update_results, and `sort`
    [{column, direction: asc|desc}] orders the rows; to save what is in Results, pass the
    columns and sort chiron_results gives.

    Requires CHIRON_MCP_ALLOW_SAVE=1, because both modes write to Chiron.
    """
    return open_in_ui(dataset_id, cohort_def, columns, name, mode, description, sort)


def _columns_or_default(ident, cohort_def: list, columns: list[dict] | None) -> list[dict]:
    """Columns for a hand-off, never empty.

    A report or workspace with no columns opens in Chiron as "No columns selected -
    please set a default concept for this dataset", which looks like a broken report.
    Chiron's own default (DefaultTableDefConcept) is unset on many datasets, so fall
    back to the concepts the cohort actually filters on: if you asked about asthma, the
    condition description is the column you want to see.
    """
    if columns:
        return columns

    from chiron.query_definition.table_def_functions import get_default_field_list

    cu = identity.checked_chironuser(ident)
    try:
        if get_default_field_list(cu):
            return []  # Chiron has defaults for this dataset; let it use them
    except Exception:  # noqa: BLE001
        pass

    seen, derived = set(), []
    for criteria_set in cohort_def or []:
        for entry in criteria_set.get("list", []) or []:
            cid = entry.get("concept_id")
            if cid and cid not in seen:
                seen.add(cid)
                derived.append({"concept_id": cid})
    return derived


def open_in_ui(
    dataset_id: str,
    cohort_def: list,
    columns: list[dict] | None = None,
    name: str | None = None,
    mode: str = "report",
    description: str | None = None,
    sort: list[dict] | None = None,
    *,
    username: str | None = None,
    allow_superuser: bool = False,
    table_def: dict | None = None,
) -> dict:
    """The body of chiron_open_in_ui, callable without going through MCP.

    `table_def` is a whole table as Chiron keeps one (the asker's Results tab, see
    results_state): the report or workspace gets it as it is, its columns, how each is
    shown and its sort, in place of one built from `columns` and `sort`. Not a tool
    parameter either: the model names what to save, and never writes a table itself.

    `username` makes the hand-off land in someone else's workspace or report list
    instead of CHIRON_MCP_USERNAME's.  It is deliberately not a tool parameter: the
    model never chooses whose workspace to overwrite.  The Ask web server passes the
    user behind the browser session it received, so "use this as my query" replaces
    the query of the person who clicked, not the server's service account.
    """
    import json as _json

    from chiron import models

    try:
        if not CONFIG.allow_save:
            raise AccessError(
                "Writing to Chiron is disabled. Set CHIRON_MCP_ALLOW_SAVE=1 to allow this "
                "server to create reports and load cohorts into the UI."
            )
        if mode not in ("report", "workspace"):
            raise AccessError(f"mode must be 'report' or 'workspace', got {mode!r}.")
        if username is None:
            # a tool call (the model's); the page's own Query button passes the person who
            # pressed it and is their act, not the model's
            may_change("save" if mode == "report" else "results")

        ident = identity.resolve(
            dataset_id, username=username, allow_superuser=allow_superuser
        )
        identity.require_workspace(ident)
        identity.require_subject_level(ident)
        cu = identity.checked_chironuser(ident)
        who = cu.user.username

        # Never hand over a definition that does not survive validation: an errored one is
        # reduced to empty, which in Chiron means every subject in the dataset.
        cohort = _validated_cohort(ident, cohort_def)
        if table_def is not None and (table_def.get("fields") or []) and not columns:
            # a table handed over whole: checked as a list of columns is (each one viewable
            # by this person, none that identifies a patient for an account without details)
            table_def, _ = _withheld_columns(ident, cu, copy.deepcopy(table_def))
            _require_columns_viewable(ident, [_concept(ident, f["concept_id"]) for f in table_def.get("fields") or []])
        else:
            table_def = _table_def_from_columns(
                ident, cohort.cohort_def, _columns_or_default(ident, cohort.cohort_def, columns)
            )
            if sort:
                table_def, _ = _edit_columns(ident, table_def, sort=sort)

        base = f"{CONFIG.ui_url}/{ident.dataset_id}"
        subject_count = None
        try:
            from chiron.query_engine import get_querytool

            subject_count = int(get_querytool(cu, cohort.cohort_def).get_cohort_count())
        except Exception:  # noqa: BLE001
            pass

        if mode == "workspace":
            # Mirrors report_tools load_as_active (chiron/api_v2/viewsets/report_tools.py:108-133).
            models.CohortDefSnapshot.clear_history(cu)
            oCohort = models.CohortDefSnapshot(chironuser=cu)
            oCohort.set_cohort_def(cohort.cohort_def)
            oCohort.save()

            models.TableDefSnapshot.clear_history(cu)
            oTable = models.TableDefSnapshot(chironuser=cu)
            oTable.set_table_def(table_def)
            oTable.save()

            return {
                "mode": "workspace",
                "url": f"{base}/query",
                "results_url": f"{base}/results",
                "dataset_id": ident.dataset_id,
                "subject_count": subject_count,
                "loaded_for_user": who,
                "describe": cohort_describe(ident, cohort.cohort_def),
                "note": (
                    "Loaded into the live workspace of Django user "
                    f"'{who}'. Their previous cohort, table and undo history on "
                    "this dataset were replaced. Open the url to see the filters applied."
                ),
            }

        # mode == "report": additive, nothing existing is disturbed.
        oReport = models.UserCreatedContent(
            dataset=ident.dataset,
            name=name or "Cohort from Claude",
            description=description or "",
            creator=cu,
            type=models.UserCreatedContent.Type.TABLE,
            definition=_json.dumps({"cohort_def": cohort.cohort_def, "table_def": table_def}),
            public=False,
        )
        oReport.save()
        return {
            "mode": "report",
            "report_id": oReport.pk,
            "url": f"{base}/reports/{oReport.pk}",
            "reports_url": f"{base}/reports",
            "dataset_id": ident.dataset_id,
            "name": oReport.name,
            "subject_count": subject_count,
            "public": False,
            "describe": cohort_describe(ident, cohort.cohort_def),
            "note": (
                "Saved as a private report. Open the url to view it, then use Chiron's own "
                "'load as active' to pull it into the filter builder. Nothing currently open "
                "in the UI was changed."
            ),
        }
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


# --- operations group --------------------------------------------------------


@mcp.tool()
def chiron_validate_dictionary(dataset_id: str) -> dict:
    """OPERATIONS. Run Chiron's own data-dictionary validator.

    This is the exact check chiron_run_etl gates on, so a non-empty result means the
    next ETL will refuse to run without --ignore-validation-errors.
    """
    from chiron.data_dictionary.validate import validate_data_dictionary

    try:
        identity.require_operator()
        ident = identity.resolve(dataset_id)
        errors = validate_data_dictionary(ident.dataset)
        return {
            "dataset_id": dataset_id,
            "errors": errors,
            "caveats": [
                "validate_collection_event_concepts is effectively dead code: it filters "
                "permanent_id__startswith='_', so its loop body is unreachable for normally "
                "named collections.",
                "No rule checks identifier length, though long permanent_ids become longer "
                "lkp_ table names.",
            ],
        }
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def chiron_schema_diagram(dataset_id: str, include_related: bool = False) -> dict:
    """OPERATIONS. Render the dataset's shape as a Mermaid erDiagram."""
    from chiron.data_dictionary.visualize_schema import VisSchema

    try:
        identity.require_operator()
        ident = identity.resolve(dataset_id)
        vis = VisSchema(ident.dataset)
        for oCollection in ident.dataset.subcollections():
            vis.add_subcollection(oCollection.permanent_id, include_related=include_related)
        vis.add_all_missing_subrelationships()
        return {"dataset_id": dataset_id, "mermaid": vis.get_mermaid_diagram()}
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def chiron_etl_history(dataset_id: str | None = None, limit: int = 20) -> dict:
    """OPERATIONS. The ETL audit trail, which has no HTTP API at all."""
    from chiron import models

    try:
        identity.require_operator()
        qs = models.EtlLog.objects.all()
        if dataset_id:
            ident = identity.resolve(dataset_id)
            # EtlLog.dataset is a SlugField (log_models.py:15), not a ForeignKey.
            qs = qs.filter(dataset=ident.dataset.unique_id)
        out = []
        for oLog in qs.order_by("-id")[:limit]:
            out.append(
                {
                    "log_id": oLog.pk,
                    "dataset": oLog.dataset,
                    "status": oLog.status,
                    "start_date": str(oLog.start_date) if oLog.start_date else None,
                    "end_date": str(oLog.end_date) if oLog.end_date else None,
                    "comment": oLog.comment,
                    "duration": str(oLog.get_duration()) if oLog.get_duration() else None,
                    "sources_loaded": oLog.count_sources_loaded(),
                }
            )
        return {
            "runs": out,
            "note": (
                "A run stuck at 'ETL started' with a null end_date never completed its "
                "bookkeeping, even if the data is queryable."
            ),
        }
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def chiron_explain_access(dataset_id: str, concept_id: str) -> dict:
    """OPERATIONS. Why can or cannot the bound identity use this concept?

    Returns Chiron's own (bool, reason) verdicts verbatim.
    """
    try:
        identity.require_operator()
        ident = identity.resolve(dataset_id)
        cu = identity.checked_chironuser(ident)
        oConcept = _concept(ident, concept_id)
        stats_ok, stats_reason = oConcept.user_can_view_concept_stats(cu)
        cd_ok, cd_reason = oConcept.user_can_use_concept_in_cohort_def(cu)
        td_ok, td_reason = oConcept.user_can_use_concept_in_table_def(cu)
        return {
            "concept_id": concept_id,
            "chironuser_id": cu.pk,
            "access_level": ident.access_level,
            "has_phi": oConcept.has_phi,
            "exclude_from_aggregated": oConcept.exclude_from_aggregated,
            "view_stats": {"allowed": stats_ok, "reason": stats_reason},
            "use_in_cohort_def": {"allowed": cd_ok, "reason": cd_reason},
            "use_in_table_def": {"allowed": td_ok, "reason": td_reason},
            "note": (
                "user_can_view_concept_stats ALLOWS agg users for non-PHI concepts; the agg "
                "block at the API is the DRF class SubjectLevelAccess, mirrored in "
                "chiron_mcp.identity.require_subject_level."
            ),
        }
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


def limit_tools(names: str | None = None) -> list[str]:
    """Expose only the tools named in CHIRON_MCP_TOOLS (comma-separated), when it is set.

    A client's allow-list only governs permission: the model still sees every tool and
    can reach for one it should not use. Ask's short mode names its tools here, so the
    rest are not offered at all. Returns the tools that remain."""
    names = names if names is not None else os.environ.get("CHIRON_MCP_TOOLS", "")
    keep = {n.strip().replace("mcp__chiron__", "") for n in names.split(",") if n.strip()}
    if keep:
        for name in list(mcp._tool_manager._tools):
            if name not in keep:
                mcp.remove_tool(name)
    from chiron_mcp import coderun

    if not coderun.enabled() and "chiron_run_code" in mcp._tool_manager._tools:
        # Code runs only where the deployment switched it on (CHIRON_MCP_CODE=1, with a runner):
        # elsewhere the tool is not even listed.
        mcp.remove_tool("chiron_run_code")
    return sorted(mcp._tool_manager._tools)


def main() -> None:
    CONFIG.validate()
    limit_tools()
    if CONFIG.oauth:
        who = "whoever signs in (OAuth)"
    else:
        # Fail fast on a bad identity rather than at the first tool call.
        try:
            identity._django_user()
        except AccessError as exc:
            print(f"chiron-mcp: {exc}", file=sys.stderr)
            raise SystemExit(1)
        who = repr(CONFIG.username)
    print(
        f"chiron-mcp: bound to {who}, ceiling={CONFIG.max_access_level}, "
        f"operator={CONFIG.operator}, save={CONFIG.allow_save}",
        file=sys.stderr,
    )
    if CONFIG.transport == "http":
        auth = (
            "sign in as a Chiron user (OAuth)" if CONFIG.oauth
            else f"no authentication, every caller is {CONFIG.username!r}"
        )
        if CONFIG.hosted:
            import os
            from urllib.parse import urlsplit

            from mcp.server.transport_security import TransportSecuritySettings

            # Published by a proxy (validate() has required OAuth and HTTPS). The library's
            # Host/Origin checks stay on, admitting the public name and the hops a proxy
            # in front uses to reach this port; extend them with CHIRON_MCP_ALLOWED_HOSTS.
            public = urlsplit(CONFIG.public_url)
            extra = [h.strip() for h in os.environ.get("CHIRON_MCP_ALLOWED_HOSTS", "").split(",")]
            security = TransportSecuritySettings(
                enable_dns_rebinding_protection=True,
                allowed_hosts=[public.netloc, "localhost:*", "127.0.0.1:*", *filter(None, extra)],
                allowed_origins=[f"{public.scheme}://{public.netloc}"],
            )
            print(
                f"chiron-mcp: streamable HTTP published at {oauth.resource_url()} "
                f"(listening on {CONFIG.http_host}:{CONFIG.http_port}; {auth})",
                file=sys.stderr,
            )
            mcp.run("streamable-http", host=CONFIG.http_host, port=CONFIG.http_port,
                    transport_security=security)
            return
        # Loopback only, and the library's DNS-rebinding protection stays on (it is
        # enabled by default for a loopback host), so a web page in the user's browser
        # cannot reach this endpoint by pointing a hostname at 127.0.0.1.
        print(
            f"chiron-mcp: streamable HTTP at http://localhost:{CONFIG.http_port}/mcp "
            f"(loopback only; {auth})",
            file=sys.stderr,
        )
        mcp.run("streamable-http", host=CONFIG.http_host, port=CONFIG.http_port)
    else:
        mcp.run()


if __name__ == "__main__":
    main()
