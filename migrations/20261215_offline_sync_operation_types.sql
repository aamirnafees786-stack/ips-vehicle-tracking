-- IPS Vehicle Tracking System v0.11.0
-- Staging-only correction: align the offline operation CHECK constraint
-- with the exact operation_type allowlist in app_postgres.py.
-- This migration changes only this CHECK constraint; it does not alter rows,
-- operation IDs, payload hashes, status checks, indexes, or primary keys.

BEGIN;

ALTER TABLE public.offline_sync_operations
    DROP CONSTRAINT IF EXISTS offline_sync_operations_operation_type_check;

ALTER TABLE public.offline_sync_operations
    ADD CONSTRAINT offline_sync_operations_operation_type_check
    CHECK (operation_type IN (
        'receiving',
        'delivery',
        'guest_checkout',
        'payment_update',
        'short_time_waiting_create',
        'short_time_waiting_depart',
        'vehicle_observation_create',
        'parking_observation_create',
        'parking_observation_resolve',
        'notification_read',
        'notification_read_all',
        'account_registration_approve',
        'account_registration_reject',
        'second_vehicle_approval_create',
        'second_vehicle_approval_revoke',
        'staff_management_action',
        'manager_management_action'
    ));

COMMIT;
