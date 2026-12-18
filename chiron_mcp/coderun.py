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

Settings (environment): CHIRON_MCP_CODE=1 switches the tool on; CHIRON_MCP_CODE_USERS, a
comma-separated list of usernames, keeps it to those people; CHIRON_MCP_CODE_SOCKET is the
runner's socket (runner.default_socket()); the web server gives each answer its folder in
CHIRON_MCP_CODE_DIR and its conversation in CHIRON_MCP_CODE_THREAD.
"""

from __future__ import annotations

import base64
import csv
import io
import json
import os
import re
import socket
import tarfile
import time
from pathlib import Path

from chiron_mcp import cells, figure, identity
from chiron_mcp.identity import AccessError

TABLES_MAX = 6                   # tables one run may ask for
DATA_ROWS = 300_000              # rows of one table
DATA_BYTES = 80 * 1024 * 1024    # bytes of all the tables
OUT_ROWS = 500                   # rows a table the code made may keep (Ask's records limit)
PRINTED_MAX = 20_000             # characters of printed output handed to the model
ERRORS_MAX = 6_000               # characters of error output handed to the model
SOCKET_SECONDS = 400             # the longest a run may take, waiting for its turn included

PATIENT_WORDS = {"patients", "patient", "subject", "subjects", "people", "persons", "demographics"}
FILE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
STORED = re.compile(r"^r[0-9]{1,3}-[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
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
    "that joins the tables (not a real id). `where`/`start_from` choose the patients as in chiron_query; "
    "without them, all patients.")


def enabled() -> bool:
    return os.environ.get("CHIRON_MCP_CODE") == "1"


def allowed(username: str | None) -> bool:
    """Whether this person may use the tool: everyone when no list is set, else the list."""
    names = [n.strip().lower() for n in (os.environ.get("CHIRON_MCP_CODE_USERS") or "").split(",") if n.strip()]
    return not names or str(username or "").lower() in names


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
    for spec in specs:
        if isinstance(spec, str):
            spec = {"of": spec}
        if not isinstance(spec, dict) or spec.get("of") in (None, "", {}):
            raise AccessError("Each table needs 'of'. " + HELP)
        unknown = sorted(set(spec) - {"of", "fields", "name", "latest", "earliest"})
        if unknown:
            raise AccessError(f"A table does not take {', '.join(map(repr, unknown))}. " + HELP)
        of = spec["of"]
        is_patients = isinstance(of, str) and of.strip().lower() in PATIENT_WORDS
        default_name = _file_for(of)
        if is_patients:
            got = query.code_patients(ident, S, ids, spec.get("fields"), DATA_ROWS)
            kind = "patients"
        else:
            fields = spec.get("fields")
            _refuse_identifying(ident, S, cu, query, of, fields)
            show = {"records": {"of": of, "limit": DATA_ROWS,
                                **({"fields": fields} if fields not in (None, "", []) else {}),
                                **{k: spec[k] for k in ("latest", "earliest") if spec.get(k) is not None}}}
            said: list[str] = []
            got = query._records(ident, S, cd, show, count, said, caps=(10 ** 9, 10 ** 9, DATA_ROWS), keys=True)
            # records' own notes are written for a chat answer; only what the data itself is
            # (dates as years for this account) carries over
            years = [n for n in said if "year" in n.lower() and "only" in n.lower()]
            if years:
                got["note"] = years[0]
            kind = got.get("of") or "records"
        name = _name(spec.get("name") or default_name, files)
        text = _csv(got["columns"], got["rows"], number)
        data = text.encode("utf-8")
        total += len(data)
        if total > DATA_BYTES:
            raise AccessError(f"The tables come to more than {DATA_BYTES // (1024 * 1024)} MB. Load fewer fields, "
                              "a narrower kind of record (a lab's name), or fewer patients.")
        files[name] = data
        item = {"file": f"in/{name}", "of": kind, "rows": len(got["rows"]),
                "columns": [column_name(c) for c in got["columns"]],
                "column_labels": dict(zip([column_name(c) for c in got["columns"]], got["columns"]))}
        if got.get("truncated"):
            item["cut"] = f"only the first {len(got['rows']):,} of {got.get('total', 0):,} rows"
            notes.append(f"{name} holds only the first {len(got['rows']):,} rows of {got.get('total', 0):,}: "
                         "narrow it (a lab's name, a date range) for all of them, and say so if it matters.")
        if got.get("note"):
            notes.append(f"{name}: {got['note']}")
        described.append(item)
    files["tables.json"] = json.dumps({"patients": count, "who": what, "tables": described}, indent=1).encode()

    # -- the run --------------------------------------------------------------------------------
    blob = io.BytesIO()
    with tarfile.open(fileobj=blob, mode="w") as tf:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(data), 0o644, int(time.time())
            tf.addfile(info, io.BytesIO(data))
    reply = _send({"language": lang, "code": code, "who": username, "dataset": dataset_id,
                   "thread": os.environ.get("CHIRON_MCP_CODE_THREAD") or ""}, blob.getvalue())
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


def _csv(columns: list, rows: list, number: dict) -> str:
    """A table as CSV: the patient's internal row id (first in every row) as this run's number."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    names: list[str] = []
    for c in columns:
        n, k = column_name(c), 2
        while n in names:
            n, k = f"{column_name(c)}_{k}", k + 1
        names.append(n)
    w.writerow(names)
    for r in rows:
        w.writerow([number.get(r[0], "")] + ["" if v is None else v for v in r[1:]])
    return buf.getvalue()


def _send(header: dict, blob: bytes) -> dict:
    path = socket_path()
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(SOCKET_SECONDS)
    try:
        s.connect(str(path))
    except OSError:
        s.close()
        raise AccessError("The code box is not running on this server right now, so code cannot run. "
                          "Say so, and answer what you can with chiron_query.") from None
    try:
        s.sendall(json.dumps(dict(header, input_bytes=len(blob))).encode("utf-8") + b"\n" + blob)
        buf = bytearray()
        while not buf.endswith(b"\n"):
            chunk = s.recv(1 << 20)
            if not chunk:
                break
            buf.extend(chunk)
            if len(buf) > 120 * 1024 * 1024:
                raise AccessError("The code box sent back too much.")
    except socket.timeout:
        raise AccessError("The code box did not answer in time.") from None
    finally:
        s.close()
    try:
        return json.loads(bytes(buf))
    except ValueError:
        raise AccessError("The code box sent back something unreadable.") from None


def _keep(files: list[dict]) -> tuple[str | None, list[dict], list[str]]:
    """Save a run's files with the answer (the web server's folder for it), applying Ask's
    rules: tables and text files keep at most OUT_ROWS rows; a table also gets the copy a
    download is given (cells.py); of an interactive chart only its figure is kept, cleaned
    (figure.py). Returns the run's id (r1, r2, ... within the answer), what was kept, and
    what was not and why (a page that is not a chart)."""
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
    n = 1 + max([int(p.name.split("-")[0][1:]) for p in d.iterdir() if STORED.match(p.name)] or [0])
    run_id = f"r{n}"
    kept, not_shown = [], []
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
        p = d / stored
        p.write_bytes(data)
        p.chmod(0o600)
        if kind == "table":
            # what a download gets: the table with every cell a spreadsheet would run marked
            # as text. Made here, once, in this answer's own process (cells.py).
            cells.keep_marked(p, data)
        item["stored"] = stored
        kept.append(item)
    return run_id, kept, not_shown


def runs_folder(root: Path, thread: str, key: str) -> Path:
    """Where one answer's files live: beside its trace, in the conversation's folder."""
    return Path(root) / thread / f"code-{key}"
