-- IPS v0.11.0: additive Vehicle Observation and Short-Time Waiting storage.
-- This migration is prepared for Staging review only; do not run without approval.
BEGIN;

ALTER TABLE parking_observations
    ADD COLUMN IF NOT EXISTS police_reported BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS police_report_reference TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS vehicle_id BIGINT REFERENCES vehicles(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS photo_bytes BYTEA,
    ADD COLUMN IF NOT EXISTS photo_mime TEXT,
    ADD COLUMN IF NOT EXISTS photo_filename TEXT NOT NULL DEFAULT '';

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'parking_observations_photo_mime_check'
    ) THEN
        ALTER TABLE parking_observations
            ADD CONSTRAINT parking_observations_photo_mime_check
            CHECK (
                (photo_bytes IS NULL AND photo_mime IS NULL)
                OR
                (photo_bytes IS NOT NULL AND photo_mime IN ('image/jpeg', 'image/png', 'image/webp'))
            );
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_parking_observations_vehicle
    ON parking_observations (vehicle_id, observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_parking_observations_police_reported
    ON parking_observations (observed_at DESC)
    WHERE police_reported = TRUE;

CREATE TABLE IF NOT EXISTS short_time_waiting (
    id BIGSERIAL PRIMARY KEY,
    plate_number TEXT NOT NULL CHECK (length(trim(plate_number)) > 0),
    plate_code TEXT NOT NULL DEFAULT '',
    emirate TEXT NOT NULL DEFAULT '',
    vehicle_description TEXT NOT NULL DEFAULT '',
    guest_name TEXT NOT NULL DEFAULT '',
    room_number TEXT NOT NULL DEFAULT '',
    contact_number TEXT NOT NULL DEFAULT '',
    parking_location TEXT NOT NULL DEFAULT '',
    wait_minutes INTEGER NOT NULL CHECK (wait_minutes IN (5, 10, 20, 30, 45, 60)),
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expected_departure_at TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'departed')),
    notes TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL,
    created_role TEXT NOT NULL,
    departed_by TEXT,
    departed_at TIMESTAMPTZ,
    CHECK (expected_departure_at > started_at),
    CHECK (
        (status = 'active' AND departed_by IS NULL AND departed_at IS NULL)
        OR
        (status = 'departed' AND departed_by IS NOT NULL AND departed_at IS NOT NULL)
    )
);

CREATE INDEX IF NOT EXISTS idx_short_time_waiting_active
    ON short_time_waiting (expected_departure_at ASC, id DESC)
    WHERE status = 'active';
CREATE INDEX IF NOT EXISTS idx_short_time_waiting_plate_history
    ON short_time_waiting (lower(plate_number), started_at DESC);
CREATE INDEX IF NOT EXISTS idx_short_time_waiting_guest_history
    ON short_time_waiting (lower(guest_name), started_at DESC);

ALTER TABLE short_time_waiting ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE short_time_waiting FROM anon, authenticated;

COMMIT;
