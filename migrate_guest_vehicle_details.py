"""Add guest contact, vehicle details, Mulkiya and key/issue fields on staging only."""
from ips_db_config import staging_database_settings
import psycopg

COLUMNS = (
    "ADD COLUMN IF NOT EXISTS guest_contact_country TEXT NOT NULL DEFAULT ''",
    "ADD COLUMN IF NOT EXISTS guest_contact_country_code TEXT NOT NULL DEFAULT ''",
    "ADD COLUMN IF NOT EXISTS guest_contact_number TEXT NOT NULL DEFAULT ''",
    "ADD COLUMN IF NOT EXISTS vehicle_model TEXT NOT NULL DEFAULT ''",
    "ADD COLUMN IF NOT EXISTS mulkiya_number TEXT NOT NULL DEFAULT ''",
    "ADD COLUMN IF NOT EXISTS mulkiya_expiry_date DATE",
    "ADD COLUMN IF NOT EXISTS key_status TEXT NOT NULL DEFAULT ''",
    "ADD COLUMN IF NOT EXISTS vehicle_issue TEXT NOT NULL DEFAULT ''",
    "ADD COLUMN IF NOT EXISTS vehicle_issue_details TEXT NOT NULL DEFAULT ''",
)

with psycopg.connect(**staging_database_settings()) as con:
    with con.cursor() as cur:
        for column in COLUMNS:
            cur.execute("ALTER TABLE public.vehicles " + column)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_vehicles_guest_contact_number ON public.vehicles(guest_contact_number)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_vehicles_mulkiya_number ON public.vehicles(mulkiya_number)")
    con.commit()
print("Guest contact and vehicle details migration completed on staging.")
