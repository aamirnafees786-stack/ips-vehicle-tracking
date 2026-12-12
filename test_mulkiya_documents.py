from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parent
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
MIGRATION = (ROOT / "migrate_vehicle_mulkiya_documents.py").read_text(encoding="utf-8")
BOOTSTRAP = (ROOT / "setup_staging_schema.py").read_text(encoding="utf-8")


class MulkiyaDocumentTests(unittest.TestCase):
    def test_private_document_table_and_index_exist_in_app_setup(self):
        self.assertIn("CREATE TABLE IF NOT EXISTS vehicle_mulkiya_documents", APP)
        self.assertIn("document_bytes BYTEA NOT NULL", APP)
        self.assertIn("ON DELETE CASCADE", APP)
        self.assertIn("idx_vehicle_mulkiya_documents_vehicle", APP)

    def test_upload_accepts_only_magic_checked_pdf_and_images_with_size_limit(self):
        for marker in ("data.startswith(b\"%PDF-\")", "data.startswith(b\"\\xff\\xd8\\xff\")",
                       "data.startswith(b\"\\x89PNG\\r\\n\\x1a\\n\")", "data[:4] == b\"RIFF\" and data[8:12] == b\"WEBP\""):
            self.assertIn(marker, APP)
        self.assertIn("10 * 1024 * 1024 + 1", APP)
        self.assertIn("Only valid PDF, JPG, PNG or WEBP documents are allowed.", APP)

    def test_documents_are_private_and_downloads_require_permission(self):
        self.assertIn('has_permission("view_vehicle_photos")', APP)
        self.assertIn('has_permission("receive_vehicle")', APP)
        self.assertIn('"Cache-Control": "private, no-store"', APP)
        self.assertIn('"X-Content-Type-Options": "nosniff"', APP)
        self.assertIn("ENABLE ROW LEVEL SECURITY", APP)
        self.assertIn("REVOKE ALL ON vehicle_mulkiya_documents FROM anon, authenticated", APP)

    def test_upload_form_is_csrf_protected_and_not_public_path_storage(self):
        self.assertIn('name="_csrf_token" value="{{ csrf }}"', APP)
        self.assertIn('name="mulkiya_document"', APP)
        self.assertNotIn("send_from_directory", APP[APP.find('def vehicle_mulkiya_file'):APP.find('@app.route("/vehicle_condition', APP.find('def vehicle_mulkiya_file'))])

    def test_staging_migration_is_guarded_and_in_bootstrap(self):
        self.assertIn("staging_database_settings()", MIGRATION)
        self.assertIn("ENABLE ROW LEVEL SECURITY", MIGRATION)
        self.assertIn("REVOKE ALL ON public.vehicle_mulkiya_documents FROM anon, authenticated", MIGRATION)
        self.assertIn('migrate_vehicle_mulkiya_documents.py', BOOTSTRAP)


if __name__ == "__main__":
    unittest.main()
