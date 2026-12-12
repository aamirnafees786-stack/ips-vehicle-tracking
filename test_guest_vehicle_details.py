from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parent
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
OFFLINE_HTML = (ROOT / "static" / "offline-work.html").read_text(encoding="utf-8")
OFFLINE_JS = (ROOT / "static" / "offline-work.js").read_text(encoding="utf-8")
MIGRATION = (ROOT / "migrate_guest_vehicle_details.py").read_text(encoding="utf-8")
BOOTSTRAP = (ROOT / "setup_staging_schema.py").read_text(encoding="utf-8")


class GuestVehicleDetailsTests(unittest.TestCase):
    def test_new_columns_are_added_idempotently_by_application_setup(self):
        for column in ("guest_contact_country", "guest_contact_country_code", "guest_contact_number",
                       "vehicle_model", "mulkiya_number", "mulkiya_expiry_date", "key_status",
                       "vehicle_issue", "vehicle_issue_details"):
            self.assertIn(f"ADD COLUMN IF NOT EXISTS {column}", APP)
            self.assertIn(f"ADD COLUMN IF NOT EXISTS {column}", MIGRATION)

    def test_guest_contact_is_separate_from_delivery_identity_mobile(self):
        self.assertIn("guest_contact_number", APP)
        self.assertIn("delivery_mobile", APP)
        self.assertIn("guest permanent contact number", APP.lower())
        self.assertIn("Separate from delivery identity mobile", OFFLINE_HTML)

    def test_online_and_offline_receiving_capture_new_fields(self):
        for field in ("guest_contact_country", "guest_contact_country_code", "guest_contact_number",
                      "vehicle_model", "mulkiya_number", "mulkiya_expiry_date", "key_status",
                      "vehicle_issue", "vehicle_issue_details"):
            self.assertIn(f'name="{field}"', APP)
            self.assertIn(f'id="{field}"', OFFLINE_HTML)
            self.assertIn(f'{field}:$("{field}")', OFFLINE_JS)
            self.assertIn(field, APP[APP.find('def offline_sync_api'):])

    def test_guest_contact_and_country_code_are_validated(self):
        self.assertIn("guest_codes.get(guest_contact_country) != guest_contact_country_code", APP)
        self.assertIn("6 <= len(guest_contact_number) <= 15", APP)

    def test_key_status_and_vehicle_issue_are_allowlisted(self):
        self.assertIn('"Key Forgotten in Car"', APP)
        self.assertIn('"Battery Down"', APP)
        self.assertIn('"Tyre Punctured"', APP)

    def test_search_and_vehicle_correction_include_new_details(self):
        search = APP[APP.find('if q:'):APP.find('rows = []', APP.find('if q:'))]
        self.assertIn("guest_contact_number LIKE ?", search)
        self.assertIn("mulkiya_number LIKE ?", search)
        edit = APP[APP.find('def edit_vehicle'):APP.find('@app.route("/archive_vehicle', APP.find('def edit_vehicle'))]
        self.assertIn('"vehicle_model"', edit)
        self.assertIn('"mulkiya_expiry_date"', edit)
        self.assertIn('"guest_contact_number"', edit)

    def test_staging_bootstrap_calls_guarded_additive_migration(self):
        self.assertIn('migrate_guest_vehicle_details.py', BOOTSTRAP)
        self.assertIn('staging_database_settings()', MIGRATION)


if __name__ == "__main__":
    unittest.main()
