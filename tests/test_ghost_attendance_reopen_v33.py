from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text()
HTML = (ROOT / "static/offline-work-v2.html").read_text()
SW = (ROOT / "static/service-worker.js").read_text()


def test_no_shimmer_animation_anywhere():
    # V32 moving shimmer ghosted text while scrolling; V33 is static.
    assert "@keyframes ips-tap-process" not in APP
    assert "@keyframes ips-tap-process" not in HTML
    assert "ips-tap-process .7s" not in APP
    assert "ips-tap-process .7s" not in HTML
    assert "background:#cfe9f7!important" in APP
    assert "background:#cfe9f7!important" in HTML
    assert "background:#c9ecd4!important" in APP
    assert "background:#c9ecd4!important" in HTML


def test_attendance_ensure_is_cached_not_84_queries():
    assert "_ATTENDANCE_TABLES_READY" in APP
    assert "if _ATTENDANCE_TABLES_READY:\n        return" in APP
    assert "information_schema.tables" in APP
    # DDL still exists for a genuinely missing table (self-heal kept).
    assert "CREATE TABLE IF NOT EXISTS staff_attendance" in APP


def test_reopen_heartbeat_guard():
    assert "ips_last_seen_v1" in APP
    assert "internalNav" in APP  # V44
    assert "pagehide" in APP
    assert "visibilitychange" in APP
    # Remember-me still bypasses; refresh (small gap) stays.
    assert "if (remember)" in APP
    assert 'navType === "reload"' in APP


def test_online_splash_present():
    assert 'id="ipsSplash"' in APP
    assert "Vehicle Tracking System" in APP
    assert "DOMContentLoaded" in APP


def test_staff_table_headers_nowrap():
    assert ".ips-staff-report-table th{font-size:10.5px" in APP
    assert "#workspace .ips-staff-report-table th{font-size:10.5px" in HTML
    assert "width:34%" in APP
    assert "width:34%" in HTML


def test_status_message_wraps_not_truncated():
    assert ".status,#lockMessage,#message{white-space:normal!important" in HTML


def test_version_v34():
    assert "20261222-v55" in SW
    assert "20261222-v55" in HTML
    assert "20261221-v32" not in SW
