"""Ask's code tool: Python or R on the person's own data, in a locked box.

`chiron_run_code` (server.py) calls run(). It

1. checks the code tool is on, for this person, in this conversation (not a group chat or
   someone else's conversation, yet), and that the account sees patient rows at all
   (an aggregate-only account never gets the tool: code on patient rows could undo the
   small-count masking);
2. chooses the patients as chiron_query does (`where`, `start_from`; all of them by
   default), with Chiron's own cohort engine and the permission clause;
3. builds the tables asked for through Chiron's own permission path: query._records for
   records and query.code_patients for the patients' own fields. Chiron's display
   processors apply (a PHI date is a year for a de-identified account), no field that
   identifies a person is ever included, whatever the names switch says, and each patient
   gets a number of this run's own instead of any id;
4. sends the tables and the code to the runner (runner.py), the only part that starts code
   boxes: no network, nobody, limits, deleted after;
5. keeps the files the code made with this answer (the web server shows them under the
   same checks as the answer), tables cut to Ask's records limit of 500 rows so code is
   never a way to download a whole dataset, and returns what the code printed. Of an
   interactive chart only the figure is kept (figure.py), as JSON for Ask's own page to
   draw: the page the run wrote is not kept, and no script of a run reaches a browser.

What is kept has a ceiling: one answer keeps at most ANSWER_BYTES from all its runs, and one
person's conversations at most CHIRON_MCP_CODE_KEEP_MB together (the web server works out
what the person has left when an answer starts). A file past either is not kept, and the
answer is told why; deleting a conversation frees its files.

A table is read from the database and written a part at a time (query._records hands its
rows on as it reads them), so what a table takes in memory is its text, not its rows: held
all at once they took about 1.1 MB for each 1,000 rows. One answer still builds its tables
at a time on a machine, and only while BUILD_MB is free, on the machine and under this
container's own limit where it has one: otherwise the run waits a little, then is refused
with words that say so. A table with more rows than DATA_ROWS ends with the last patient
whose rows all fit, and the code and the model are told how many patients it holds.

One answer runs code at most RUNS_MAX times. The model is told to make do with three; the
count here is the wall behind that, so an answer that keeps running code (talked into it by
something it read, or going round in circles) stops taking the box from everyone else.

Settings (environment): CHIRON_MCP_CODE=1 switches the tool on; CHIRON_MCP_CODE_USERS, a
comma-separated list of usernames, keeps it to those people; CHIRON_MCP_CODE_SOCKET is the
runner's socket (runner.default_socket()); CHIRON_MCP_CODE_KEEP_MB (512) is what one person's
conversations may keep from code; CHIRON_MCP_CODE_ROWS (1000000) is the most rows one table
may have, and CHIRON_MCP_CODE_BUILD_MB (300) the memory that must be free before tables are
built (0: never wait for memory); the web server gives each answer its folder in
CHIRON_MCP_CODE_DIR, its conversation in CHIRON_MCP_CODE_THREAD, the room the person has
left in CHIRON_MCP_CODE_ROOM and the machine's one lock for building tables in
CHIRON_MCP_CODE_LOCK.
"""

from __future__ import annotations

import base64
import contextlib
import csv
import io
import json
import os
import re
import socket
import tarfile
import threading
import time
from pathlib import Path

from chiron_mcp import cells, figure, identity
from chiron_mcp.identity import AccessError

def _setting(name: str, default: int, least: int = 0) -> int:
    try:
        return max(least, int(os.environ.get(name) or default))
    except ValueError:
        return default


TABLES_MAX = 6                   # tables one run may ask for
DATA_ROWS = _setting("CHIRON_MCP_CODE_ROWS", 1_000_000, 1_000)  # rows of one table
BUILD_MB = _setting("CHIRON_MCP_CODE_BUILD_MB", 300)            # memory free before tables are built
BUILD_WAIT = 60                  # seconds a run waits for its turn to build, and for that memory
DATA_BYTES = 80 * 1024 * 1024    # bytes of all the tables
TOO_BIG = (f"The tables come to more than {DATA_BYTES // (1024 * 1024)} MB. Load fewer fields, "
           "a narrower kind of record (a lab's name), or fewer patients.")
OUT_ROWS = 500                   # rows a table the code made may keep (Ask's records limit)
PRINTED_MAX = 20_000             # characters of printed output handed to the model
ERRORS_MAX = 6_000               # characters of error output handed to the model
SOCKET_SECONDS = 400             # the longest a run may take, waiting for its turn included
ANSWER_BYTES = 64 * 1024 * 1024  # bytes all the runs of one answer may keep
RUNS_MAX = 6                     # runs one answer may make (the model is told three)

