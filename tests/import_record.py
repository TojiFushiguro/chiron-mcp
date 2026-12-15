"""The bundle import writes Chiron's own record of the load (EtlLog), so a dataset copied in
with deploy/import-dataset.sh has a "Date of last import" on its Chiron page and Ask can say
when its data was loaded. Before 15 December 2026 such a copy had no record: Chiron's page
said "Unknown" and Ask said it had no record.

In-process against a scratch copy of Chiron's database (the lab's), with a made-up dataset
name whose rows are deleted afterwards; it never runs an import:

    source ask-permission-check/lab-env.sh && .venv/bin/python tests/import_record.py

Exit code 0 means every check held.
"""

import importlib.util
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("CHIRON_MCP_USERNAME", "demouser")

from chiron_mcp.bootstrap import ensure_django  # noqa: E402

ensure_django()
from chiron import models  # noqa: E402
from django.conf import settings  # noqa: E402
from django.utils import timezone as dj_tz  # noqa: E402

from chiron_mcp import query as Q  # noqa: E402

spec = importlib.util.spec_from_file_location("import_dataset", ROOT / "deploy" / "import_dataset.py")
I = importlib.util.module_from_spec(spec)
spec.loader.exec_module(I)

DS = "import-record-test"
fails: list[str] = []


def check(name: str, ok: bool, detail="") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}"[:260], flush=True)
    if not ok:
        fails.append(name)


def latest():
    return models.EtlLog.objects.filter(dataset=DS).order_by("-id").first()


def as_stored(aware: datetime) -> datetime:
    """How Chiron keeps a moment: with its zone, or as local time without one."""
    return aware if settings.USE_TZ else dj_tz.make_naive(aware)


models.EtlLog.objects.filter(dataset=DS).delete()
try:
    # the shell script's arguments
    sys.argv = ["import_dataset.py", f"/tmp/import/{DS}.json", "--replace", "--started", "2026-10-06T14:02:11Z",
                "--bundle", "synthea-10k.chiron.tar.gz"]
    check("--started is read", I._arg("--started") == "2026-10-06T14:02:11Z")
    check("--bundle is read", I._arg("--bundle") == "synthea-10k.chiron.tar.gz")
    sys.argv = ["import_dataset.py", f"/tmp/import/{DS}.json", "--started"]
    check("a flag with no value is none", I._arg("--started") is None)
    sys.argv = ["import_dataset.py", f"/tmp/import/{DS}.json"]
    check("no flags: none", I._arg("--started") is None and I._arg("--bundle") is None)
    check("a UTC time is read with its zone", I._when("2026-10-06T14:02:11Z") == datetime(2026, 10, 6, 14, 2, 11, tzinfo=timezone.utc))
    check("nonsense is none", I._when("yesterday") is None and I._when(None) is None and I._when("") is None)

    check("no record yet: Ask says so", Q.last_load(DS) is None, Q.last_load(DS))
    check("and Chiron's page would say Unknown", models.EtlLog.get_latest_record(DS) is None)
    stamp0 = Q._etl_stamp(DS)

    # a copy with a manifest that says where its data came from
    I.record_load(DS, I._when("2026-10-06T14:02:11Z"), "synthea-10k.chiron.tar.gz",
                  {"exported": "2026-10-05T21:40:00+00:00", "loaded": "2026-09-30"})
    log = latest()
    check("a record is written", log is not None)
    check("as a finished load", log.status == models.EtlLog.Status.ETL_COMPLETED and log.end_date is not None)
    check("started when the copy began coming in (as Chiron keeps times)",
          log.start_date == as_stored(datetime(2026, 10, 6, 14, 2, 11, tzinfo=timezone.utc)), log.start_date)
    check("the comment says it was a copy, from what, exported when, loaded where",
          all(w in log.comment for w in ("Copied in from synthea-10k.chiron.tar.gz", "no Chiron load ran here",
                                         "exported 2026-10-05", "last loaded on 2026-09-30")), log.comment)
    day = as_stored(datetime(2026, 10, 6, 14, 2, 11, tzinfo=timezone.utc)).date().isoformat()
    check("Ask now gives the date", Q.last_load(DS) == {"date": day, "finished": True}, Q.last_load(DS))
    check("Ask's words for the model", f"Data last loaded into Chiron: {day}" in Q.last_load_words(DS), Q.last_load_words(DS))
    check("Chiron's own page shows it", models.EtlLog.get_latest_record(DS).start_date.strftime("%Y-%m-%d") == day)
    check("Ask's saved value lists see a new load", Q._etl_stamp(DS) != stamp0, (stamp0, Q._etl_stamp(DS)))

    # an old bundle: no manifest fields, no start time, an odd file name
    I.record_load(DS, None, "../../etc/passwd x.tar.gz", {})
    log = latest()
    check("no start time: now", abs((dj_tz.now() - log.start_date).total_seconds()) < 60, log.start_date)
    check("an odd file name is made plain", "etc_passwd_x.tar.gz" in log.comment and "/" not in log.comment.split(" with ")[0],
          log.comment)
    check("no manifest: no made-up dates", "exported" not in log.comment and "last loaded" not in log.comment, log.comment)
    today = dj_tz.now().date().isoformat()
    check("each import is a load of its own (a re-import is the newest)", Q.last_load(DS)["date"] == today, Q.last_load(DS))

    # a clock ahead of the database's, or a start time from the future
    I.record_load(DS, datetime.now(timezone.utc) + timedelta(days=3), None, {})
    log = latest()
    check("a start in the future is now", log.start_date <= log.end_date, (log.start_date, log.end_date))
    check("no file name: 'a bundle'", "Copied in from a bundle" in log.comment, log.comment)
    # a naive start (no zone) is read as UTC
    I.record_load(DS, datetime(2026, 10, 6, 9, 0, 0), "b.tar.gz", {})
    check("a start with no zone is UTC", latest().start_date == as_stored(datetime(2026, 10, 6, 9, 0, tzinfo=timezone.utc)),
          latest().start_date)
    check("the newest load wins, whatever order they were written in", Q.last_load(DS)["date"] == today, Q.last_load(DS))
finally:
    n, _ = models.EtlLog.objects.filter(dataset=DS).delete()
    print(f"removed {n} test record(s)")
check("nothing left behind", not models.EtlLog.objects.filter(dataset=DS).exists())

print()
print(f"{len(fails)} failed" if fails else "all passed")
sys.exit(1 if fails else 0)
