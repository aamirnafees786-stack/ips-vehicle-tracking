"""V14: no-photo rows must satisfy photo_mime CHECK constraints:
photo_bytes/photo_mime NULL, photo_filename '' (NOT NULL)."""
from pathlib import Path

ROOT = Path(__file__).parent.parent
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_version_v14():
    assert "20261219-same-look-v20" in HTML
    assert "ips-offline-v2-shell-20261219-same-look-v20" in SW
    assert "same-look-v13" not in HTML + SW


def test_no_photo_mime_is_none_not_empty():
    # '' mime violates parking_observations_photo_mime_check.
    assert 'photo_bytes, photo_mime, photo_filename = b"", "", ""' not in APP
    assert APP.count('photo_bytes, photo_mime, photo_filename = None, None, ""') >= 4
    assert 'photo_bytes or None, photo_mime or None, photo_filename or ""' in APP
    assert 'photo_mime or ""' not in APP


def test_migration_constraint_and_defaults():
    for constraint in ("parking_observations_photo_mime_check",
                       "guest_valuables_photo_mime_check",
                       "vehicle_condition_reports_photo_mime_check"):
        assert constraint in APP
    assert "DROP CONSTRAINT IF EXISTS {_constraint}" in APP
    assert "(photo_bytes IS NULL AND (photo_mime IS NULL OR photo_mime = ''))" in APP
    assert "photo_mime IN ('image/jpeg', 'image/png', 'image/webp')" in APP
    assert '("photo_mime", "NULL")' in APP
    assert '("photo_bytes", "NULL")' in APP
    assert '("photo_filename", "\'\'")' in APP
    # Optional photo tables are existence-guarded so setup cannot fail.
    assert "information_schema.columns" in APP
