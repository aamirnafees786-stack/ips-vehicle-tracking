-- IPS login rate-limit table.
-- REVIEW AND APPLY SEPARATELY; this file is NOT executed by the app.
BEGIN;

CREATE TABLE IF NOT EXISTS public.login_attempts (
    username_key TEXT PRIMARY KEY,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    window_started_at TIMESTAMPTZ NOT NULL,
    locked_until TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE public.login_attempts ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.login_attempts
    FROM PUBLIC, anon, authenticated, service_role;

COMMIT;
