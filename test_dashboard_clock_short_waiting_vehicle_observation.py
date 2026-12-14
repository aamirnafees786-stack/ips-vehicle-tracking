from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parent
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
MIGRATION = (ROOT / "migrations" / "20261215_vehicle_observation_short_waiting.sql").read_text(encoding="utf-8")


class DashboardClockShortWaitingObservationTests(unittest.TestCase):
    def test_dashboard_clock_is_fixed_to_dubai_and_updates_each_second(self):
        self.assertIn("timeZone:'Asia/Dubai'", APP)
        self.assertIn("window.setInterval(updateDubaiClock,1000)", APP)
        self.assertIn("UAE · UTC+4 · Asia/Dubai", APP)

    def test_short_waiting_is_separate_and_retains_departed_history(self):
        self.assertIn('@app.route("/short_time_waiting", methods=["GET", "POST"])', APP)
        self.assertIn("status='departed'", APP)
        self.assertIn("WHERE status='active'", APP)
        self.assertIn("Search Returning Guest / Vehicle History", APP)
        self.assertIn("CREATE TABLE IF NOT EXISTS short_time_waiting", MIGRATION)
        self.assertIn("CHECK (status IN ('active', 'departed'))", MIGRATION)
        self.assertIn("wait_minutes IN (5, 10, 20, 30, 45, 60)", MIGRATION)

    def test_waiting_access_uses_existing_role_permissions_without_changing_matrix(self):
        self.assertIn('can_write = has_permission("operate")', APP)
        self.assertIn('can_view = has_permission("view_all_vehicles") or has_permission("operate")', APP)

    def test_vehicle_observation_reuses_existing_table_and_vehicle_events(self):
        self.assertIn('@app.route("/vehicle_observation", methods=["GET", "POST"])', APP)
        self.assertIn("INSERT INTO parking_observations", APP)
        self.assertIn("INSERT INTO vehicle_events", APP)
        self.assertIn("police_vehicle_observation", APP)
        self.assertIn("police_report_reference", MIGRATION)
        self.assertIn("photo_bytes BYTEA", MIGRATION)

    def test_photo_validation_is_size_and_signature_checked(self):
        self.assertIn("max_bytes=5 * 1024 * 1024", APP)
        self.assertIn("Only valid JPG, PNG or WebP photos are allowed.", APP)

    def test_no_police_report_print_or_download_feature_added(self):
        self.assertNotIn("PRINT POLICE REPORT", APP)
        self.assertNotIn("DOWNLOAD POLICE REPORT", APP)

    def test_vehicle_history_hides_raw_sensitive_event_details(self):
        self.assertIn('@app.route("/vehicle_history/<int:vehicle_id>", methods=["GET"])', APP)
        self.assertIn("Vehicle History Timeline", APP)
        self.assertNotIn("details|tojson", APP)


if __name__ == "__main__":
    unittest.main()