PATIENT_WORDS = {"patients", "patient", "subject", "subjects", "people", "persons", "demographics"}
FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}\Z")
STORED = re.compile(r"r[0-9]{1,3}-[A-Za-z0-9][A-Za-z0-9._-]{0,79}\Z")
CHART_EXT = ".fig"               # a kept chart's figure; no run can make a file of this kind
# What is kept of a run's files, by the file's own ending (as runner.KINDS; decided here
# again, so nothing is kept because a reply merely says what it is).
KINDS = {".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image",
         ".csv": "table", ".tsv": "table", ".txt": "text", ".json": "text", ".md": "text", ".html": "page"}
PICTURES = {".png": (b"\x89PNG\r\n\x1a\n",), ".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",),
            ".gif": (b"GIF87a", b"GIF89a")}

HELP = (
    "chiron_run_code(dataset, language='python' or 'r', code, tables=[...], where=[...], start_from='g1'): "
    "`tables` lists the data to load, each a CSV file in the working folder's in/ folder, named after its 'of' "
    "as written ('condition' is in/condition.csv) or its 'name': "
    "{'of': 'patients', 'fields': ['gender', 'age', 'died', 'income']} (one row per patient; 'age' is worked "
    "out for each patient, never a birth date), or records as in "
    "chiron_query's records: {'of': 'condition'}, {'of': {'lab': 'HbA1c'}, 'fields': ['date', 'value', 'age']}, "
    "{'of': {'medication': 'any'}}; 'name' sets the file name. Every file has a 'patient' column, a number "
    "that joins the tables (not a real id). Names and coded values come in one spelling each, the most "
    "common one ('as_recorded': true keeps them as recorded). `where`/`start_from` choose the patients as "
    "in chiron_query; without them, all patients.")
# what a reply and tables.json list of one column's merged names; the rest are counted
NAMES_LISTED = 20
# a column with more distinct values than this is free text or ids, not names: left as it is
NAMES_MAX = 20_000


def enabled() -> bool:
    return os.environ.get("CHIRON_MCP_CODE") == "1"


def allowed(username: str | None) -> bool:
    """Whether this person may use the tool: everyone when no list is set, else the list."""
    names = [n.strip().lower() for n in (os.environ.get("CHIRON_MCP_CODE_USERS") or "").split(",") if n.strip()]
    return not names or str(username or "").lower() in names


def person_bytes() -> int:
    """The bytes one person's conversations may keep from code, all together."""
    try:
        mb = int(os.environ.get("CHIRON_MCP_CODE_KEEP_MB") or 512)
    except ValueError:
        mb = 512
    return max(1, mb) * 1024 * 1024


def kept_bytes(folders) -> int:
    """The bytes of files kept from code in these conversations' folders (each holds its
    answers' code-<key> folders)."""
    total = 0
    for folder in folders:
        try:
            runs = [d for d in Path(folder).iterdir() if d.is_dir() and d.name.startswith("code-")]
        except OSError:
            continue
        for d in runs:
            try:
                total += sum(f.stat().st_size for f in d.iterdir() if f.is_file())
            except OSError:
                continue
    return total


@contextlib.contextmanager
def _building():
    """This answer's turn to build its tables: one answer at a time on a machine (the lock
    the web server names; none outside it), and only while BUILD_MB of memory is free: on
    the machine, and under this container's own limit where it has one (runner.room_mb;
    a container held to 1.2 GB can run out while the machine has plenty). Several answers
    each building a big table at the same moment is what
    could leave a small server without memory; one after the other, each sees what the one
    before it took. A run waits up to BUILD_WAIT seconds, then is refused, and says why."""
    import fcntl

    from chiron_mcp import runner

    parent, deadline = os.getppid(), time.monotonic() + BUILD_WAIT

    def wait(why: str) -> None:
        if os.getppid() != parent:
            raise AccessError("The answer this run was for has ended.")
        if time.monotonic() >= deadline:
            raise AccessError(why)
        time.sleep(0.5)

    lock = None
    path = os.environ.get("CHIRON_MCP_CODE_LOCK")
    if path:
        try:
            lock = open(path, "a")
        except OSError:
            lock = None
    try:
        while lock is not None:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                wait("Other code runs are loading their data right now. Try again in a minute.")
        while BUILD_MB:
            free = runner.room_mb()
            if free is None or free >= BUILD_MB:
                break
            wait("The server is short of memory for a code run right now. Try again in a minute; a narrower "
                 "table (one lab's name, a date range, fewer fields) also needs less.")
        yield
    finally:
        if lock is not None:
            try:
                fcntl.flock(lock, fcntl.LOCK_UN)
            except OSError:
                pass
            lock.close()


