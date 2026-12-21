"""V27: attendance never 500 (missing/legacy tables), bell/badge layout,
one-row Vehicle Records with Details dropdown (online + offline),
passkey CSRF refresh, anti-ghost."""
import os
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_version_v27():
    assert "20261221-v49" in HTML and "20261221-v49" in SW
    assert "20261221-v26" not in HTML and "20261221-v26" not in SW


def test_attendance_route_self_heals_and_never_500():
    assert "_ensure_attendance_tables(con)" in APP
    assert "_attendance_load(con, first, last)" in APP
    assert "SAVEPOINT ips_att_ddl" in APP
    assert "information_schema.columns" in APP
    # no FK in the self-heal DDL: legacy staff.id type cannot block it
    heal = APP.split("def _ensure_attendance_tables")[1].split("def _attendance_table_columns")[0]
    assert "REFERENCES" not in heal


def test_bell_badge_never_overlap():
    assert 'badge.style.cssText = "margin:8px 16px 8px 84px' in APP
    assert "padding-top:58px" in APP  # attendance title clears bell/badge


def test_records_one_row_order_online_and_offline():
    online = APP.split('<h3 id="ips-vehicle-records">')[1].split("</thead>")[0]
    order = [online.index(x) for x in (
        "<th>Ticket</th>", "<th>Vehicle</th>", "<th>Received</th>",
        "<th>Received By</th>", "<th>Delivery</th>",
        "<th>Vehicle Collected By</th>", "<th>Actual Delivered By</th>",
        "<th>Status</th>", "<th>Payment Status</th>", "<th>Action</th>")]
    assert "<th>Plate Number</th>" not in online
    assert "<th>Details</th>" not in online
    assert order == sorted(order)
    assert 'class="ips-record-detail-row" hidden' in APP
    assert "ipsToggleRecordRow" in APP
    offline = JS.split("const headers = [")[1].split("];")[0]
    order = [offline.index(x) for x in (
        '"Ticket"', '"Vehicle"', '"Received"', '"Received By"',
        '"Delivery"', '"Vehicle Collected By"', '"Actual Delivered By"',
        '"Status"', '"Payment Status"', '"Action"')]
    assert '"Plate Number"' not in offline and '"Details"' not in offline
    assert order == sorted(order)
    assert 'detailRow.className = "ips-record-detail-row"' in JS
    assert "detailRow.hidden = true" in JS
    # long fields only in expand row, not in the main row cell
    assert '"Guest: " + dash(v.guest_name)' not in JS
    assert '["Guest", dash(v.guest_name)]' in JS


def test_records_compact_css_both():
    for src in (APP, HTML):
        assert "table.ips-records-one-row{width:1290px" in src.replace("#workspace ", "")
        assert "white-space:nowrap" in src
        assert "height:42px" in src
        assert "position:sticky" in src
        assert ".ips-details-toggle" in src


def test_recently_parked_same_order():
    # V29 superseded: Recently Parked Vehicle column is the plate number.
    assert "<th>Ticket</th><th>Vehicle</th><th>Emirate</th><th>Received</th>" in APP
    assert '["Ticket", "Vehicle", "Emirate", "Received"]' in JS


def test_passkey_csrf_refresh_and_retry():
    assert '"/api/csrf-token"' in APP
    assert "async function freshCsrf()" in APP
    assert "async function postJson(url, body)" in APP
    assert 'postJson("/webauthn/auth/verify"' in APP
    assert 'autocomplete="current-password"' in APP
    assert 'querySelectorAll(".account-links")' in APP


def test_anti_ghost_no_transitions():
    assert "*{transition:none!important;animation:none!important}" in APP
    assert "#workspace *,#workspace *::before" in HTML


# ---- behavioural (fake DB, no real database) -------------------------
for _k, _v in {
    "FLASK_SECRET_KEY": "test-only", "IPS_SKIP_SETUP": "1",
    "IPS_DATABASE_TARGET": "staging",
    "IPS_STAGING_PROJECT_REF": "stagingref123",
    "SUPABASE_DB_HOST": "example.invalid", "SUPABASE_DB_PORT": "5432",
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


class _Cur:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None


class FakeCon:
    """Simulates missing attendance tables + legacy staff columns."""

    def __init__(self, columns=None, fail_ddl=False):
        self.columns = columns or {}
        self.fail_ddl = fail_ddl
        self.ddl = []

    def execute(self, sql, params=None):
        flat = " ".join(sql.split())
        if "information_schema.columns" in flat:
            table = params[0]
            return _Cur([{"column_name": c} for c in self.columns.get(table, [])])
        if flat.startswith(("CREATE", "ALTER")):
            if self.fail_ddl:
                raise RuntimeError("legacy schema boom")
            self.ddl.append(flat)
            return _Cur([])
        if "from users" in flat.lower():
            return _Cur([{"active": 1, "role": "GM", "permissions": "{}", "password": "hash-x"}])
        if "FROM staff s" in flat:
            return _Cur([{"id": 1, "name": "Amir", "focal_id": "F1",
                          "shift_code": 2, "is_reliever": "true"}])
        if "FROM staff_attendance" in flat:
            return _Cur([{"staff_id": 1, "work_date": "2026-12-21",
                          "ot_minutes": "90", "pending_off": "1.5"}])
        return _Cur([])

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


def test_ensure_tables_survives_ddl_failure():
    ips._ATTENDANCE_TABLES_READY = False  # V33 process cache
    con = FakeCon(fail_ddl=True)
    ips._ensure_attendance_tables(con)  # must not raise
    con2 = FakeCon()
    ips._ATTENDANCE_TABLES_READY = False
    ips._ensure_attendance_tables(con2)
    assert any("CREATE TABLE IF NOT EXISTS staff_attendance" in d for d in con2.ddl)


def test_load_missing_tables_gives_empty_sheet():
    staff, entries = ips._attendance_load(FakeCon({}), date(2026, 12, 1), date(2026, 12, 31))
    assert staff == [] and entries == []


def test_load_legacy_types_normalised():
    con = FakeCon({
        "staff": ["id", "name", "focal_id", "active"],  # no archived
        "staff_attendance_shifts": ["staff_id", "shift_code", "is_reliever"],
        "staff_attendance": ["staff_id", "work_date", "ot_minutes"],
    })
    staff, entries = ips._attendance_load(con, date(2026, 12, 1), date(2026, 12, 31))
    assert staff[0]["shift_code"] == "2" and staff[0]["is_reliever"] is True
    assert entries and ips._attendance_int(entries[0]["ot_minutes"]) == 90
    assert ips._attendance_float(entries[0]["pending_off"]) == 1.5
    assert ips._attendance_int("junk") == 0


def test_attendance_route_200_with_missing_tables(monkeypatch):
    monkeypatch.setattr(ips, "database", lambda: FakeCon({}))
    ips.app.config["TESTING"] = True
    with ips.app.test_client() as client:
        with client.session_transaction() as sess:
            sess["user"] = "Admin"
            sess["role"] = "GM"
            import time as _t; sess["_login_at"] = _t.time(); sess["_parking_alert_refresh_epoch"] = _t.time(); sess["_pw_fp"] = ips._password_fingerprint("hash-x")
        resp = client.get("/attendance_sheet")
    assert resp.status_code == 200
    assert b"Attendance Sheet" in resp.data
    assert b"could not be loaded" not in resp.data


def test_csrf_token_endpoint():
    ips.app.config["TESTING"] = True
    with ips.app.test_client() as client:
        resp = client.get("/api/csrf-token")
    assert resp.status_code == 200
    assert resp.get_json()["csrf_token"]
