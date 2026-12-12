#!/usr/bin/env python3
import os, sys, base64, secrets, hashlib, tempfile, subprocess, argparse
from pathlib import Path
from urllib.parse import quote

MAGIC = b"IPSBKP1"
KEY_FILE = Path(__file__).with_name("backup-encryption.key")
PRODUCTION_HOST = "aws-1-ap-northeast-1.pooler.supabase.com"
TEST_DB_ALLOWED_HOST = "ep-late-grass-bd1sjk1a-pooler.c-8.us-east-2.aws.neon.tech"

def get_key():
    raw = os.getenv("IPS_BACKUP_ENCRYPTION_KEY")
    if not raw and KEY_FILE.is_file():
        raw = KEY_FILE.read_text().strip()
    if not raw:
        raise RuntimeError("Encryption key is unavailable")
    try:
        key = base64.b64decode(raw, validate=True)
    except Exception:
        raise RuntimeError("Encryption key format is invalid")
    if len(key) != 32:
        raise RuntimeError("Encryption key must be 32 bytes")
    return key

def decrypt_backup(source_path, output_path):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    size = source_path.stat().st_size
    if size < len(MAGIC) + 12 + 16:
        raise RuntimeError("Encrypted backup is too small")

    with source_path.open("rb") as source:
        if source.read(len(MAGIC)) != MAGIC:
            raise RuntimeError("Unknown backup format")

        nonce = source.read(12)
        source.seek(-16, 2)
        tag = source.read(16)
        source.seek(len(MAGIC) + 12)

        decryptor = Cipher(
            algorithms.AES(get_key()),
            modes.GCM(nonce, tag)
        ).decryptor()
        decryptor.authenticate_additional_data(MAGIC)

        remaining = size - len(MAGIC) - 12 - 16
        with output_path.open("wb") as output:
            while remaining:
                chunk = source.read(min(1024 * 1024, remaining))
                if not chunk:
                    raise RuntimeError("Encrypted backup is truncated")
                remaining -= len(chunk)
                output.write(decryptor.update(chunk))
            output.write(decryptor.finalize())

    if output_path.stat().st_size == 0:
        raise RuntimeError("Decrypted backup is empty")

def check_archive(dump_path, temp_dir):
    result = subprocess.run(
        ["pg_restore", "--list", str(dump_path)],
        capture_output=True, text=True, check=True
    )
    if "TABLE" not in result.stdout:
        raise RuntimeError("PostgreSQL archive has no table entries")

    # Avoid recreating the default public schema in a fresh PostgreSQL database.
    lines = result.stdout.splitlines()
    filtered = [
        line for line in lines
        if not ("SCHEMA - public" in line or "COMMENT - SCHEMA public" in line)
    ]
    if len(filtered) == len(lines):
        raise RuntimeError("Expected public schema entries were not found")

    list_file = temp_dir / "restore.list"
    list_file.write_text("\n".join(filtered) + "\n")
    return list_file

def verify_file(path):
    source = Path(path).expanduser().resolve()
    if not source.is_file() or source.suffix != ".enc":
        raise RuntimeError("Provide an existing encrypted .enc backup file")

    with tempfile.TemporaryDirectory(prefix="ips_restore_verify_") as folder:
        temp = Path(folder)
        dump = temp / "verified.dump"
        decrypt_backup(source, dump)
        check_archive(dump, temp)
        print("PASS - AES-256-GCM authentication")
        print("PASS - Encrypted backup decrypted")
        print("PASS - PostgreSQL archive contains table entries")
        print("PASS - Restore list prepared")
        print("Offline verification only; no database connection made.")

