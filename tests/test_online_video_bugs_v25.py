"""Online-video bugs (2026-12-21, valet account): EXPORT PDF 500,
ATTENDANCE SHEET 500, passkey CSRF JSON error, valet seeing ADMIN
clear-data link. Behavioural tests use a fake DB; no real database.
"""
import os
import time
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
REQ = (ROOT / "requirements.txt").read_text(encoding="utf-8")


def test_reportlab_in_requirements_and_pdf_import_guarded():
    # Root cause of EXPORT PDF 500: route imports reportlab but it was
    # never in requirements.txt, so Render never installed it.
    assert "reportlab" in REQ
    assert "from reportlab.lib import colors" in APP
    assert "except ImportError:" in APP
    assert "PDF export is temporarily unavailable" in APP


def test_admin_links_gated_by_route_permission():
    # Valet has manage_ticket_settings but NOT clear_old_data; the
    # ADMIN links must follow their own route gates, not the section.
    assert "{% if has_permission('clear_old_data') %}" in APP
    # V55: both ADMIN links moved from the ticket-settings page into
    # the corner menu directly above LOGOUT, same route gates.
    assert ('{% if is_gm() or session.get(\'role\') == \'IPS Area Manager\' %}'
            '<a href="/audit_logs">ADMIN: VIEW AUDIT HISTORY</a>') in APP
    assert ('{% if has_permission(\'clear_old_data\') %}'
            '<a href="/clear_vehicle_data">ADMIN: CLEAR OLD VEHICLE DATA</a>') in APP
    # Ticket settings stay available to valet (next-ticket is a valet
    # job and the offline menu mirrors this same permission).
    valet = APP.split('"Valet Staff": {')[1].split("},")[0]
    assert '"manage_ticket_settings": True' in valet
    assert '"clear_old_data": False' in valet


def test_passkey_js_handles_non_json_and_csrf_returns_json():
    assert 'request.path.startswith(("/webauthn/", "/api/"))' in APP
    assert '"message": "Session check failed. Refresh the page' in APP
    # Login + register JS must never throw "is not valid JSON" again.
    assert APP.count(".json().catch(") >= 4
    assert "optionsResponse.json().catch" in APP
    assert "start.json().catch" in APP


def test_attendance_setup_adds_missing_columns_idempotently():
    assert "ALTER TABLE staff_attendance ADD COLUMN IF NOT EXISTS" in APP
    assert ("ALTER TABLE staff_attendance_shifts "
            "ADD COLUMN IF NOT EXISTS") in APP
    assert "_ensure_attendance_tables" in APP  # v27 self-heal, no 500 page


def test_bell_not_fixed_and_status_emoji_preserved():
    assert "#ips-notification-root{position:absolute" in APP
    assert "#ips-notification-root{position:fixed" not in APP
    assert "🟢" in APP and "🔴" in APP


# ---- behavioural (fake DB) -------------------------------------------

for _k, _v in {
    "FLASK_SECRET_KEY": "test-only",
    "IPS_SKIP_SETUP": "1",
    "IPS_DATABASE_TARGET": "staging",
    "IPS_STAGING_PROJECT_REF": "stagingref123",
    "SUPABASE_DB_HOST": "example.invalid",
    "SUPABASE_DB_PORT": "5432",
    "SUPABASE_DB_NAME": "postgres",
    "SUPABASE_DB_USER": "postgres.stagingref123",
    "SUPABASE_DB_PASSWORD": "test-only",
    "SESSION_COOKIE_SECURE": "false",
}.items():
    os.environ.setdefault(_k, _v)

pytest.importorskip("flask")
pytest.importorskip("psycopg")
pytest.importorskip("webauthn")
import app_postgres as ips  # noqa: E402

ips.app.config["TESTING"] = False
ips.app.config["PROPAGATE_EXCEPTIONS"] = False

STAFF = [{"id": 1, "name": "Amir", "focal_id": "F1",
          "shift_code": "1", "is_reliever": 0}]


def _entry(**kw):
    e = {"id": 1, "staff_id": 1, "username": "amir", "staff_name": "Amir",
         "focal_id": "F1", "work_date": date(2026, 12, 21),
         "shift_code": "1",
         "in_at": datetime(2026, 12, 21, 8, 5, tzinfo=timezone.utc),
         "out_at": datetime(2026, 12, 21, 21, 30, tzinfo=timezone.utc),
         "ot_minutes": 90, "pending_off": Decimal("1.5"),
         "is_reliever_cover": 0, "covered_staff_id": None,
         "covered_staff_name": "", "source": "auto-login",
         "edited_by": "", "edit_note": ""}
    e.update(kw)
    return e


class _Cur:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class _Fake:
    entries = []
    fail_attendance = False

    def execute(self, q, p=None):
        ql = q.lower()
        if _Fake.fail_attendance and "attendance" in ql:
            raise Exception('relation "staff_attendance" does not exist')
        if "from staff s" in ql:
            return _Cur(STAFF)
        if "from staff_attendance" in ql:
            return _Cur(_Fake.entries)
        if "from vehicles" in ql:
            return _Cur([])
        if "from users" in ql:
            return _Cur([{"active": 1, "role": "Valet Staff",
                          "permissions": "{}", "password": "hash-x"}])
        return _Cur([])

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


@pytest.fixture()
def client():
    real = ips.database
    ips.database = lambda: _Fake()
    _Fake.entries = []
    _Fake.fail_attendance = False
    c = ips.app.test_client()
    with c.session_transaction() as s:
        s["user"] = "amir"
        s["role"] = "Valet Staff"
        s["_login_at"] = time.time()
        s["_pw_fp"] = ips._password_fingerprint("hash-x")
        s["_parking_alert_refresh_epoch"] = time.time()
    yield c
    ips.database = real


def test_attendance_sheet_renders_all_row_shapes(client):
    for entries in (
        [_entry()],  # timestamptz + Decimal pending_off
        [_entry(in_at=datetime(2026, 12, 21, 8, 5), out_at=None)],  # naive
        [_entry(in_at="2026-12-21 08:05:00+00:00")],  # text column
        [_entry(work_date=datetime(2026, 12, 21))],  # datetime work_date
        [_entry(ot_minutes=None, pending_off=None)],
        [],  # empty month
    ):
        _Fake.entries = entries
        r = client.get("/attendance_sheet?month=2026-12")
        assert r.status_code == 200, r.data[:200]
        assert b"Attendance Sheet" in r.data


def test_attendance_sheet_db_failure_is_friendly_page(client):
    # V27: route self-heals missing/legacy attendance tables and
    # renders an empty sheet instead of the friendly 500 page.
    _Fake.fail_attendance = True
    r = client.get("/attendance_sheet?month=2026-12")
    assert r.status_code == 200
    assert b"Attendance Sheet" in r.data
    assert b"Internal Server Error" not in r.data


def test_export_pdf_returns_real_pdf_for_valet(client):
    pytest.importorskip("reportlab")
    r = client.get("/export_pdf")
    assert r.status_code == 200
    assert r.data.startswith(b"%PDF")
    assert "application/pdf" in r.content_type


def test_csrf_failure_is_json_for_webauthn_and_api(client):
    for path in ("/webauthn/auth/options", "/webauthn/register/options",
                 "/api/offline-sync"):
        r = client.post(path, json={})
        assert r.status_code == 403, path
        body = r.get_json()
        assert body and body["ok"] is False
        assert "Refresh the page" in body["message"]


def test_csrf_failure_stays_plain_text_for_forms(client):
    r = client.post("/ticket_setting", data={"next_ticket": "5"})
    assert r.status_code == 403
    assert b"CSRF validation failed" in r.data