def socket_path() -> Path:
    from chiron_mcp import runner

    return Path(os.environ.get("CHIRON_MCP_CODE_SOCKET") or runner.default_socket())


def _language(text) -> str:
    n = str(text or "").strip().lower()
    if n in ("python", "py", "python3"):
        return "python"
    if n in ("r", "rlang", "r-lang"):
        return "r"
    raise AccessError("language is 'python' or 'r'.")


_RUNS: dict[str, list[int]] = {}     # an answer's folder: [runs it has made, its last run's number]
_RUNS_LOCK = threading.Lock()        # two runs asked for at the same moment still get their own numbers


def _a_run() -> None:
    """Count one more run of this answer, as its data is about to be built; the run past
    RUNS_MAX is refused. (A call refused before that, for a condition that matches nobody or
    a table it may not have, cost little and is not counted.) An answer is known by the
    folder the web server gave it. A tool server started for anything else (people's own
    MCP clients) has none: it keeps no files, and its runs are not one answer's to count."""
    folder = os.environ.get("CHIRON_MCP_CODE_DIR")
    if not folder:
        return
    with _RUNS_LOCK:
        count = _RUNS.setdefault(folder, [0, 0])
        if count[0] >= RUNS_MAX:
            raise AccessError(f"This answer has used all its code runs ({RUNS_MAX}). Answer from the runs so far, and "
                              "say what could not be worked out.")
        count[0] += 1


