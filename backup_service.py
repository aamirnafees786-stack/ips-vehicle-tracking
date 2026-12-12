#!/usr/bin/env python3
import os
import sys
import json
import time
import base64
import hashlib
import secrets
import shutil
import argparse
import tempfile
import subprocess
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

MAGIC = b"IPSBKP1"
BUCKET = os.getenv("IPS_BACKUP_BUCKET", "ips-backups")
PROJECT_URL = os.getenv(
    "SUPABASE_URL",
    "https://tzjbmtqodhoesivqnldq.supabase.co"
).rstrip("/")

EXPECTED_PROJECT_URL = "https://tzjbmtqodhoesivqnldq.supabase.co"
EXPECTED_HOST = "aws-1-ap-northeast-1.pooler.supabase.com"
EXPECTED_DB = "postgres"
EXPECTED_USER = "postgres.tzjbmtqodhoesivqnldq"
EXPECTED_BUCKET = "ips-backups"

def validate_production_target(settings):
    parsed = urlsplit(PROJECT_URL)
    if PROJECT_URL != EXPECTED_PROJECT_URL or parsed.scheme != "https":
        raise RuntimeError("Unapproved Supabase project URL")
    if parsed.hostname != "tzjbmtqodhoesivqnldq.supabase.co":
        raise RuntimeError("Unapproved Supabase project host")
    if BUCKET != EXPECTED_BUCKET:
        raise RuntimeError("Unapproved backup bucket")
    expected = {
        "host": EXPECTED_HOST,
        "port": "5432",
        "dbname": EXPECTED_DB,
        "user": EXPECTED_USER,
    }
    for name, value in expected.items():
        if str(settings.get(name)) != value:
            raise RuntimeError("Unapproved database target: " + name)


def say(message):
    print(message, flush=True)

def get_key():
    raw = os.getenv("IPS_BACKUP_ENCRYPTION_KEY", "")
    if not raw:
        raise RuntimeError("IPS_BACKUP_ENCRYPTION_KEY is missing")
    try:
        key = base64.b64decode(raw, validate=True)
    except Exception:
        raise RuntimeError("Encryption key must be valid Base64")
    if len(key) != 32:
        raise RuntimeError("Encryption key must decode to exactly 32 bytes")
    return key

def connection_settings():
    required = ["SUPABASE_DB_PASSWORD"]
    missing = [x for x in required if not os.getenv(x)]
    if missing:
        raise RuntimeError("Missing database password environment variable")

    return {
        "host": os.getenv(
            "SUPABASE_HOST",
            "aws-1-ap-northeast-1.pooler.supabase.com"
        ),
        "port": os.getenv("SUPABASE_PORT", "5432"),
        "dbname": os.getenv("SUPABASE_DB", "postgres"),
        "user": os.getenv(
            "SUPABASE_USER",
            "postgres.tzjbmtqodhoesivqnldq"
        ),
        "password": os.environ["SUPABASE_DB_PASSWORD"],
    }

def storage_headers():
    token = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
    if not token:
        raise RuntimeError("SUPABASE_SERVICE_ROLE_KEY is missing")
    # Supabase sb_secret keys are not JWTs.
    # Send them through the apikey header only.
    return {
        "apikey": token,
    }

def check_environment():
    for tool in ("pg_dump", "pg_restore"):
        if not shutil.which(tool):
            raise RuntimeError(tool + " is not installed")

    import requests
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    get_key()
    settings = connection_settings()
    validate_production_target(settings)
    storage_headers()

    if not PROJECT_URL.startswith("https://"):
        raise RuntimeError("SUPABASE_URL must use HTTPS")

    say("PASS - PostgreSQL dump tools")
    say("PASS - AES-256-GCM encryption library")
    say("PASS - 32-byte encryption key")
    say("PASS - Database credentials present")
    say("PASS - Supabase Storage credentials present")
    say("PASS - HTTPS Storage endpoint")
    say("Configuration check only; no database or Storage connection made.")

def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class PermanentStorageError(RuntimeError):
    pass


def upload_and_verify(local_file, object_path, expected_hash):
    import requests

    base = PROJECT_URL + "/storage/v1/object/"
    encoded = quote(BUCKET, safe="") + "/" + quote(object_path, safe="/")
    headers = storage_headers()
    headers["Content-Type"] = "application/octet-stream"
    headers["x-upsert"] = "false"

    last_error = None
    for attempt in range(1, 4):
        try:
            with open(local_file, "rb") as stream:
                response = requests.post(
                    base + encoded,
                    headers=headers,
                    data=stream,
                    timeout=(30, 300),
                )

            status = response.status_code
            response.close()

            if status not in (200, 201, 409):
                raise RuntimeError("Storage upload HTTP " + str(status))

            existing = status == 409
            if existing:
                say("Existing backup found; verifying without overwrite.")

            with requests.get(
                base + encoded,
                headers=storage_headers(),
                timeout=(30, 300),
                stream=True,
            ) as verify:
                if verify.status_code != 200:
                    raise RuntimeError(
                        "Storage verification HTTP " + str(verify.status_code)
                    )

                downloaded_digest = hashlib.sha256()
                for chunk in verify.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        downloaded_digest.update(chunk)

                downloaded_hash = downloaded_digest.hexdigest()

            if not secrets.compare_digest(downloaded_hash, expected_hash):
                if existing:
                    raise PermanentStorageError(
                        "Existing Storage object SHA256 mismatch; refusing overwrite"
                    )
                raise RuntimeError("Downloaded backup SHA256 mismatch")

            say("PASS - Private Storage upload/verification")
            say("PASS - Downloaded backup SHA256 matches")
            return downloaded_hash

        except PermanentStorageError:
            raise
        except Exception as exc:
            last_error = exc
            say("Backup attempt " + str(attempt) + " failed: " + str(exc))
            if attempt < 3:
                delay = int(os.getenv("IPS_BACKUP_RETRY_SECONDS", "600"))
                say("Retrying after " + str(delay) + " seconds")
                time.sleep(delay)

    raise RuntimeError("Backup upload/verification failed: " + str(last_error))


