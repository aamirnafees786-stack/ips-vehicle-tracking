BEGIN;

CREATE TABLE IF NOT EXISTS guest_valuables_declarations (
    id BIGSERIAL PRIMARY KEY,
    vehicle_id BIGINT NOT NULL UNIQUE
        REFERENCES vehicles(id) ON DELETE CASCADE,
    declaration_status TEXT NOT NULL
        CHECK (declaration_status IN ('items_declared', 'none_declared')),
    received_by TEXT NOT NULL,
    received_role TEXT NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    delivery_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (delivery_status IN ('pending', 'completed')),
    delivered_by TEXT,
    delivered_role TEXT,
    delivered_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (
        (delivery_status = 'pending'
            AND delivered_by IS NULL
            AND delivered_at IS NULL)
        OR
        (delivery_status = 'completed'
            AND delivered_by IS NOT NULL
            AND delivered_at IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS guest_valuables_items (
    id BIGSERIAL PRIMARY KEY,
    declaration_id BIGINT NOT NULL
        REFERENCES guest_valuables_declarations(id) ON DELETE CASCADE,
    item_type TEXT NOT NULL CHECK (
        item_type IN (
            'gold_jewellery', 'mobile_phone', 'cash_money',
            'wallet', 'laptop', 'ipad_tablet',
            'airpods_earbuds', 'other'
        )
    ),
    description TEXT NOT NULL CHECK (length(trim(description)) > 0),
    quantity INTEGER NOT NULL CHECK (quantity >= 1),
    photo_storage_key TEXT,
    return_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (return_status IN ('pending', 'returned', 'missing')),
    missing_reason TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (
        (return_status = 'missing' AND length(trim(missing_reason)) >= 3)
        OR
        (return_status <> 'missing' AND missing_reason = '')
    )
);

CREATE INDEX IF NOT EXISTS idx_guest_valuables_items_declaration
    ON guest_valuables_items (declaration_id, id);

CREATE TABLE IF NOT EXISTS guest_valuables_events (
    id BIGSERIAL PRIMARY KEY,
    declaration_id BIGINT NOT NULL
        REFERENCES guest_valuables_declarations(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL
        CHECK (event_type IN ('received', 'delivered', 'item_returned', 'item_missing')),
    item_id BIGINT REFERENCES guest_valuables_items(id) ON DELETE SET NULL,
    actor_username TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    details JSONB NOT NULL DEFAULT '{}'::jsonb
        CHECK (jsonb_typeof(details) = 'object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_guest_valuables_events_declaration
    ON guest_valuables_events (declaration_id, created_at);

COMMIT;
