"""Read-only connectivity/table check. Staging-only by design."""
import os

if os.environ.get("IPS_DATABASE_TARGET", "").strip().lower() != "staging":
    raise SystemExit("This diagnostic is staging-only. Set IPS_DATABASE_TARGET=staging.")

# Prevent application setup/schema changes during a connectivity check.
os.environ["IPS_SKIP_SETUP"] = "1"

from app_postgres import database  # noqa: E402

con = database()
try:
    rows = con.execute("""
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = 'public'
        ORDER BY table_name
    """).fetchall()
    print("STAGING SUPABASE PUBLIC TABLES:")
    if rows:
        for row in rows:
            print(row["table_name"])
    else:
        print("No tables found")
finally:
    con.close()