def upload_metadata_and_verify(metadata, object_path):
    import requests

    meta_path = object_path + ".json"
    url = (
        PROJECT_URL + "/storage/v1/object/"
        + quote(BUCKET, safe="") + "/"
        + quote(meta_path, safe="/")
    )
    body = json.dumps(metadata, sort_keys=True).encode()
    headers = storage_headers()
    headers["Content-Type"] = "application/json"
    headers["x-upsert"] = "false"

    last_error = None
    for attempt in range(1, 4):
        try:
            response = requests.post(
                url, headers=headers, data=body, timeout=(30, 60)
            )
            status = response.status_code
            response.close()

            if status not in (200, 201, 409):
                raise RuntimeError("Metadata upload HTTP " + str(status))

            existing = status == 409
            if existing:
                say("Existing metadata found; verifying without overwrite.")

            verify = requests.get(
                url, headers=storage_headers(), timeout=(30, 60)
            )
            try:
                if verify.status_code != 200 or verify.content != body:
                    if existing:
                        raise PermanentStorageError(
                            "Existing metadata mismatch; refusing overwrite"
                        )
                    raise RuntimeError("Metadata download verification failed")
            finally:
                verify.close()

            say("PASS - Backup metadata uploaded and verified")
            return

        except PermanentStorageError:
            raise
        except Exception as exc:
            last_error = exc
            say("Metadata attempt " + str(attempt) + " failed: " + str(exc))
            if attempt < 3:
                delay = int(os.getenv("IPS_BACKUP_RETRY_SECONDS", "600"))
                say("Retrying metadata after " + str(delay) + " seconds")
                time.sleep(delay)

    raise RuntimeError("Metadata upload/verification failed: " + str(last_error))


def run_backup():
    if os.getenv("IPS_ALLOW_PRODUCTION_BACKUP") != "YES":
        raise RuntimeError(
            "Production backup blocked: explicit approval environment variable required"
        )

    check_environment()
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    settings = connection_settings()
    key = get_key()
    storage_headers()

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    object_id = secrets.token_hex(8)
    filename = f"ips-postgres-{stamp}-{object_id}.dump.enc"
    object_path = f"daily/{filename}"

    env = os.environ.copy()
    env["PGPASSWORD"] = settings.pop("password")
    from psycopg.conninfo import make_conninfo
    conninfo = make_conninfo(**settings)

    with tempfile.TemporaryDirectory(prefix="ips_backup_") as temp:
        dump_file = Path(temp) / "database.dump"
        encrypted_file = Path(temp) / filename

        say("Starting PostgreSQL custom-format dump...")
        with open(dump_file, "wb") as output:
            subprocess.run(
                [
                    "pg_dump",
                    "--no-password",
                    "--format=custom",
                    "--no-owner",
                    "--no-acl",
                    "--dbname=" + conninfo,
                ],
                env=env,
                stdout=output,
                stderr=subprocess.PIPE,
                check=True,
            )

        if dump_file.stat().st_size == 0:
            raise RuntimeError("PostgreSQL dump is empty")

        say("PASS - PostgreSQL dump created")

        listing = subprocess.run(
            ["pg_restore", "--list", str(dump_file)],
            capture_output=True,
            text=True,
            check=True,
        )
        if "TABLE" not in listing.stdout:
            raise RuntimeError("Dump TOC verification failed")
        say("PASS - PostgreSQL archive structure verified")

        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        nonce = secrets.token_bytes(12)
        encryptor = Cipher(
            algorithms.AES(key), modes.GCM(nonce)
        ).encryptor()
        encryptor.authenticate_additional_data(MAGIC)

        with open(dump_file, "rb") as source, open(encrypted_file, "wb") as target:
            target.write(MAGIC)
            target.write(nonce)
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                target.write(encryptor.update(chunk))
            target.write(encryptor.finalize())
            target.write(encryptor.tag)

        encrypted_hash = sha256_file(encrypted_file)
        say("PASS - Streaming AES-256-GCM encryption completed")
        say("Encrypted backup size: " + str(encrypted_file.stat().st_size))
        say("SHA256: " + encrypted_hash)

        # Verify encrypted file by decrypting in memory-limited chunks.
        encrypted_size = encrypted_file.stat().st_size
        with open(encrypted_file, "rb") as source:
            if source.read(len(MAGIC)) != MAGIC:
                raise RuntimeError("Encrypted backup header mismatch")
            stored_nonce = source.read(12)
            source.seek(-16, 2)
            tag = source.read(16)
            source.seek(len(MAGIC) + 12)

            decryptor = Cipher(
                algorithms.AES(key), modes.GCM(stored_nonce, tag)
            ).decryptor()
            decryptor.authenticate_additional_data(MAGIC)

            remaining = encrypted_size - len(MAGIC) - 12 - 16
            plain_hash = hashlib.sha256()
            while remaining:
                chunk = source.read(min(1024 * 1024, remaining))
                if not chunk:
                    raise RuntimeError("Encrypted backup is truncated")
                remaining -= len(chunk)
                plain_hash.update(decryptor.update(chunk))
            plain_hash.update(decryptor.finalize())

        if not secrets.compare_digest(plain_hash.hexdigest(), sha256_file(dump_file)):
            raise RuntimeError("Local encryption/decryption verification failed")

        say("PASS - Streaming decryption verification")

        upload_and_verify(encrypted_file, object_path, encrypted_hash)

        metadata = {
            "backup_file": filename,
            "object_path": object_path,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "format": "PostgreSQL custom dump",
            "encryption": "AES-256-GCM",
            "sha256_encrypted": encrypted_hash,
            "encrypted_size_bytes": encrypted_file.stat().st_size,
            "archive_toc_verified": True,
            "local_decryption_verified": True,
            "storage_download_hash_verified": True,
        }

        upload_metadata_and_verify(metadata, object_path)
        say("BACKUP VERIFIED: " + object_path)
        say("No database records were changed or deleted.")

