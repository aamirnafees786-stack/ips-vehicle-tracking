#!/usr/bin/env python3
import json, argparse
from pathlib import Path
from datetime import datetime, timezone
from calendar import monthrange

def subtract_months(date, months):
    month_index = date.year * 12 + date.month - 1 - months
    year, month0 = divmod(month_index, 12)
    month = month0 + 1
    day = min(date.day, monthrange(year, month)[1])
    return date.replace(year=year, month=month, day=day)

def classify(metadata, now):
    path = metadata.get("object_path", "")
    created = metadata.get("created_at_utc", "")
    try:
        timestamp = datetime.fromisoformat(created.replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            return "KEEP", "Invalid timezone; manual review required"
        timestamp = timestamp.astimezone(timezone.utc)
    except Exception:
        return "KEEP", "Invalid date; manual review required"

    if timestamp > now:
        return "KEEP", "Future date; manual review required"

    if path.startswith("critical/"):
        return "KEEP", "Critical backup; never auto-delete"

    if path.startswith("daily/"):
        if (now - timestamp).total_seconds() <= 15 * 86400:
            return "KEEP", "Within 15-day daily retention"
        return "ELIGIBLE", "Older than 15 days; approval required"

    if path.startswith("monthly/"):
        if timestamp >= subtract_months(now, 12):
            return "KEEP", "Within 12-month monthly retention"
        return "ELIGIBLE", "Older than 12 months; approval required"

    return "KEEP", "Unknown backup category; manual review required"

def load_records(folder):
    records = []
    for file in sorted(Path(folder).glob("*.json")):
        try:
            data = json.loads(file.read_text())
            if not isinstance(data, dict):
                raise ValueError("Metadata is not an object")
            records.append((file.name, data))
        except Exception:
            records.append((file.name, {}))
    return records

def plan(records, now):
    results = []
    for name, metadata in records:
        action, reason = classify(metadata, now)
        results.append((name, action, reason))
    return results

def load_storage_records():
    import os
    import backup_storage_readonly as storage

    if os.getenv("IPS_ALLOW_STORAGE_READONLY") != "YES":
        raise RuntimeError(
            "Storage read-only access is disabled; explicit approval required"
        )

    records = []

    for prefix in storage.PREFIXES:
        offset = 0
        names = set()
        metadata_items = []

        while True:
            objects = storage.list_objects(prefix, offset=offset)
            for item in objects:
                if not isinstance(item, dict):
                    continue
                name = item.get("name", "")
                if (
                    not isinstance(name, str)
                    or not name
                    or "/" in name
                    or "\\\\" in name
                    or name in (".", "..")
                ):
                    continue

                names.add(name)
                if name.endswith(".json"):
                    metadata_path = str(Path(prefix) / name)
                    metadata = storage.read_metadata(metadata_path)
                    metadata_items.append((metadata_path, metadata))

            if len(objects) < 100:
                break
            offset += 100

        for metadata_path, metadata in metadata_items:
            backup_path = metadata["object_path"]
            if Path(backup_path).name not in names:
                raise RuntimeError("Backup file missing: " + backup_path)
            records.append((metadata_path, metadata))

    return records


def self_test():
    now = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
    cases = [
        ("recent_daily", {"object_path": "daily/a.enc",
         "created_at_utc": "2026-12-01T12:00:00+00:00"}, "KEEP"),
        ("old_daily", {"object_path": "daily/b.enc",
         "created_at_utc": "2026-11-01T12:00:00+00:00"}, "ELIGIBLE"),
        ("recent_monthly", {"object_path": "monthly/c.enc",
         "created_at_utc": "2026-06-01T12:00:00+00:00"}, "KEEP"),
        ("old_monthly", {"object_path": "monthly/d.enc",
         "created_at_utc": "2025-10-01T12:00:00+00:00"}, "ELIGIBLE"),
        ("critical", {"object_path": "critical/e.enc",
         "created_at_utc": "2020-01-01T00:00:00+00:00"}, "KEEP"),
        ("unknown", {"object_path": "other/f.enc",
         "created_at_utc": "2020-01-01T00:00:00+00:00"}, "KEEP"),
        ("bad_date", {"object_path": "daily/g.enc",
         "created_at_utc": "not-a-date"}, "KEEP"),
    ]
    for name, data, expected in cases:
        actual, _ = classify(data, now)
        if actual != expected:
            raise RuntimeError("Retention test failed: " + name)
        print("PASS - " + name)
    print("PASS - Dry-run policy tests; no files deleted")

def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--self-test", action="store_true")
    group.add_argument("--plan", metavar="METADATA_FOLDER")
    group.add_argument("--storage-plan", action="store_true")
    args = parser.parse_args()

    if args.self_test:
        self_test()
        return

    now = datetime.now(timezone.utc)
    if args.storage_plan:
        records = load_storage_records()
    else:
        records = load_records(args.plan)
    results = plan(records, now)
    print("RETENTION DRY-RUN - " + now.isoformat())
    print("No files or Storage objects will be deleted.")
    for name, action, reason in results:
        print(f"{action}: {name} — {reason}")
    print("Records scanned:", len(results))
    print("Deletion operations performed: 0")

if __name__ == "__main__":
    main()