def restore_test(path):
    host = os.getenv("IPS_TEST_DB_HOST", "").strip().lower()
    port = os.getenv("IPS_TEST_DB_PORT", "5432")
    dbname = os.getenv("IPS_TEST_DB_NAME", "").strip()
    user = os.getenv("IPS_TEST_DB_USER", "").strip()
    password = os.getenv("IPS_TEST_DB_PASSWORD", "")

    if host != TEST_DB_ALLOWED_HOST or host == PRODUCTION_HOST:
        raise RuntimeError("Restore blocked: target must be a Neon test host")
    if not dbname.startswith("ips_restore_"):
        raise RuntimeError("Restore blocked: test database name must start with ips_restore_")
    if not user or not password:
        raise RuntimeError("Test database credentials are incomplete")

    source = Path(path).expanduser().resolve()
    if not source.is_file() or source.suffix != ".enc":
        raise RuntimeError("Provide an existing encrypted .enc backup file")

    from psycopg.conninfo import make_conninfo
    import psycopg

    settings = {
        "host": host, "port": port, "dbname": dbname,
        "user": user, "password": password, "sslmode": "require"
    }
    conninfo = make_conninfo(**settings)
    restore_settings = {k: v for k, v in settings.items() if k != "password"}
    restore_conninfo = make_conninfo(**restore_settings)
    restore_env = os.environ.copy()
    restore_env["PGPASSWORD"] = password

    with psycopg.connect(conninfo) as conn:
        identity = conn.execute(
            "SELECT current_database(), inet_server_addr()::text"
        ).fetchone()
        if identity[0] != dbname:
            raise RuntimeError("Connected database identity mismatch")

        count = conn.execute("""
            SELECT
              (SELECT count(*) FROM pg_class c
               JOIN pg_namespace n ON n.oid = c.relnamespace
               WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
                 AND n.nspname NOT LIKE 'pg_toast%')
              +
              (SELECT count(*) FROM pg_proc p
               JOIN pg_namespace n ON n.oid = p.pronamespace
               WHERE n.nspname NOT IN ('pg_catalog', 'information_schema'))
              +
              (SELECT count(*) FROM pg_namespace
               WHERE nspname NOT IN ('pg_catalog', 'information_schema')
                 AND nspname NOT LIKE 'pg_toast%'
                 AND nspname <> 'public')
              +
              (SELECT count(*) FROM pg_type t
               JOIN pg_namespace n ON n.oid = t.typnamespace
               WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
                 AND n.nspname NOT LIKE 'pg_toast%')
        """).fetchone()[0]
        if count:
            raise RuntimeError("Restore blocked: test database contains existing objects")

    with tempfile.TemporaryDirectory(prefix="ips_restore_test_") as folder:
        temp = Path(folder)
        dump = temp / "verified.dump"
        decrypt_backup(source, dump)
        list_file = check_archive(dump, temp)

        subprocess.run([
            "pg_restore",
            "--no-owner", "--no-acl",
            "--exit-on-error", "--single-transaction",
            "--use-list=" + str(list_file),
            "--dbname=" + restore_conninfo,
            str(dump)
        ], check=True, env=restore_env)

    print("PASS - Restore completed in the isolated Neon test database.")
    print("Production database was not used.")

def self_test():
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    key = secrets.token_bytes(32)
    nonce = secrets.token_bytes(12)
    message = b"IPS offline restore verification test " * 10000

    with tempfile.TemporaryDirectory(prefix="ips_restore_selftest_") as folder:
        temp = Path(folder)
        encrypted = temp / "test.enc"
        recovered = temp / "recovered.dump"

        encryptor = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
        encryptor.authenticate_additional_data(MAGIC)
        ciphertext = encryptor.update(message) + encryptor.finalize()

        encrypted.write_bytes(MAGIC + nonce + ciphertext + encryptor.tag)

        decryptor = Cipher(
            algorithms.AES(key),
            modes.GCM(nonce, encryptor.tag)
        ).decryptor()
        decryptor.authenticate_additional_data(MAGIC)
        if decryptor.update(ciphertext) + decryptor.finalize() != message:
            raise RuntimeError("Offline restore self-test failed")

        damaged = bytearray(encrypted.read_bytes())
        damaged[-17] ^= 1
        bad = temp / "damaged.enc"
        bad.write_bytes(damaged)

        try:
            with bad.open("rb") as stream:
                stream.seek(len(MAGIC))
                bad_nonce = stream.read(12)
                stream.seek(-16, 2)
                bad_tag = stream.read(16)
                stream.seek(len(MAGIC) + 12)
                dec = Cipher(
                    algorithms.AES(key),
                    modes.GCM(bad_nonce, bad_tag)
                ).decryptor()
                dec.authenticate_additional_data(MAGIC)
                dec.update(stream.read())
                dec.finalize()
        except Exception:
            print("PASS - Modified encrypted backup rejected")
        else:
            raise RuntimeError("Tampered backup was accepted")

    print("PASS - Offline encryption/decryption test")
    print("PASS - No database or Storage connection made")

def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--self-test", action="store_true")
    group.add_argument("--verify", metavar="FILE")
    group.add_argument("--restore-test", metavar="FILE")
    args = parser.parse_args()

    try:
        if args.self_test:
            self_test()
        elif args.verify:
            verify_file(args.verify)
        else:
            restore_test(args.restore_test)
    except Exception as exc:
        print("RESTORE TOOL FAILED: " + str(exc))
        sys.exit(1)

if __name__ == "__main__":
    main()
