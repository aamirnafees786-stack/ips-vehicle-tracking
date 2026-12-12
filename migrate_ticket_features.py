import psycopg
from psycopg.rows import dict_row
from ips_db_config import staging_database_settings

con = psycopg.connect(
    **staging_database_settings(),
    row_factory=dict_row
)

try:
    with con.cursor() as cur:
        columns = [
            "ADD COLUMN IF NOT EXISTS received_ticket_type TEXT NOT NULL DEFAULT 'with_ticket'",
            "ADD COLUMN IF NOT EXISTS received_by_type TEXT",
            "ADD COLUMN IF NOT EXISTS delivery_reason TEXT",
            "ADD COLUMN IF NOT EXISTS delivery_identity_type TEXT",
            "ADD COLUMN IF NOT EXISTS delivery_identity_number TEXT",
            "ADD COLUMN IF NOT EXISTS delivery_mobile TEXT",
            "ADD COLUMN IF NOT EXISTS delivery_remarks TEXT",
        ]

        for column in columns:
            cur.execute("ALTER TABLE vehicles " + column)

        cur.execute("""
            UPDATE vehicles
            SET received_by_type =
                CASE
                    WHEN COALESCE(received_staff_name, received_staff, '')
                         ILIKE '%Self-Parked by Guest%'
                    THEN 'self'
                    ELSE 'staff'
                END
            WHERE received_by_type IS NULL
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS vehicle_events (
                id BIGSERIAL PRIMARY KEY,
                vehicle_id BIGINT NOT NULL
                    REFERENCES vehicles(id) ON DELETE CASCADE,
                event_type TEXT NOT NULL,
                event_time TEXT NOT NULL,
                staff_name TEXT,
                details JSONB NOT NULL DEFAULT '{}'::jsonb,
                created_by TEXT
            )
        """)

        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_vehicle_events_vehicle
            ON vehicle_events(vehicle_id, id)
        """)

    con.commit()
    print("\nSUCCESS: Database migration completed.")
    print("Existing vehicle records have been preserved.")
    print("New ticket and vehicle history fields are ready.")

except Exception as e:
    con.rollback()
    print("\nMIGRATION FAILED:", str(e))
    raise

finally:
    con.close()
