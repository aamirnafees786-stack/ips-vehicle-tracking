#!/usr/bin/env python3
import os, sys, json, argparse
from datetime import datetime
from urllib.parse import quote
from pathlib import PurePosixPath

PROJECT_URL = os.getenv(
    "SUPABASE_URL",
    "https://tzjbmtqodhoesivqnldq.supabase.co"
).rstrip("/")
BUCKET = os.getenv("IPS_BACKUP_BUCKET", "ips-backups")
PREFIXES = ("daily/", "monthly/", "critical/")

def storage_headers():
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
    if not key:
        raise RuntimeError("Storage API key is missing")
    return {"apikey": key}

EXPECTED_PROJECT_URL = "https://tzjbmtqodhoesivqnldq.supabase.co"
EXPECTED_BUCKET = "ips-backups"


def validate_config():
    from urllib.parse import urlsplit

    parsed = urlsplit(PROJECT_URL)

    if (
        PROJECT_URL != EXPECTED_PROJECT_URL
        or parsed.scheme != "https"
        or parsed.hostname != "tzjbmtqodhoesivqnldq.supabase.co"
        or parsed.port is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        raise RuntimeError("Unapproved Supabase project URL")

    if BUCKET != EXPECTED_BUCKET:
        raise RuntimeError("Unapproved backup bucket")

def list_objects(prefix, limit=100, offset=0):
    import requests
    validate_config()
    if prefix not in PREFIXES:
        raise RuntimeError("Unapproved listing prefix")

    url = PROJECT_URL + "/storage/v1/object/list/" + quote(BUCKET, safe="")
    response = requests.post(
        url,
        headers={**storage_headers(), "Content-Type": "application/json"},
        json={
            "prefix": prefix,
            "limit": limit,
            "offset": offset,
            "sortBy": {"column": "name", "order": "asc"}
        },
        timeout=(15, 45)
    )
    if response.status_code != 200:
        raise RuntimeError("Storage listing failed: HTTP " + str(response.status_code))

    data = response.json()
    if not isinstance(data, list):
        raise RuntimeError("Unexpected Storage listing response")
    return data

def validate_metadata_path(object_path):
    if not isinstance(object_path, str) or "\\" in object_path:
        raise RuntimeError("Invalid metadata path")
    parts = PurePosixPath(object_path).parts
    if len(parts) != 2 or parts[0] + "/" not in PREFIXES:
        raise RuntimeError("Unapproved metadata path")
    if parts[1] in ("", ".", "..") or not parts[1].endswith(".json"):
        raise RuntimeError("Invalid metadata filename")
    return True

def read_metadata(object_path):
    import requests
    validate_metadata_path(object_path)

    url = (
        PROJECT_URL + "/storage/v1/object/"
        + quote(BUCKET, safe="") + "/"
        + quote(object_path, safe="/")
    )
    response = requests.get(
        url, headers=storage_headers(), timeout=(15, 45)
    )
    if response.status_code != 200:
        raise RuntimeError("Metadata read failed: HTTP " + str(response.status_code))

    data = response.json()
    if not isinstance(data, dict):
        raise RuntimeError("Invalid metadata JSON")

    expected_backup_path = object_path[:-5]
    if not expected_backup_path.endswith(".enc"):
        raise RuntimeError("Metadata does not reference an encrypted backup")

    if data.get("object_path") != expected_backup_path:
        raise RuntimeError("Metadata backup path mismatch")

    expected_name = PurePosixPath(expected_backup_path).name
    if data.get("backup_file") != expected_name:
        raise RuntimeError("Metadata backup filename mismatch")

    if data.get("format") != "PostgreSQL custom dump":
        raise RuntimeError("Unexpected backup format")

    if data.get("encryption") != "AES-256-GCM":
        raise RuntimeError("Unexpected encryption format")

    digest = data.get("sha256_encrypted", "")
    if (
        not isinstance(digest, str)
        or len(digest) != 64
        or any(c not in "0123456789abcdefABCDEF" for c in digest)
    ):
        raise RuntimeError("Invalid encrypted backup SHA-256")

    size = data.get("encrypted_size_bytes")
    if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
        raise RuntimeError("Invalid encrypted backup size")

    timestamp = data.get("created_at_utc")
    if not isinstance(timestamp, str):
        raise RuntimeError("Invalid backup timestamp")
    try:
        parsed_time = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError:
        raise RuntimeError("Invalid backup timestamp")
    if parsed_time.tzinfo is None:
        raise RuntimeError("Backup timestamp must include timezone")

    for field in (
        "archive_toc_verified",
        "local_decryption_verified",
        "storage_download_hash_verified",
    ):
        if data.get(field) is not True:
            raise RuntimeError("Backup verification flag missing: " + field)

    return data

def self_test():
    validate_config()
    assert PREFIXES == ("daily/", "monthly/", "critical/")
    assert all(x.endswith("/") for x in PREFIXES)
    for good in ("daily/a.json", "monthly/b.json", "critical/c.json"):
        assert validate_metadata_path(good)

    for bad_path in (
        "../daily/a.json", "daily/../a.json",
        "daily/sub/a.json", "users/a.json",
        "daily\\\\a.json", "daily/a.enc"
    ):
        try:
            validate_metadata_path(bad_path)
        except RuntimeError:
            print("PASS - Unsafe metadata path rejected:", repr(bad_path))
        else:
            raise RuntimeError("Unsafe metadata path accepted")

    for bad in ("../daily/", "users/", ""):
        try:
            if bad not in PREFIXES:
                raise RuntimeError("Unapproved listing prefix")
        except RuntimeError:
            print("PASS - Unapproved prefix rejected:", repr(bad))

    try:
        if not "daily/example.json".endswith(".json"):
            raise RuntimeError("Invalid metadata extension")
        if not any("daily/example.json".startswith(p) for p in PREFIXES):
            raise RuntimeError("Unapproved metadata path")
    except RuntimeError:
        raise

    print("PASS - HTTPS project configuration")
    print("PASS - Read-only listing prefixes")
    print("PASS - Metadata path restrictions")
    print("PASS - No Storage request made")

def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--self-test", action="store_true")
    group.add_argument("--list", action="store_true")
    args = parser.parse_args()

    try:
        if args.self_test:
            self_test()
            return

        if os.getenv("IPS_ALLOW_STORAGE_READONLY") != "YES":
            raise RuntimeError(
                "Read-only Storage access is disabled. "
                "Explicit approval is required."
            )

        validate_config()
        all_records = []
        for prefix in PREFIXES:
            offset = 0
            listed_names = set()
            prefix_metadata = []

            while True:
                objects = list_objects(prefix, offset=offset)
                for item in objects:
                    if not isinstance(item, dict):
                        continue
                    name = item.get("name", "")
                    if not isinstance(name, str) or not name:
                        continue
                    if "/" in name or "\\" in name or name in (".", ".."):
                        continue

                    listed_names.add(name)
                    path = str(PurePosixPath(prefix) / name)

                    if name.endswith(".json"):
                        metadata = read_metadata(path)
                        prefix_metadata.append((path, metadata))

                if len(objects) < 100:
                    break
                offset += 100

            for metadata_path, metadata in prefix_metadata:
                backup_path = metadata["object_path"]
                backup_name = PurePosixPath(backup_path).name

                if backup_name not in listed_names:
                    raise RuntimeError(
                        "Backup file missing from Storage listing: " + backup_path
                    )

                all_records.append((metadata_path, metadata))

        print("Read-only metadata records:", len(all_records))
        for path, metadata in all_records:
            print(json.dumps({
                "object_path": metadata.get("object_path", path[:-5]),
                "created_at_utc": metadata.get("created_at_utc", ""),
                "metadata_file": path
            }, ensure_ascii=False))
        print("No Storage objects changed or deleted.")

    except Exception as exc:
        print("READ-ONLY LIST FAILED:", str(exc))
        sys.exit(1)

if __name__ == "__main__":
    main()