def self_test():
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    key = secrets.token_bytes(32)
    nonce = secrets.token_bytes(12)
    message = (b"IPS streaming backup test data " * 100000)

    with tempfile.TemporaryDirectory(prefix="ips_backup_test_") as temp:
        source_path = Path(temp) / "source.bin"
        encrypted_path = Path(temp) / "backup.enc"
        source_path.write_bytes(message)

        encryptor = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
        encryptor.authenticate_additional_data(MAGIC)

        with open(source_path, "rb") as source, open(encrypted_path, "wb") as target:
            target.write(MAGIC)
            target.write(nonce)
            for chunk in iter(lambda: source.read(65536), b""):
                target.write(encryptor.update(chunk))
            target.write(encryptor.finalize())
            target.write(encryptor.tag)

        with open(encrypted_path, "rb") as source:
            if source.read(len(MAGIC)) != MAGIC:
                raise RuntimeError("Backup header test failed")
            stored_nonce = source.read(12)
            source.seek(-16, 2)
            tag = source.read(16)
            source.seek(len(MAGIC) + 12)

            decryptor = Cipher(
                algorithms.AES(key), modes.GCM(stored_nonce, tag)
            ).decryptor()
            decryptor.authenticate_additional_data(MAGIC)

            recovered = bytearray()
            remaining = encrypted_path.stat().st_size - len(MAGIC) - 28
            while remaining:
                chunk = source.read(min(65536, remaining))
                if not chunk:
                    raise RuntimeError("Encrypted test file is truncated")
                remaining -= len(chunk)
                recovered.extend(decryptor.update(chunk))
            recovered.extend(decryptor.finalize())

        if bytes(recovered) != message:
            raise RuntimeError("Streaming encryption round-trip failed")

        say("PASS - Multi-chunk streaming encryption/decryption")

        damaged = bytearray(encrypted_path.read_bytes())
        damaged[-17] ^= 1
        damaged_path = Path(temp) / "damaged.enc"
        damaged_path.write_bytes(damaged)

        try:
            with open(damaged_path, "rb") as source:
                source.seek(len(MAGIC))
                bad_nonce = source.read(12)
                source.seek(-16, 2)
                bad_tag = source.read(16)
                source.seek(len(MAGIC) + 12)
                decryptor = Cipher(
                    algorithms.AES(key), modes.GCM(bad_nonce, bad_tag)
                ).decryptor()
                decryptor.authenticate_additional_data(MAGIC)
                while True:
                    chunk = source.read(65536)
                    if not chunk:
                        break
                    decryptor.update(chunk)
                decryptor.finalize()
        except Exception:
            say("PASS - Modified backup rejected")
        else:
            raise RuntimeError("Tampered backup was accepted")

    say("PASS - Offline streaming test; no database or Storage connection")


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--generate-key", action="store_true")
    group.add_argument("--run", action="store_true")
    group.add_argument("--self-test", action="store_true")
    args = parser.parse_args()

    try:
        if args.generate_key:
            print(base64.b64encode(secrets.token_bytes(32)).decode())
        elif args.self_test:
            self_test()
        elif args.check:
            check_environment()
        else:
            run_backup()
    except Exception as exc:
        say("BACKUP FAILED: " + str(exc))
        sys.exit(1)

if __name__ == "__main__":
    main()