def run(dataset: str, language: str, code: str, tables: list | None = None, where: list | None = None,
        match: str = "all", start_from: str | None = None) -> dict:
    from chiron_mcp import query
    from chiron_mcp import server as S

    if not enabled():
        raise AccessError("The code tool is off on this server.")
    if os.environ.get("CHIRON_MCP_GROUP_LEVEL"):
        raise AccessError("Code does not run in group chats or in someone else's conversation yet; "
                          "it runs in a person's own conversations.")
    lang = _language(language)
    if not isinstance(code, str) or not code.strip():
        raise AccessError("No code. Pass the program in `code`.")
    if len(code) > 100_000:
        raise AccessError("The code is too long (over 100,000 characters).")

    dataset_id = query.resolve_dataset(dataset)
    ident = identity.resolve(dataset_id)
    identity.require_workspace(ident)
    identity.require_subject_level(ident)  # aggregate-only accounts never run code
    query.require_variables(ident)
    username = identity.bound_username()
    if not allowed(username):
        raise AccessError("This account may not run code here; an admin can switch it on.")

    # -- the patients ---------------------------------------------------------------------------
    base, base_text = [], None
    if start_from and query._is_report_ref(start_from):
        rep = query.find_report(S, dataset_id, start_from)
        base, base_text = rep.get("cohort_def") or [], f"report {rep['name']!r}"
    elif start_from:
        g = query.get_group(start_from)
        if g.get("dataset_id") != dataset_id:
            raise AccessError(f"Group {start_from} is on {g.get('dataset_id')}, not {dataset_id}.")
        base, base_text = g["cohort_def"], f"{start_from}: {g.get('label') or g.get('what')}"
    if where is not None and not isinstance(where, list):
        where = [where]
    clauses = [query.parse_condition(ident, c) for c in (where or [])]
    if str(match or "all").strip().lower() == "any" and len(clauses) > 1:
        merged = query._merge_any(clauses)
        if merged is None:
            raise AccessError("Either/or across different kinds of record: make that group with chiron_query "
                              "(match='any') first, then pass start_from with its group.")
        clauses = [merged]
    cd = query.build(ident, clauses, base)
    if cd:
        S._validated_cohort(ident, cd)
    count = S._count(ident, cd)
    what = query.describe(ident, cd) if cd else "all patients in the dataset this account may see"
    if not count:
        return {"ok": False, "patients": 0, "what_was_counted": what,
                "problem": "No patients match, so the code was not run. Check the conditions with chiron_query."}
    cu = identity.checked_chironuser(ident)
    ids = sorted(query._cohort_ids(cu, cd))
    number = {rid: i + 1 for i, rid in enumerate(ids)}

    # -- the tables -----------------------------------------------------------------------------
    specs = tables if isinstance(tables, list) else ([tables] if tables else [{"of": "patients"}])
    if len(specs) > TABLES_MAX:
        raise AccessError(f"At most {TABLES_MAX} tables in one run.")
    files: dict[str, bytes] = {}
    described: list[dict] = []
    notes: list[str] = []
    total = 0
    _a_run()
    with _building():
        for spec in specs:
            if isinstance(spec, str):
                spec = {"of": spec}
            if not isinstance(spec, dict) or spec.get("of") in (None, "", {}):
                raise AccessError("Each table needs 'of'. " + HELP)
            unknown = sorted(set(spec) - {"of", "fields", "name", "latest", "earliest", "as_recorded"})
            if unknown:
                raise AccessError(f"A table does not take {', '.join(map(repr, unknown))}. " + HELP)
            of = spec["of"]
            is_patients = isinstance(of, str) and of.strip().lower() in PATIENT_WORDS
            name = _name(spec.get("name") or _file_for(of), files)
            as_recorded = str(spec.get("as_recorded")).strip().lower() in ("true", "1", "yes")
            table = _Table(ident, query, number, as_recorded, DATA_BYTES - total)
            if is_patients:
                got = query.code_patients(ident, S, ids, spec.get("fields"), DATA_ROWS)
                kind = "patients"
                table.take(got["columns"], got.get("vars"), got.pop("rows"))
            else:
                fields = spec.get("fields")
                _refuse_identifying(ident, S, cu, query, of, fields)
                show = {"records": {"of": of, "limit": DATA_ROWS,
                                    **({"fields": fields} if fields not in (None, "", []) else {}),
                                    **{k: spec[k] for k in ("latest", "earliest") if spec.get(k) is not None}}}
                said: list[str] = []
                got = query._records(ident, S, cd, show, count, said, caps=(10 ** 9, 10 ** 9, DATA_ROWS), keys=True,
                                     sink=table.take)
                # records' own notes are written for a chat answer; only what the data itself is
                # (dates as years for this account) carries over
                years = [n for n in said if "year" in n.lower() and "only" in n.lower()]
                if years:
                    got["note"] = years[0]
                kind = got.get("of") or "records"
            data = table.data(got["columns"])
            total += len(data)
            files[name] = data
            merged, unread = table.names.report() if table.names else ([], [])
            item = {"file": f"in/{name}", "of": kind, "rows": table.rows, "patients": table.patients,
                    "columns": [column_name(c) for c in got["columns"]],
                    "column_labels": dict(zip([column_name(c) for c in got["columns"]], got["columns"]))}
            if got.get("truncated") and is_patients:
                item["cut"] = f"only the first {table.rows:,} of {got.get('total', 0):,} rows"
                notes.append(f"{name} holds only the first {table.rows:,} rows of {got.get('total', 0):,}: "
                             "narrow it (a lab's name, a date range) for all of them, and say so if it matters.")
            elif got.get("truncated"):
                have, whole = int(got.get("patients") or 0), int(got.get("total") or 0)
                narrow = "narrow the table: a lab's name, a date range, or 'latest' or 'earliest' N per patient."
                if not table.rows:
                    item["cut"] = f"no rows: the first patient alone has more than a table takes ({whole:,} rows in all)"
                    notes.append(f"{name} has no rows: a table takes {DATA_ROWS:,} rows and ends with a whole patient, "
                                 f"and the first patient alone has more ({whole:,} rows in all, for {have:,} patients). "
                                 "Work nothing out from it, and say so; then " + narrow)
                else:
                    those = "that one patient" if table.patients == 1 else f"those {table.patients:,} patients"
                    item["cut"] = (f"every row of {table.patients:,} of the {have:,} patients who have any "
                                   f"({table.rows:,} of {whole:,} rows)")
                    notes.append(f"{name} holds every row of {table.patients:,} of the {have:,} patients who have any: "
                                 f"{table.rows:,} of {whole:,} rows (a table takes {DATA_ROWS:,} and ends with a whole "
                                 f"patient). What the code works out from it is for {those} only: "
                                 "say so in the answer's first sentence, with both figures. For all of them, " + narrow)
            if got.get("note"):
                notes.append(f"{name}: {got['note']}")
            if merged:
                item["spellings_merged"] = merged
                notes.append(f"{name}: a name or coded value recorded in more than one spelling is given in its most "
                             "common one, as Ask's own counts do (" + ", ".join(
                                 f"{m['column']}: {m['rows']:,} row{'s' if m['rows'] != 1 else ''}" for m in merged)
                             + "; listed under spellings_merged). Match a name exactly as the table has it.")
            if unread:
                notes.append(f"{name}: the spellings in {', '.join(unread)} could not be merged, so those are as "
                             "recorded. Match them loosely (lower case, the start of the name) and say so.")
            if as_recorded:
                item["as_recorded"] = True
            empty = {column_name(c): n for c, n in zip(got["columns"], table.empty) if n}
            if empty:
                item["empty"] = empty
            per = None if is_patients else next((k for k in ("latest", "earliest") if spec.get(k) is not None), None)
            if per and empty.get("value"):
                # "latest" is the latest record, also when it carries no value: a figure from
                # it then leaves those patients out, though they may have an earlier value
                notes.append(f"{name}: {empty['value']:,} of these {per} records have no value. For each patient's {per} "
                             f"record that has one, load a few per patient ('{per}': 3), drop the rows with no value "
                             f"and keep the {'newest' if per == 'latest' else 'oldest'} by date.")
            described.append(item)
    files["tables.json"] = json.dumps({"patients": count, "who": what, "tables": described}, indent=1).encode()

    # -- the run --------------------------------------------------------------------------------
    blob = io.BytesIO()
    with tarfile.open(fileobj=blob, mode="w") as tf:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(data), 0o644, int(time.time())
            tf.addfile(info, io.BytesIO(data))
    files.clear()                # the tar holds them now: not held twice while the run waits
    reply = _send({"language": lang, "code": code, "who": username, "dataset": dataset_id,
                   "thread": os.environ.get("CHIRON_MCP_CODE_THREAD") or ""}, blob.getbuffer())
    if reply.get("refused") or reply.get("error"):
        return {"ok": False, "problem": "The code box refused the run: " + str(reply.get("refused") or reply.get("error"))}

    run_id, kept, not_shown = _keep(reply.get("files") or [])
    printed = reply.get("stdout") or ""
    errors = reply.get("stderr") or ""
    out = {
        "ok": bool(reply.get("ok")), "run": run_id, "language": lang,
        "exit": reply.get("exit"), "seconds": reply.get("seconds"),
        "printed": printed[:PRINTED_MAX] + ("\n[... cut]" if len(printed) > PRINTED_MAX or reply.get("stdout_cut") else ""),
        "patients": count, "what_was_counted": what, "data": described,
        "files": kept,
    }
    if base_text:
        out["started_from"] = base_text
    if errors.strip() and (not reply.get("ok") or len(errors) < 2_000):
        out["errors"] = errors[-ERRORS_MAX:]
    if reply.get("problem"):
        out["problem"] = reply["problem"]
    if reply.get("not_kept") or not_shown:
        out["not_kept"] = list(reply.get("not_kept") or []) + not_shown
    if notes:
        out["notes"] = notes
    out["how_to_answer"] = (
        "Answer from `printed` (and the files): give the main figure first, say which test or method was "
        "used and why, and how many patients it covers (patients). The page shows the code, the output and "
        "the files under your answer, so do not paste the code or long tables into the answer. If it failed, "
        "fix the code and run it again (the error is in `errors` or `problem`).")
    return out


