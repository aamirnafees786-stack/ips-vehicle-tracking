import sqlite3
import psycopg
from ips_db_config import staging_database_settings

source = sqlite3.connect("file:ips_vehicle.db?mode=ro", uri=True)

with psycopg.connect(**staging_database_settings()) as target:

    for table in ["users", "staff", "locations", "vehicles", "settings"]:
        local = source.execute(
            f'SELECT COUNT(*) FROM "{table}"'
        ).fetchone()[0]

        online = target.execute(
            f'SELECT COUNT(*) FROM public."{table}"'
        ).fetchone()[0]

        status = "MATCH" if local == online else "MISMATCH"
        print(f"{table}: Local={local}, Online={online} [{status}]")

source.close()
print("\nVERIFICATION COMPLETE")
