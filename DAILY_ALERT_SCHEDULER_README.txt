IPS DAILY ALERT SCHEDULER — PATCH 0.10 WORKING NOTES
===================================================

Purpose
-------
Runs independently of the Flask dashboard and creates:
- Long-parking alerts at 7 and 15 whole elapsed days for non-archived,
  undelivered vehicles.
- Emirates ID and Driving Licence reminders 7 days before expiry, on the
  expiry date, and while expired (once per document/date/alert type).

Runtime
-------
Run as a separate persistent process:
    python daily_alert_scheduler.py

Default daily schedule: 02:05 Asia/Dubai.
On service start/restart, the worker also performs an idempotent catch-up run.
For controlled manual/staging verification:
    python daily_alert_scheduler.py --run-once

Optional environment variables:
- FLASK_SECRET_KEY (required by app_postgres module import)
- SUPABASE_DB_HOST / PORT / NAME / USER (required; no defaults)
- IPS_STAGING_PROJECT_REF (must match the staging pooler username)
- SUPABASE_DB_PASSWORD (required to connect)
- IPS_DATABASE_TARGET=staging (required; production is blocked unless explicitly approved)
- IPS_ALERT_SCHEDULER_HOUR (0-23; default 2)
- IPS_ALERT_SCHEDULER_MINUTE (0-59; default 5)

The worker imports the existing application alert functions with
IPS_SKIP_SETUP=1 and uses the fail-closed `ips_db_config.py` settings. It does NOT call setup() and does NOT run schema changes.
The normal web application setup() creates daily_alert_scheduler_runs when
the updated application is started. Apply the source/schema only to a
backed-up staging database first, after explicit operator approval.

Safety and duplicate handling
-----------------------------
- PostgreSQL session advisory lock prevents concurrent worker instances.
- daily_alert_scheduler_runs records one completed run per Dubai calendar date.
- Existing unique keys in parking_alerts and staff_document_alerts remain the
  final duplicate guard.
- Notification rows are created only when a new alert row is inserted.
- Alert rows, notification rows, audit rows and scheduler run status commit
  together in one database transaction.
- A failed transaction is rolled back and recorded as a failed scheduler run;
  a subsequent same-day retry can retry the task.
- The scheduler never modifies vehicle receiving/delivery records or staff
  document values.

Operations
----------
Use a service manager (for example systemd) to keep the process running.
daily-alert-scheduler.service.example is a template only. Set a dedicated
least-privilege service account, environment file and correct paths before
installation. Do not run two unrelated worker copies unless intentionally
testing the advisory lock.

Not done / not claimed
----------------------
- No production database was connected or changed.
- No staging database was connected.
- The worker has not been installed as a service or started on a server.
- No GitHub push or deployment was performed.
- Runtime DB behavior still needs a backed-up staging test, including
  verifying server timezone assumptions for legacy naive received_time values.