def _count_empty(counts: list, rows: list) -> None:
    """Add to `counts`, a column at a time, the rows that have no value there (the patient's
    own number, the first column, is never counted)."""
    for row in rows:
        for i in range(1, min(len(row), len(counts))):
            if row[i] is None or row[i] == "":
                counts[i] += 1


def _empty(columns: list, rows: list) -> dict:
    """How many rows have no value in each column that has such rows. A patient with no
    recorded gender is in no group of a groupby and fails every comparison without a word,
    so what the code and the model are told about a table says how many there are."""
    counts = [0] * len(columns)
    _count_empty(counts, rows)
    return {column_name(columns[i]): n for i, n in enumerate(counts) if n}


class _Names:
    """Gives every name and coded value of a table in its most common spelling ("Asthma" for
    "ASTHMA", "asthma" and the cut-off "Asthm"), as Ask's own counts and breakdowns do, so
    code that matches a name finds every patient recorded under it: a model writes
    `condition == "Essential hypertension"` far more often than a match on every spelling.
    The groups are the very ones chiron_query uses (query._groups: the variable's recorded
    values as this account sees them, over the whole dataset, kept until the data is next
    loaded), so a figure worked out in code agrees with a count.

    A table comes a part at a time. What a column is (names to merge, or free text and ids
    to leave alone) is decided once, at the first part that has values in it, and holds for
    the whole table; a column's groups are looked up once."""

    def __init__(self, ident, query):
        self.ident, self.query = ident, query
        self.cols: dict[int, dict] = {}     # column number: its name, the label of each other spelling, what was merged
        self.left: set[int] = set()         # columns left as recorded
        self.unread: list[str] = []         # ... because their spellings could not be read

    def apply(self, columns: list, vars_: list | None, rows: list) -> None:
        """Change `rows` in place."""
        if not rows:
            return
        for i, var in enumerate(vars_ or []):
            if i in self.left:
                continue
            col = self.cols.get(i)
            if col is None:
                if var is None or getattr(var, "kind", None) not in ("category", "text") or self.query._identifying(var):
                    self.left.add(i)    # a date, a number; an id or a postcode is not a name (no table holds one anyway)
                    continue
                values = set()
                for row in rows:
                    if isinstance(row[i], str):
                        values.add(row[i])
                        if len(values) > NAMES_MAX:
                            break
                if not values:
                    continue            # nothing to go by yet: a later part decides
                if len(values) > NAMES_MAX:
                    self.left.add(i)
                    continue
                column = column_name(columns[i])
                try:
                    groups, _counts = self.query._groups(self.ident, var)
                except Exception:  # noqa: BLE001  (a lookup that failed must not fail the run: said instead)
                    self.unread.append(column)
                    self.left.add(i)
                    continue
                col = self.cols[i] = {"column": column, "rows": 0, "seen": {},
                                      "label_of": {str(v): g["label"] for g in groups if len(g["values"]) > 1
                                                   for v in g["values"] if str(v) != g["label"]}}
            label_of, seen = col["label_of"], col["seen"]
            if not label_of:
                continue
            for row in rows:
                v = row[i]
                label = label_of.get(v) if isinstance(v, str) else None
                if label is not None:
                    row[i] = label
                    col["rows"] += 1
                    spellings = seen.setdefault(label, {})
                    spellings[v] = spellings.get(v, 0) + 1

    def report(self) -> tuple[list[dict], list[str]]:
        """What was merged, a column at a time, for tables.json and the reply, and the columns
        whose spellings could not be read (left as recorded; the reply says so)."""
        merged: list[dict] = []
        for i in sorted(self.cols):
            col = self.cols[i]
            if not col["rows"]:
                continue
            seen = col["seen"]
            by_rows = sorted(seen, key=lambda label: (-sum(seen[label].values()), label))
            one = {"column": col["column"], "rows": col["rows"],
                   "names": {label: sorted(seen[label]) for label in by_rows[:NAMES_LISTED]}}
            if len(by_rows) > NAMES_LISTED:
                one["more_names"] = len(by_rows) - NAMES_LISTED
            merged.append(one)
        return merged, list(self.unread)


