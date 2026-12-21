"""V13: no-photo observation sync must not insert NULL into NOT NULL
photo columns (staging NotNullViolation on photo_filename)."""
from pathlib import Path

ROOT = Path(__file__).parent.parent
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_version_v13():
    assert "20261221-v46" in HTML
    assert "ips-offline-v2-shell-20261221-v46" in SW
    assert "same-look-v12" not in HTML + SW


def test_no_photo_defaults_everywhere():
    # No insert path may start photo fields as None any more.
    assert "photo_bytes = photo_mime = photo_filename = None" not in APP
    assert APP.count('photo_bytes, photo_mime, photo_filename = None, None, ""') >= 4
    # Online observation route coerces _valid_uploaded_image Nones.
    assert 'photo_bytes or None, photo_mime or None, photo_filename or ""' in APP
    # Empty photo must not trip signature validation.
    assert "if photo_bytes is not None:" not in APP


def test_setup_migration_defaults_and_drop_not_null():
    for col in ("photo_filename", "photo_mime", "photo_bytes",
                "police_report_reference", "resolved_by", "resolution_note"):
        assert f'("{col}",' in APP
    assert "ALTER COLUMN {_col} SET DEFAULT {_default}" in APP
    assert "ALTER COLUMN {_col} DROP NOT NULL" in APP
    assert "ALTER TABLE parking_observations ALTER COLUMN vehicle_id DROP NOT NULL" in APP
    assert "ALTER TABLE parking_observations ALTER COLUMN resolved_at DROP NOT NULL" in APP


def test_observation_insert_paths_present():
    # Online manual, online police, offline sync police + degraded, offline manual.
    assert APP.count("INSERT INTO parking_observations") == 6  # V39: +brand/colour/found insert path
