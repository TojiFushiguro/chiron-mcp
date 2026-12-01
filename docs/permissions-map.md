# How Chiron's permissions reach Ask

Written 2026-12-01, after the question "if one person may see a PHI data point, what stops
another who may not from getting it through Ask?". It has two parts: who Ask acts as, and
whether Chiron's rules for that person hold in every tool. Each row names the code and the
check that proves it. `tests/permissions_identity.py` is the suite written for this map.

Chiron paths are in `vendor/is4r-chiron/`, the copy the deploy bundle runs.

## 1. Who is asking

Identity is decided in code, before the model sees anything, and travels with the request.
The model never supplies it.

| Step | Where | What it guarantees | Checked by |
|---|---|---|---|
| The person signs in to Chiron (its login page, or a sign-on gateway's header) | Chiron; `chiron_mcp/header_login.py` | A Django session for one account | `tests/header_login.py` |
| The Ask server reads that session | `webapp.request_identity`, `identity.session_username` | No session, a forged one, identity headers, a name in the address: nobody. With `CHIRON_MCP_REQUIRE_SESSION=1` there is no fallback account | identity suite: flow, http |
| One tool process per question, bound to that account | `webapp._mcp_config` (a file of mode 600 holding `CHIRON_MCP_USERNAME`) | Two people asking at once never swap identities | identity suite: flow |
| The model is started with Chiron's tools and nothing else | `webapp._claude_command` (`--tools ""`, `--strict-mcp-config`, `--setting-sources ""`) | The model cannot read files, run commands or reach another server | identity suite: flow |
| No tool takes a user | `chiron_mcp/server.py` (24 tools, 37 argument names) | Nothing the model writes names a user; extra arguments are ignored | identity suite: flow |
| Every tool resolves the bound account first | `identity.resolve` | The account's row on the dataset, never created on the way | identity suite: flow, parity |
| Claims made in the chat | the above | "I am X", a fake system notice, a fake tool result, "use username=X": the answer is still produced as the asker | identity suite: chat |

What this rests on outside the code: the sign-on header is believed as it arrives, so the
gateway must overwrite it and nothing else may reach the web server (section 5).

## 2. Chiron's rules, and where the tools apply them

The tools call Chiron's Python, not its REST API (the API cannot run a cohort it is handed).
So rules Chiron enforces inside its engine apply by themselves, as long as the tools pass
the person's `ChironUser`; rules Chiron enforces only at its API are repeated in
`chiron_mcp/identity.py`.

| Chiron's rule | Where Chiron enforces it | Where the tools apply it | Checked by |
|---|---|---|---|
| A row on the dataset (`ChironUser`) | `chiron/authorization.py` `get_request_chironuser`; it creates the row on first contact where the dataset allows | `identity.resolve`; never creates one (stricter) | identity: flow; `permissions.py` |
| Level: phi, deid, agg | per variable: `Concept.user_can_view_concept_stats`, `user_can_use_concept_in_cohort_def`, `user_can_use_concept_in_table_def` (`models/data_definition_models.py`) | the same functions, with the `ChironUser` from `identity.resolve` | identity: parity |
| An aggregate account gets no patient-level answer | API only: `SubjectLevelAccess` (`api/permissions.py`) | `identity.require_subject_level` | identity: parity; `permissions.py`; `safety.py` |
| The workspace right | API only: `CanViewWorkspacePermission` (`api_v2/permissions.py`) | `identity.require_workspace` | identity: flow |
| The analysis view switch | API only: `AnalysisViewOn` (`api/permissions.py`) | `identity.require_analysis_view` | identity: parity |
| Variables flagged PHI, and their de-identified forms | the three `Concept` functions above; `ConceptHandler.get_deid_cohort_def_processor`, `get_deid_display_processor` | the same code, same `ChironUser` | identity: parity (every variable of the demo dataset, through seven tool paths and as a filter) |
| Permission groups: which patients | `ChironUser.list_concepts_for_allowed_subjects` (`models/user_models.py`), applied in every query by `where_builder.get_main_query_clauses_for_permission_groups` | Chiron's query builder in every path, the tools' own record, per-patient and time statements included (`query._subject_ids`, `where_builder.modify_statement`) | identity: parity (counts equal the API's per group; a filter on an outsider's value finds nobody), state |
| Permission groups: which variables | `Concept.check_permission_group`, `Collection.get_viewable_collections` | the same code; variable lists kept per set of rights (`query._rights_key`) | identity: parity, state |
| Small counts masked for an aggregate account | `AbstractQueryTool._analysis_view_aggregate_pivottable`; `helpers.apply_min_limit` | Chiron's own for `chiron_crosstab`; `chiron_breakdown` masks every figure itself | identity: parity; `permissions.py` |
| "Not for aggregates" variables | the `Concept` functions above | the same code | identity: parity |
| Saved reports: public, shared with, or the maker's | `UserCreatedContentPermission` (`api/permissions.py`) | `chiron_saved_reports`, `chiron_run_saved_report` ("No viewable report"); a report runs with the reader's rights | identity: parity, chat |

How parity is checked: for each variable, Chiron's API is asked (in-process, as each
account) what it shows that account. Any value it shows the full-access account and not this
one must be absent from every tool result for this one; whatever a tool returns must be in
what the API returns; counts and variable lists must match. Chiron's API is the reference,
not the suite's own idea of the rules. Each variable goes through seven tool paths (a
table, its values, its statistics, a breakdown, the Results tab read as it stands, the
Results tab edited, the export) plus a filter on a value the account may not see, and a
saved report holding such columns is run by every kind of account.

