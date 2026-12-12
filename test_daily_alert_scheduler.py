import importlib.util
import os
import sys
import unittest
import types
import time
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
os.environ.setdefault("FLASK_SECRET_KEY", "test-only-not-a-production-secret")
os.environ.setdefault("SUPABASE_DB_PASSWORD", "test-only-not-a-production-password")
os.environ["IPS_SKIP_SETUP"] = "1"

# Stub the application module so this test suite does not require Flask or DB credentials.
fake_ips = types.ModuleType("app_postgres")
fake_ips.database = lambda: None
fake_ips.refresh_long_parking_alerts = lambda con, now=None: []
fake_ips.refresh_staff_document_alerts = lambda con, today=None: []
sys.modules["app_postgres"] = fake_ips
spec = importlib.util.spec_from_file_location("daily_alert_scheduler", ROOT / "daily_alert_scheduler.py")
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)


class FakeResult:
    def __init__(self, row=None):
        self.row = row
    def fetchone(self):
        return self.row


class FakeConnection:
    def __init__(self, lock=True, run_row=True):
        self.lock = lock
        self.run_row = run_row
        self.calls = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = False
    def execute(self, query, params=None):
        self.calls.append((query, params))
        if "pg_try_advisory_lock" in query:
            return FakeResult({"acquired": self.lock})
        if "INSERT INTO daily_alert_scheduler_runs" in query and "RETURNING run_date" in query:
            return FakeResult({"run_date": "2026-12-11"} if self.run_row else None)
        return FakeResult({"ok": True})
    def commit(self):
        self.commits += 1
    def rollback(self):
        self.rollbacks += 1
    def close(self):
        self.closed = True


class DailyAlertSchedulerTests(unittest.TestCase):
    def test_scheduler_uses_advisory_lock_and_runs_both_alert_families(self):
        con = FakeConnection()
        with patch.object(worker.ips, "database", return_value=con), \
             patch.object(worker.ips, "refresh_long_parking_alerts", return_value=[{"id": 1}]) as parking, \
             patch.object(worker.ips, "refresh_staff_document_alerts", return_value=[{"id": 2}, {"id": 3}]) as docs:
            result = worker.run_daily_alerts(datetime(2026, 12, 11, 2, 5, tzinfo=worker.DUBAI))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["parking_alerts_created"], 1)
        self.assertEqual(result["document_alerts_created"], 2)
        parking.assert_called_once()
        docs.assert_called_once()
        self.assertTrue(any("pg_try_advisory_lock" in q for q, _ in con.calls))
        self.assertTrue(con.closed)
        self.assertEqual(con.commits, 1)

    def test_second_worker_skips_when_lock_is_held(self):
        con = FakeConnection(lock=False)
        with patch.object(worker.ips, "database", return_value=con), \
             patch.object(worker.ips, "refresh_long_parking_alerts") as parking:
            result = worker.run_daily_alerts(datetime(2026, 12, 11, 2, 5, tzinfo=worker.DUBAI))
        self.assertEqual(result["status"], "skipped")
        parking.assert_not_called()
        self.assertTrue(con.closed)

    def test_completed_day_is_not_run_twice(self):
        con = FakeConnection(run_row=False)
        with patch.object(worker.ips, "database", return_value=con), \
             patch.object(worker.ips, "refresh_long_parking_alerts") as parking:
            result = worker.run_daily_alerts(datetime(2026, 12, 11, 2, 5, tzinfo=worker.DUBAI))
        self.assertEqual(result["status"], "already_completed")
        parking.assert_not_called()
        self.assertTrue(con.closed)

    def test_schedule_targets_next_dubai_0205(self):
        before = datetime(2026, 12, 11, 2, 4, tzinfo=worker.DUBAI)
        after = datetime(2026, 12, 11, 2, 6, tzinfo=worker.DUBAI)
        self.assertEqual(worker.seconds_until_next_run(before), 60)
        self.assertEqual(worker.seconds_until_next_run(after), 24 * 60 * 60 - 60)

    def test_legacy_naive_vehicle_timestamps_match_dubai_host_wall_clock(self):
        old_tz = os.environ.get("TZ")
        try:
            os.environ["TZ"] = "Asia/Dubai"
            if hasattr(time, "tzset"):
                time.tzset()
            con = FakeConnection()
            fixed = datetime(2026, 12, 11, 2, 5, tzinfo=worker.DUBAI)
            with patch.object(worker.ips, "database", return_value=con), \
                 patch.object(worker.ips, "refresh_long_parking_alerts", return_value=[]) as parking, \
                 patch.object(worker.ips, "refresh_staff_document_alerts", return_value=[]) as docs:
                result = worker.run_daily_alerts(fixed)
            self.assertEqual(result["status"], "completed")
            self.assertEqual(parking.call_args.kwargs["now"], datetime(2026, 12, 11, 2, 5))
            self.assertEqual(docs.call_args.kwargs["today"].isoformat(), "2026-12-11")
        finally:
            if old_tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old_tz
            if hasattr(time, "tzset"):
                time.tzset()

    def test_application_module_can_be_imported_without_running_setup(self):
        source = (ROOT / "app_postgres.py").read_text()
        self.assertIn('if os.environ.get("IPS_SKIP_SETUP", "").strip() != "1":', source)
        self.assertIn("daily_alert_scheduler_runs", source)


if __name__ == "__main__":
    unittest.main()
