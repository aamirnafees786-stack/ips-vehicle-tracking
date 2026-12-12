"""Standalone daily alert worker for IPS Vehicle Tracking System.

Run as a separate service/process, not from a Flask request or dashboard.
Requires the same SUPABASE_DB_PASSWORD and FLASK_SECRET_KEY environment
variables as app_postgres.py. No database schema setup is run by this worker.
"""
import argparse
import os
import sys
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

# Import application logic without invoking setup() / schema migrations.
os.environ["IPS_SKIP_SETUP"] = "1"
import app_postgres as ips  # noqa: E402

DUBAI = ZoneInfo("Asia/Dubai")
# PostgreSQL session-level advisory lock prevents two worker instances running
# the daily task concurrently. The numeric key is reserved for this worker.
ADVISORY_LOCK_KEY = 731904112


def run_daily_alerts(now=None):
    """Run both alert refreshers atomically once per Dubai calendar date."""
    now = now or datetime.now(DUBAI)
    if now.tzinfo is None:
        now = now.replace(tzinfo=DUBAI)
    now = now.astimezone(DUBAI)
    run_date = now.date()
    # Vehicle receiving timestamps are legacy naive local timestamps written
    # with datetime.now() by the web app. Convert Dubai scheduler time to the
    # host's local timezone to compare in that same convention.
    vehicle_now = now.astimezone().replace(tzinfo=None)

    con = ips.database()
    locked = False
    try:
        lock_row = con.execute(
            "SELECT pg_try_advisory_lock(?) AS acquired",
            (ADVISORY_LOCK_KEY,)
        ).fetchone()
        locked = bool(lock_row and lock_row.get("acquired"))
        if not locked:
            return {"status": "skipped", "reason": "another scheduler holds the lock",
                    "run_date": run_date.isoformat()}

        run_row = con.execute("""
            INSERT INTO daily_alert_scheduler_runs (run_date, status, started_at)
            VALUES (?, 'running', NOW())
            ON CONFLICT (run_date) DO UPDATE SET
                status='running', started_at=NOW(), finished_at=NULL,
                parking_alerts_created=0, document_alerts_created=0,
                error_message=''
            WHERE daily_alert_scheduler_runs.status <> 'completed'
            RETURNING run_date
        """, (run_date,)).fetchone()
        if not run_row:
            return {"status": "already_completed", "run_date": run_date.isoformat()}

        parking = ips.refresh_long_parking_alerts(con, now=vehicle_now)
        documents = ips.refresh_staff_document_alerts(con, today=run_date)
        con.execute("""
            UPDATE daily_alert_scheduler_runs
            SET status='completed', finished_at=NOW(),
                parking_alerts_created=?, document_alerts_created=?,
                error_message=''
            WHERE run_date=?
        """, (len(parking), len(documents), run_date))
        con.commit()
        return {
            "status": "completed",
            "run_date": run_date.isoformat(),
            "parking_alerts_created": len(parking),
            "document_alerts_created": len(documents),
        }
    except Exception as exc:
        con.rollback()
        if locked:
            try:
                con.execute("""
                    INSERT INTO daily_alert_scheduler_runs
                        (run_date, status, finished_at, error_message)
                    VALUES (?, 'failed', NOW(), ?)
                    ON CONFLICT (run_date) DO UPDATE SET
                        status='failed', finished_at=NOW(), error_message=EXCLUDED.error_message
                    WHERE daily_alert_scheduler_runs.status <> 'completed'
                """, (run_date, str(exc)[:1000]))
                con.commit()
            except Exception:
                con.rollback()
        raise
    finally:
        con.close()  # also releases the session advisory lock


def seconds_until_next_run(now=None, hour=2, minute=5):
    now = now or datetime.now(DUBAI)
    if now.tzinfo is None:
        now = now.replace(tzinfo=DUBAI)
    now = now.astimezone(DUBAI)
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return max(1, int((target - now).total_seconds()))


def _run_with_retry():
    while True:
        try:
            result = run_daily_alerts()
            print(result, flush=True)
            return
        except Exception as exc:
            print(f"IPS daily alert scheduler failed: {type(exc).__name__}: {exc}; retrying in 15 minutes",
                  file=sys.stderr, flush=True)
            time.sleep(15 * 60)


def run_forever(hour=2, minute=5):
    print(f"IPS daily alert scheduler active; daily run at {hour:02d}:{minute:02d} Asia/Dubai", flush=True)
    # Catch up immediately after service start/restart. The per-date run ledger
    # makes this harmless if today's scheduled run has already completed.
    _run_with_retry()
    while True:
        delay = seconds_until_next_run(hour=hour, minute=minute)
        time.sleep(delay)
        _run_with_retry()


def main():
    parser = argparse.ArgumentParser(description="IPS daily alert scheduler")
    parser.add_argument("--run-once", action="store_true",
                        help="execute now and exit (for staging/manual verification)")
    parser.add_argument("--hour", type=int, default=int(os.getenv("IPS_ALERT_SCHEDULER_HOUR", "2")))
    parser.add_argument("--minute", type=int, default=int(os.getenv("IPS_ALERT_SCHEDULER_MINUTE", "5")))
    args = parser.parse_args()
    if not (0 <= args.hour <= 23 and 0 <= args.minute <= 59):
        parser.error("--hour must be 0-23 and --minute must be 0-59")
    if args.run_once:
        print(run_daily_alerts(), flush=True)
    else:
        run_forever(args.hour, args.minute)


if __name__ == "__main__":
    main()