def _one_spelling(ident, query, got: dict) -> tuple[list[dict], list[str]]:
    """A whole table at once (see _Names). Changes got["rows"] in place."""
    names = _Names(ident, query)
    names.apply(got.get("columns") or [], got.get("vars"), got.get("rows") or [])
    return names.report()


class _Table:
    """One table on its way to the box. Its rows come a part at a time, and each part is
    finished at once: names in one spelling, each patient's internal id swapped for this
    run's number, the text made and the rows let go. What a table takes in memory is then
    its text, never its rows."""

    def __init__(self, ident, query, number: dict, as_recorded: bool, room: int):
        self.number, self.room = number, room       # room: the bytes this table may come to
        self.names = None if as_recorded else _Names(ident, query)
        self.parts: list[bytes] = []
        self.size = self.rows = self.patients = 0
        self.empty: list[int] = []                  # rows with no value, a column at a time
        self._before = object()                     # the patient of the row before: a patient's rows come together

    def take(self, columns: list, vars_: list | None, rows: list) -> None:
        if not self.empty:
            self.empty = [0] * len(columns)
        if self.names is not None:
            self.names.apply(columns, vars_, rows)
        _count_empty(self.empty, rows)
        self._add(_csv(columns, rows, self.number, header=not self.parts))
        self.rows += len(rows)
        for r in rows:
            if r[0] != self._before:
                self._before = r[0]
                self.patients += 1

    def _add(self, text: str) -> None:
        data = text.encode("utf-8")
        self.size += len(data)
        if self.size > self.room:
            raise AccessError(TOO_BIG)
        self.parts.append(data)

    def data(self, columns: list) -> bytes:
        """The table as one CSV file: its header alone when it has no rows."""
        if not self.parts:
            self.empty = [0] * len(columns)
            self._add(_csv(columns, [], self.number))
        data, self.parts = b"".join(self.parts), []
        return data


def _refuse_identifying(ident, S, cu, query, of, fields) -> None:
    """A records field that identifies a person (a name, an id, an address, a postcode) is never
    given to code; records refuse what this account may not see anyway."""
    if fields in (None, "", []) or isinstance(fields, str):
        return
    try:
        coll, _clause = query._record_target(ident, of, "records", query.RECORDS_HELP)
    except AccessError:
        return  # _records says why, in its own words
    for f in fields:
        if query.D.norm(str(f)) in query.AGE_WORDS:
            continue
        for where in (coll, "subject"):
            try:
                var = query.resolve_field(ident, str(f), where)
            except AccessError:
                continue
            if query._identifying(var):
                raise AccessError(f"{var.label()} identifies people, so it is never given to code.")
            break