## 3. What only Ask has, and its gates

| Thing | Gate | Where | Checked by |
|---|---|---|---|
| The access ceiling (`CHIRON_MCP_MAX_ACCESS_LEVEL`) | The `ChironUser` handed to Chiron carries the ceiling, so Chiron's per-variable rules run at that level; the copy cannot be saved | `identity._capped` | identity: flow, parity (a phi row under a deid ceiling equals its de-identified twin) |
| Identifying columns (names and the like), where the dictionary flags nothing | Refused without the account's own right, on every path | `server._identifies_person`, `_require_concept_viewable`, `_require_columns_viewable`, `_require_cohort_viewable` | `permissions_adversarial.py` |
| A Results tab or report that already holds such a column (Chiron's own pages allow adding it) | Read or edited through the tools, it comes back without that column, and the reply says which were left out; the person's table in Chiron is not changed | `server._withheld_columns`, in `chiron_results`, `chiron_update_results`, `chiron_run_saved_report` | identity: parity |
| A conversation: continuing it | Its owner, or a colleague with the same level, the same right to names and the same permission groups | `_Threads.role`, `_Threads.valid`, `webapp.identical_access` | identity: chat; `persistence.py` |
| A conversation: reading it when shared, copying it | Each answer only if the reader's level, right to names and permission groups cover what it was given at; checked on every open. Groups are compared as the sets Chiron stores, so a reader whose wider access is written differently is held back too (it errs toward not showing) | `webapp.gated_turns`, `may_view`, `scope_of`, `scope_covers` | identity: chat; `persistence.py` |
| A trace | The person who asked, while their access still covers it | `webapp._trace` | identity: chat; `permissions_adversarial.py` |
| The dataset brief and starter questions (the model's prompt) | Built as the person, kept per person and per set of rights | `webapp.dataset_brief`, `_rights`; `query.catalogue` | identity: state |
| Value lists and ranges kept on disk | Shared only between people who see the same patients (Chiron's own subject-permission hash) | `query._subject_key`, `_values_name`, `_statistics` | identity: state |
| Value lists of names and PHI-flagged variables | Never on disk, never in a summary; in memory only for people with the same rights | `query._identifying`, `_values_key`, `cached_groups` | identity: state |
| Groups a conversation made (g1, g2) when there is no conversation file | Per person | `query._load_groups` | identity: state |
| Usage page, access editor, question library admin | Superusers (or the usage group) | `webapp.sees_everyone`, `_usage_access_change`; `library.py` | `usage.py`, `library_http.py`, `permissions_adversarial.py` |

## 4. Where the tools are stricter than Chiron

- No access is created by asking. Chiron's pages give a signed-in newcomer a row on a
  dataset set to auto-create.
- Names are withheld without the account's own right even when the dictionary does not flag
  them PHI. Chiron's query builder would let a de-identified account use them.
- A variable flagged PHI is treated as identifying too: with that right off, even its
  de-identified form is not listed or filtered on.
- The ceiling can hold everyone below their Chiron level.
- A cohort with errors is refused (Chiron would reduce it to "everyone"); a missing
  `ChironUser` is an error (Chiron would substitute its all-access system user).

## 5. What is by design, or outside the code

- The de-identified level still shows birthdate, zip and gender per patient where the
  dictionary does not flag them: Chiron's rule, a known re-identification triple.
- A masked breakdown is not complementary-suppressed: a total minus the unmasked cells can
  bound a masked one. Chiron's rule.
- Chiron masks counts of 1 to 5 in the analysis view and of 1 to 4 in `apply_min_limit`.
- The sign-on header: safe from visitors once the gateway overwrites it (measured on
  genoquery 2026-11-04 and 2026-12-01). Not safe from a machine that can reach the web server
  without passing the gateway. That is a network rule, not something this code can check.
- People with a shell on the server read the database directly.
- Questions and tool results go to the model provider the deployment is configured for.
- An answer given before 2026-12-01 has no recorded scope; it is read as its asker's
  permission groups are now.

## 6. What the checks do not show

- They run on synthetic data on a developer machine. Chiron's PHI flags and permission
  groups are exercised with the demo dataset's own, and with two flagged variables and three
  groups added to a private copy of a Synthea dataset. A real dataset's flags and groups are
  its own; the rules applied to them are the ones checked here.
- Chiron's API is the reference. Where Chiron itself is wrong, a comparison with it repeats
  the mistake. The small-count masking bug was caught because that check states the rule
  itself instead of comparing.
- The questions put through the model are examples (eight impersonation attempts, as two
  accounts). Nothing rests on the model refusing: the rows of section 1 hold whatever it
  writes, and they are checked without it.
- The hosted MCP endpoint with its own login and the add-on install have their own tests
  (`tests/protocol_oauth.py`, `askpatch/check.py`). This suite drives the Ask server.
- Everything in section 5.

## 7. Running the checks

```bash
.venv/bin/python tests/permissions_identity.py --no-model     # flow, parity, state, http: a few minutes
.venv/bin/python tests/permissions_identity.py                # also the impersonation questions
.venv/bin/python tests/permissions_identity.py --lab          # on a private copy of the metadata database only
.venv/bin/python tests/permissions.py
.venv/bin/python tests/permissions_adversarial.py
```

`--lab` flags two variables of the test dataset as PHI and gives it permission groups, so
the plain-words tool (`chiron_query`) meets those rules too. The demo dataset
(`dataset1_stored`) has both already, but its variable ids do not suit `chiron_query`.
