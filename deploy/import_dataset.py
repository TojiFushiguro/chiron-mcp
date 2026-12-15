"""Register an exported dataset's data dictionary, grant the demo accounts, and write
Chiron's own record of the load.

Runs inside the chiron container, after deploy/import-dataset.sh has restored the
warehouse schema:  python /app/deploy/import_dataset.py /tmp/import/synthea-10k.json
[--replace] [--started 2026-10-06T14:02:11Z] [--bundle synthea-10k.chiron.tar.gz]

The accounts get the level their names promise (demouser deid, agguser agg, admin phi)
explicitly. Left to Chiron, the first visit would create a grant at the dataset's
auto-access level, which is phi on some datasets.

Chiron's own loads (chiron_run_etl) each write a record of the load (EtlLog): the dataset
page's "Date of last import" comes from it, and so does Ask's answer to when the data was
loaded. A copy restored straight into the database ran no load here, so it had no record:
its page said "Unknown" and Ask said it had no record. One is written here, for when the copy
came in, once the data is in.
"""

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from chiron_mcp.bootstrap import ensure_django

ensure_django()

from django.core.management import call_command  # noqa: E402

from chiron import models  # noqa: E402

LEVELS = {"demouser": "deid", "agguser": "agg", "admin": "phi"}


def _arg(name: str) -> str | None:
    """The value after --name on the command line, if any."""
    args = sys.argv[2:]
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else None


def _when(text: str | None) -> datetime | None:
    """A timestamp from the shell script ('2026-10-06T14:02:11Z'), or None."""
    try:
        return datetime.fromisoformat(str(text).strip().replace("Z", "+00:00")) if text else None
    except ValueError:
        return None


def record_load(unique_id: str, started: datetime | None, bundle: str | None, manifest: dict) -> None:
    """Chiron's record that this dataset's data was loaded: started when the copy began
    coming in, finished now, with a comment saying it was a copy and where from. Each
    import writes one, as each of Chiron's own loads does (the warehouse is replaced every
    time)."""
    from django.conf import settings
    from django.utils import timezone as dj_tz

    now = dj_tz.now()
    if started is None:
        start = now
    else:
        # the shell script's times are UTC; a Chiron without time zones keeps local times,
        # as its own loads do, so the date on its page is the local one
        start = started if dj_tz.is_aware(started) else started.replace(tzinfo=timezone.utc)
        if not settings.USE_TZ:
            start = dj_tz.make_naive(start)
    if start > now:
        start = now
    name = re.sub(r"[^A-Za-z0-9._-]", "_", bundle or "")[:120] or "a bundle"
    bits = [f"Copied in from {name} with deploy/import-dataset.sh: the warehouse was restored, no Chiron load "
            "ran here"]
    if manifest.get("exported"):
        bits.append(f"exported {str(manifest['exported'])[:40]}")
    if manifest.get("loaded"):
        bits.append(f"its data was last loaded on {str(manifest['loaded'])[:20]} where it was exported")
    log = models.EtlLog.objects.create(
        dataset=unique_id, start_date=start, end_date=now, status=models.EtlLog.Status.ETL_COMPLETED,
        tracking_subject_matching=False, using_staging=False, abbreviated_load=False,
        comment="; ".join(bits) + ".")
    print(f"      recorded the load (Chiron's 'Date of last import': {log.start_date:%m/%d/%Y})")


def main() -> int:
    path = Path(sys.argv[1])
    unique_id = path.stem
    if not re.fullmatch(r"[A-Za-z0-9_-]+", unique_id):
        print(f"Refusing: {unique_id!r} is not a plain dataset name.")
        return 1
    replace = "--replace" in sys.argv
    started = _when(_arg("--started"))
    bundle = _arg("--bundle")
    try:
        manifest = json.loads(path.with_name(f"{unique_id}.manifest.json").read_text())
    except (OSError, ValueError):
        manifest = {}

    existing = models.Dataset.objects.filter(unique_id=unique_id).first()
    if existing and not replace:
        print(f"      {unique_id} is already registered; kept its data dictionary "
              "(pass --replace to reload it)")
    else:
        call_command("chiron_restore_dataset", path.name, backup_dir=str(path.parent),
                     overwrite=bool(existing), verbosity=0)
        print(f"      registered {unique_id}")
    oDataset = models.Dataset.objects.get(unique_id=unique_id)
    # the data and its dictionary are in: the load happened, whatever the grants below find
    record_load(unique_id, started, bundle, manifest if isinstance(manifest, dict) else {})

    from django.contrib.auth import get_user_model

    for username, level in LEVELS.items():
        user = get_user_model().objects.filter(username=username).first()
        if not user:
            continue
        cu, _ = models.ChironUser.objects.get_or_create(user=user, dataset=oDataset)
        cu.access_level = level
        cu.can_view_workspace = True
        cu.can_view_subject_details = False
        cu.save()
        for oDefault in models.DefaultPermissionGroup.objects.filter(dataset=oDataset):
            cu.permission_groups.add(oDefault.permission_group)
        print(f"      {username}: {level}")

    from chiron.query_engine import get_querytool
    from chiron_mcp import identity

    granted = [u for u in LEVELS if get_user_model().objects.filter(username=u).exists()]
    if not granted:
        print("      no demo accounts yet (the demo builds on Chiron's first start), so "
              "nobody was granted access; run this again once it has")
        return 1
    ident = identity.resolve(unique_id, username=granted[0])
    count = get_querytool(ident.chironuser, []).get_cohort_count()
    print(f"      {unique_id} answers: {count} subjects")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
