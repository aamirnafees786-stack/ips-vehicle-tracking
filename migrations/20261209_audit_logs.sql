-- IPS append-only audit log.
-- REVIEW AND APPLY SEPARATELY; this file is NOT executed by the app.

BEGIN;

CREATE TABLE IF NOT EXISTS public.audit_logs (
    id BIGSERIAL PRIMARY KEY,
    actor_username TEXT,
    actor_role TEXT,
    action TEXT NOT NULL,
    target_type TEXT,
    target_id TEXT,
    status TEXT NOT NULL
        CHECK (status IN ('success', 'failed', 'blocked')),
    details JSONB NOT NULL DEFAULT '{}'::jsonb
        CHECK (jsonb_typeof(details) = 'object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at
    ON public.audit_logs (created_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_logs_actor
    ON public.audit_logs (actor_username, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_logs_action
    ON public.audit_logs (action, created_at DESC);

ALTER TABLE public.audit_logs ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.audit_logs
    FROM PUBLIC, anon, authenticated, service_role;

REVOKE ALL ON SEQUENCE public.audit_logs_id_seq
    FROM PUBLIC, anon, authenticated, service_role;

-- Prevent ordinary UPDATE, DELETE and TRUNCATE operations.
CREATE OR REPLACE FUNCTION public.prevent_audit_log_changes()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'Audit logs are append-only; changes are not permitted.';
END;
$$;

REVOKE ALL ON FUNCTION public.prevent_audit_log_changes()
    FROM PUBLIC, anon, authenticated, service_role;

DROP TRIGGER IF EXISTS audit_logs_no_update_delete
    ON public.audit_logs;

CREATE TRIGGER audit_logs_no_update_delete
BEFORE UPDATE OR DELETE ON public.audit_logs
FOR EACH ROW
EXECUTE FUNCTION public.prevent_audit_log_changes();

DROP TRIGGER IF EXISTS audit_logs_no_truncate
    ON public.audit_logs;

CREATE TRIGGER audit_logs_no_truncate
BEFORE TRUNCATE ON public.audit_logs
FOR EACH STATEMENT
EXECUTE FUNCTION public.prevent_audit_log_changes();

COMMIT;
