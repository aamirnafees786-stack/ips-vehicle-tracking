import psycopg
from ips_db_config import staging_database_settings

with psycopg.connect(**staging_database_settings()) as con:
    with con.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS public.hotel_guest_checkouts (
                id BIGSERIAL PRIMARY KEY,
                guest_name TEXT NOT NULL,
                room_number TEXT,
                checkout_time TEXT NOT NULL,
                checkout_staff_name TEXT NOT NULL,
                checkout_by TEXT,
                remarks TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        cur.execute("""
            ALTER TABLE public.vehicles
            ADD COLUMN IF NOT EXISTS guest_checkout_id BIGINT
            REFERENCES public.hotel_guest_checkouts(id)
            ON DELETE SET NULL
        """)

        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_hotel_guest_checkout_name
            ON public.hotel_guest_checkouts(guest_name)
        """)

        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_hotel_guest_checkout_room
            ON public.hotel_guest_checkouts(room_number)
        """)

        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_vehicles_guest_checkout
            ON public.vehicles(guest_checkout_id)
        """)

    print("Guest Check-Out database setup successful.")

print("Migration completed.")
