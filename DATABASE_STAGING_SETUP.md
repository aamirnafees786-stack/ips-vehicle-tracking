# IPS v0.11 — Safe Staging Database Configuration

## Important safety rules

- The application no longer has a default Supabase host, database name, port or username.
- `IPS_DATABASE_TARGET` is mandatory. It must explicitly be `staging` or `production`.
- Staging requires `IPS_STAGING_PROJECT_REF`, and `SUPABASE_DB_USER` must equal `postgres.<staging-project-ref>`.
- The known historical production Supabase username is denied in staging mode.
- Production mode is blocked unless `IPS_ALLOW_PRODUCTION_DATABASE=YES` is deliberately set.
- Legacy one-off migration scripts (`migrate_guest_checkout.py`, `migrate_ticket_features.py`, `migrate_to_supabase.py`, and `verify_migration.py`) are now staging-only.
- `check_supabase.py` is read-only and staging-only.
- `backup_service.py` remains a separately production-pinned backup utility; do not use it for staging tests.

## Configure staging privately

1. Copy `.env.staging.example` to a private `.env` file on the approved staging host.
2. Fill in the staging project's own pooler host and project reference. Set the user to `postgres.<same-staging-project-ref>`.
3. Set the staging database password and a strong `FLASK_SECRET_KEY` locally. Do not send either secret in chat or commit `.env`.
4. In a shell, load the private file with `set -a; . ./.env; set +a` (or configure the same values in the service manager). The app and scheduler must use the same staging variables.
5. Confirm the application host timezone. Legacy `vehicles.received_time` values are naive local timestamps created by `datetime.now()`. The app and worker must run on the same host/timezone convention. For Dubai-local legacy data, the host timezone must be `Asia/Dubai`.

Example read-only timezone check:

```sh
timedatectl show -p Timezone --value
```

Expected for Dubai-local legacy timestamps: `Asia/Dubai`.

## Safe staging sequence

Run each command only after loading the private staging environment:

```sh
python check_supabase.py
IPS_CONFIRM_STAGING_SCHEMA=YES python setup_staging_schema.py
python -m unittest discover -v
python daily_alert_scheduler.py --run-once
```

`check_supabase.py` only lists public table names. `setup_staging_schema.py` is the only command above that applies application schema setup; it refuses to run unless the target is staging and the explicit confirmation variable is set. `daily_alert_scheduler.py --run-once` writes alert and scheduler records to the selected database, so run it only against the backed-up staging project.

## Timezone and old vehicle timestamps

The current legacy convention is preserved: naive `received_time` values are interpreted as local wall-clock values, and explicit-offset values are normalized to the host's local timezone. The scheduler converts Dubai's scheduled instant to the host's local naive representation before comparing it with those values. This is compatible only if the web app and scheduler share the same host timezone. Verify `Asia/Dubai` before staging execution and inspect representative staging timestamps against known Dubai receiving times. No production timestamp conversion or rewrite is included.

## Current test boundary

Local unit tests use mocked database connections. They do not prove staging connectivity, schema compatibility, alert row counts, notification delivery, or production readiness. A successful staging `check_supabase.py` plus reviewed staging run ledger and notification records are required before calling the scheduler integration-tested.


Guest vehicle details migration: `migrate_guest_vehicle_details.py` adds separate permanent guest contact country/code/number, vehicle model, Mulkiya number/expiry, key status and vehicle issue fields. It is included in the guarded staging bootstrap. The delivery identity mobile remains a separate verification field.
