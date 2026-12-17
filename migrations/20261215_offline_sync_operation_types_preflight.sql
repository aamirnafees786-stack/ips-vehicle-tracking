-- READ-ONLY preflight. Safe to inspect on staging; do not expose credentials.
SELECT
    current_database() AS database_name,
    current_schema() AS current_schema,
    current_user AS database_role;

SELECT
    c.conname,
    pg_get_constraintdef(c.oid) AS constraint_definition
FROM pg_constraint c
JOIN pg_class t ON t.oid = c.conrelid
JOIN pg_namespace n ON n.oid = t.relnamespace
WHERE n.nspname = 'public'
  AND t.relname = 'offline_sync_operations'
  AND c.contype = 'c'
ORDER BY c.conname;

SELECT operation_type, COUNT(*) AS existing_rows
FROM public.offline_sync_operations
GROUP BY operation_type
ORDER BY operation_type;
