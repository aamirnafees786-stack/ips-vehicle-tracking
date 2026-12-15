-- Additive extension for the simplified Guest Valuables workflow.
-- Apply only after 20261213_guest_valuables.sql has been approved and applied.
BEGIN;

ALTER TABLE guest_valuables_declarations
    ADD COLUMN IF NOT EXISTS description TEXT,
    ADD COLUMN IF NOT EXISTS photo_bytes BYTEA,
    ADD COLUMN IF NOT EXISTS photo_mime TEXT,
    ADD COLUMN IF NOT EXISTS photo_filename TEXT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'guest_valuables_photo_mime_check'
    ) THEN
        ALTER TABLE guest_valuables_declarations
            ADD CONSTRAINT guest_valuables_photo_mime_check
            CHECK (
                (photo_bytes IS NULL AND photo_mime IS NULL)
                OR
                (photo_bytes IS NOT NULL AND photo_mime IN ('image/jpeg', 'image/png', 'image/webp'))
            );
    END IF;
END $$;

COMMIT;
