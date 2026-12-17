-- READ-ONLY postflight. Expected operation_type CHECK list: 17 values.
SELECT
    c.conname,
    pg_get_constraintdef(c.oid) AS constraint_definition
FROM pg_constraint c
JOIN pg_class t ON t.oid = c.conrelid
JOIN pg_namespace n ON n.oid = t.relnamespace
WHERE n.nspname = 'public'
  AND t.relname = 'offline_sync_operations'
  AND c.contype = 'c'
  AND c.conname = 'offline_sync_operations_operation_type_check';

SELECT operation_type, COUNT(*) AS existing_rows
FROM public.offline_sync_operations
GROUP BY operation_type
ORDER BY operation_type;