def _file_for(of) -> str:
    """A table's file, named after its `of` exactly as the model wrote it ("condition" is
    in/condition.csv, "patients" in/patients.csv, {"lab": "HbA1c"} in/lab.csv): the code it
    writes in the same call reads the name it would expect."""
    if isinstance(of, dict) and of:
        of = next(iter(of))
    base = re.sub(r"[^a-z0-9]+", "_", str(of or "").strip().lower()).strip("_")
    return (base or "table") + ".csv"


def _name(asked: str, taken: dict) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", str(asked).strip()).strip("._-") or "table"
    if not stem.lower().endswith(".csv"):
        stem += ".csv"
    stem = stem[:70]
    name, n = stem, 2
    while name in taken or name in ("tables.json", "main.py", "main.R"):
        name = stem[:-4] + f"_{n}.csv"
        n += 1
    return name


def column_name(label: str) -> str:
    """A column's name in the CSV: its label in lower case with underscores ("diagnosis date"
    becomes diagnosis_date), so it reads the same in pandas and in R."""
    return re.sub(r"[^a-z0-9]+", "_", str(label).strip().lower()).strip("_") or "column"


def _csv(columns: list, rows: list, number: dict, header: bool = True) -> str:
    """A table as CSV: the patient's internal row id (first in every row) as this run's number.
    `header` False: the rows alone, for a part after the first."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    names: list[str] = []
    for c in columns:
        n, k = column_name(c), 2
        while n in names:
            n, k = f"{column_name(c)}_{k}", k + 1
        names.append(n)
    if header:
        w.writerow(names)
    for r in rows:
        w.writerow([number.get(r[0], "")] + ["" if v is None else v for v in r[1:]])
    return buf.getvalue()


def where(thread: str) -> dict | None:
    """Whether this conversation's code is in the box or still waiting its turn, as the
    runner says (for the page's "Waiting for the code box"); None when it cannot be asked."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(1.0)
    try:
        s.connect(str(socket_path()))
        s.sendall(json.dumps({"where": True, "thread": thread, "input_bytes": 0}).encode("utf-8") + b"\n")
        buf = bytearray()
        while not buf.endswith(b"\n") and len(buf) < 65536:
            chunk = s.recv(4096)
            if not chunk:
                break
            buf.extend(chunk)
        got = json.loads(bytes(buf))
        return got if isinstance(got, dict) and got.get("ok") is True else None
    except (OSError, ValueError):
        return None
    finally:
        s.close()


def _send(header: dict, blob) -> dict:
    path = socket_path()
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(SOCKET_SECONDS)
    try:
        s.connect(str(path))
    except OSError:
        s.close()
        raise AccessError("The code box is not running on this server right now, so code cannot run. "
                          "Say so, and answer what you can with chiron_query.") from None
    parent, deadline = os.getppid(), time.monotonic() + SOCKET_SECONDS
    buf = bytearray()
    try:
        try:
            s.sendall(json.dumps(dict(header, input_bytes=len(blob))).encode("utf-8") + b"\n")
            if blob:
                s.sendall(blob)
        except socket.timeout:
            raise
        except OSError:
            pass    # the runner hung up while the data was on its way; why is in what it sent first
        s.settimeout(1.0)
        while not buf.endswith(b"\n"):
            try:
                chunk = s.recv(1 << 20)
            except socket.timeout:
                if os.getppid() != parent:
                    # the program this answer ran in is gone (stopped, or it ended): hang up,
                    # so the runner stops the box and the next person's run goes in
                    raise AccessError("The answer this run was for has ended.") from None
                if time.monotonic() >= deadline:
                    raise
                continue
            except OSError:
                break
            if not chunk:
                break
            buf.extend(chunk)
            if len(buf) > 120 * 1024 * 1024:
                raise AccessError("The code box sent back too much.")
    except socket.timeout:
        raise AccessError("The code box did not answer in time.") from None
    finally:
        s.close()
    if not buf:
        raise AccessError("The code box hung up without an answer. Try again in a minute.")
    try:
        return json.loads(bytes(buf))
    except ValueError:
        raise AccessError("The code box sent back something unreadable.") from None


def _keep(files: list[dict]) -> tuple[str | None, list[dict], list[str]]:
    """Save a run's files with the answer (the web server's folder for it), applying Ask's
    rules: tables and text files keep at most OUT_ROWS rows; a table also gets the copy a
    download is given (cells.py); of an interactive chart only its figure is kept, cleaned
    (figure.py). Returns the run's id (r1, r2, ... within the answer: every run has its own,
    also one that kept nothing), what was kept, and what was not and why (a page that is not
    a chart)."""
    folder = os.environ.get("CHIRON_MCP_CODE_DIR")
    if not folder:
        return None, [{"name": f.get("name"), "kind": f.get("kind"), "kept": False,
                       "why": "this server keeps no files from code"} for f in files], []
    d = Path(folder)
    d.mkdir(parents=True, exist_ok=True)
    try:
        d.chmod(0o700)
    except OSError:
        pass
    # a number of its own for every run of the answer, whether or not the run kept a file
    with _RUNS_LOCK:
        count = _RUNS.setdefault(folder, [0, 0])
        count[1] = n = max(count[1] + 1, 1 + max([int(p.name.split("-")[0][1:]) for p in d.iterdir() if STORED.match(p.name)] or [0]))
    run_id = f"r{n}"
    kept, not_shown = [], []
    # what this answer may still keep: an answer's own ceiling, and what the person has left
    try:
        person = max(0, int(os.environ["CHIRON_MCP_CODE_ROOM"]))
    except (KeyError, ValueError):
        person = None

    def in_folder() -> int:
        return sum(p.stat().st_size for p in d.iterdir() if p.is_file())

    have = in_folder()
    for f in files:
        name = str(f.get("name") or "")
        ext = name[name.rfind("."):].lower() if "." in name else ""
        kind = KINDS.get(ext)
        if not FILE_NAME.match(name) or kind is None:
            continue
        data = base64.b64decode(f.get("data") or "")
        item = {"name": name, "kind": kind, "bytes": len(data)}
        stored = f"{run_id}-{name}"
        if kind in ("table", "text"):
            text = data.decode("utf-8", "replace")
            lines = text.splitlines()
            limit = OUT_ROWS + (1 if kind == "table" else 0)  # a table's header line is extra
            if len(lines) > limit:
                text = "\n".join(lines[:limit]) + "\n"
                item["cut"] = (f"{OUT_ROWS} of {len(lines) - (1 if kind == 'table' else 0):,} "
                               f"{'rows' if kind == 'table' else 'lines'} kept (Ask's limit for files made by code)")
            data = text.encode("utf-8")
            item["bytes"] = len(data)
            if kind == "table":
                item["rows"] = max(0, min(len(lines) - 1, OUT_ROWS))
        elif kind == "page":
            # an interactive chart: only its figure is kept, as JSON for Ask's own page to
            # draw. The page the run wrote (and every script in it) stops here.
            try:
                doc = figure.from_page(data)
            except figure.NotAFigure as why:
                not_shown.append(f"{name}: {why}")
                continue
            data = figure.dumps(doc)
            item.update(kind="chart", bytes=len(data), **figure.summary(doc))
            if doc["left_out"]:
                item["left_out"] = doc["left_out"]
            stem, n = name[:name.rfind(".")], 2
            stored = f"{run_id}-{stem}{CHART_EXT}"
            while (d / stored).exists():  # chart.html beside chart.HTML
                stored, n = f"{run_id}-{stem[:70]}-{n}{CHART_EXT}", n + 1
        elif not data.startswith(PICTURES[ext]):
            not_shown.append(f"{name}: not a {ext[1:].upper()} picture (the file does not start as one)")
            continue
        cost = len(data) * (2 if kind == "table" else 1)      # a table is kept twice (see below)
        if have + cost > ANSWER_BYTES:
            not_shown.append(f"{name}: not kept. This answer's files have reached the "
                             f"{ANSWER_BYTES // (1024 * 1024)} MB one answer may keep.")
            continue
        if person is not None and have + cost > person:
            not_shown.append(f"{name}: not kept. This person's conversations have reached the "
                             f"{person_bytes() // (1024 * 1024)} MB of files from code they may keep; "
                             "deleting conversations they no longer need frees space. Say so.")
            continue
        p = d / stored
        p.write_bytes(data)
        p.chmod(0o600)
        if kind == "table":
            # what a download gets: the table with every cell a spreadsheet would run marked
            # as text. Made here, once, in this answer's own process (cells.py).
            cells.keep_marked(p, data)
        have = in_folder()
        item["stored"] = stored
        kept.append(item)
    return run_id, kept, not_shown


def runs_folder(root: Path, thread: str, key: str) -> Path:
    """Where one answer's files live: beside its trace, in the conversation's folder."""
    return Path(root) / thread / f"code-{key}"
