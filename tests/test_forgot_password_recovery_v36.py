"""V36: professional Forgot Password, Admin recovery codes,
staff 2 self resets then Admin approval (Aamir). Fake DB only."""
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_version_v36():
    assert "20261221-v42" in HTML and "20261221-v42" in SW
    assert "20261221-v35" not in HTML and "20261221-v35" not in SW


def test_forgot_page_professional_design():
    assert "_professional_auth_page" in APP
    assert "brand-header" in APP and "🟢 ONLINE" in APP
    assert "Admin: Use a Recovery Code" in APP
    assert "Admin: Fingerprint / Passkey" in APP
    assert "Staff: Request Admin Approval" in APP
    assert "Back to Login" in APP
    assert "Self-service email password reset is not available" not in APP
    assert "Staff can reset their own password 2 times" in APP
    assert "Remaining self password resets" in APP
    assert "Admin self password reset: unlimited" in APP


def test_recovery_security_shape():
    assert "_recovery_code_hash" in APP
    assert "code_hash" in APP and "used_at IS NULL" in APP
    assert "expires_at > NOW()" in APP
    assert "_recovery_rate_key" in APP
    assert "login_is_locked" in APP
    assert "admin_recovery_code_reset" in APP
    assert "self_password_reset_count" in APP
    assert "self_count >= 2" in APP
    assert "self_password_reset_count=0" in APP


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
from werkzeug.security import check_password_hash, generate_password_hash  # noqa: E402

ips.app.config["TESTING"] = False
ips.app.config["PROPAGATE_EXCEPTIONS"] = False


class _Cur:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class _Fake:
    users = {}
    codes = []
    requests = []
    audits = []
    failures = 0
    locked = False

    @classmethod
    def reset(cls):
        cls.users = {
            "admin": {"id": 1, "username": "Admin", "role": "admin",
                      "active": 1, "permissions": "{}",
                      "password": generate_password_hash("admin-pass-123"),
                      "self_password_reset_count": 0},
            "amir": {"id": 7, "username": "Amir", "role": "Valet Staff",
                     "active": 1, "permissions": "{}",
                     "password": generate_password_hash("staff-pass-123"),
                     "self_password_reset_count": 0},
        }
        cls.codes = []
        cls.requests = []
        cls.audits = []
        cls.failures = 0
        cls.locked = False
        ips._RECOVERY_TABLES_READY = False

    def _user_by_param(self, ql, p):
        if not p:
            return None
        for u in _Fake.users.values():
            if str(p[0]).casefold() == u["username"].casefold() or p[0] == u["id"]:
                if "role in ('admin','gm')" in ql and u["role"] not in ("admin", "GM"):
                    return None
                return u
        return None

    def execute(self, q, p=None):
        ql = " ".join(q.lower().split())
        p = tuple(p or ())
        if ql.startswith(("savepoint", "release", "rollback to",
                          "create table", "create index", "alter table")):
            return _Cur([])
        if "from login_attempts" in ql:
            return _Cur([{"locked": _Fake.locked}])
        if "insert into login_attempts" in ql:
            _Fake.failures += 1
            if _Fake.failures >= 5:
                _Fake.locked = True
            return _Cur([])
        if "delete from login_attempts" in ql:
            _Fake.failures = 0
            _Fake.locked = False
            return _Cur([])
        if "insert into audit_logs" in ql:
            _Fake.audits.append(p)
            return _Cur([])
        if "update password_recovery_codes set used_at" in ql:
            for c in _Fake.codes:
                if c["user_id"] == p[0] and c["code_hash"] == p[1] and not c["used"]:
                    c["used"] = True
                    return _Cur([{"id": c["id"]}])
            return _Cur([])
        if "delete from password_recovery_codes" in ql:
            _Fake.codes = [c for c in _Fake.codes
                           if c["used"] or c["user_id"] != p[0]]
            return _Cur([])
        if "insert into password_recovery_codes" in ql:
            _Fake.codes.append({"id": len(_Fake.codes) + 1,
                                "user_id": p[0], "username": p[1],
                                "code_hash": p[2], "used": False})
            return _Cur([])
        if "from password_reset_requests" in ql:
            if "where id=?" in ql:
                rows = [r for r in _Fake.requests
                        if r["id"] == p[0] and r["status"] == "pending"]
            elif "lower(username)" in ql:
                rows = [r for r in _Fake.requests
                        if r["username"].casefold() == str(p[0]).casefold()
                        and r["status"] == "pending"]
            else:
                rows = list(_Fake.requests)
            return _Cur(rows)
        if "insert into password_reset_requests" in ql:
            _Fake.requests.append({
                "id": len(_Fake.requests) + 1, "username": p[0],
                "requested_role": p[1], "status": "pending",
                "requested_at": "now", "reviewed_at": None,
                "reviewed_by": None})
            return _Cur([])
        if "update password_reset_requests" in ql:
            for r in _Fake.requests:
                if r["id"] == p[1]:
                    r["status"] = "approved" if "approved" in ql else "rejected"
                    r["reviewed_by"] = p[0]
            return _Cur([])
        if "update users set password" in ql:
            for u in _Fake.users.values():
                if u["id"] == p[1]:
                    u["password"] = p[0]
                    if "self_password_reset_count=coalesce" in ql:
                        u["self_password_reset_count"] += 1
                    if "self_password_reset_count=0" in ql:
                        u["self_password_reset_count"] = 0
            return _Cur([{"id": p[1]}])
        if "update users set self_password_reset_count=0" in ql:
            for u in _Fake.users.values():
                if u["id"] == p[0]:
                    u["self_password_reset_count"] = 0
            return _Cur([])
        if "from users" in ql:
            u = self._user_by_param(ql, p)
            return _Cur([u] if u else [])
        if "from account_registrations" in ql:
            return _Cur([])
        return _Cur([])

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


@pytest.fixture()
def client():
    _Fake.reset()
    real = ips.database
    ips.database = lambda: _Fake()
    c = ips.app.test_client()
    with c.session_transaction() as s:
        s["_csrf_token"] = "tok"
    yield c
    ips.database = real


def _session(c, username, role, auth="password"):
    u = _Fake.users[username.casefold()]
    with c.session_transaction() as s:
        s.clear()
        s["_csrf_token"] = "tok"
        s["user"] = u["username"]
        s["role"] = role
        s["_login_at"] = 9999999999 - 3600
        import time
        s["_login_at"] = int(time.time())
        s["_pw_fp"] = ips._password_fingerprint(u["password"])
        s["_remember"] = False
        s["_auth_method"] = auth


def test_forgot_page_renders_professional(client):
    r = client.get("/forgot_password")
    assert r.status_code == 200
    for text in (b"Vehicle Tracking System", "🟢 ONLINE".encode(),
                 b"Admin: Use a Recovery Code", b"Back to Login",
                 b"Staff can reset their own password 2 times"):
        assert text in r.data


def test_admin_generates_codes_and_resets_once(client):
    _session(client, "Admin", "admin")
    r = client.post("/account/recovery-codes",
                    data={"_csrf_token": "tok",
                          "admin_password": "admin-pass-123"})
    assert r.status_code == 200
    codes = re.findall(rb"IPS-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}", r.data)
    assert len(codes) == 8
    assert all(c["code_hash"] != codes[0].decode() for c in _Fake.codes)
    # logout-ish: clear session, keep csrf
    with client.session_transaction() as s:
        s.clear()
        s["_csrf_token"] = "tok"
    code = codes[0].decode()
    r = client.post("/forgot_password", data={
        "_csrf_token": "tok", "action": "recovery", "username": "admin",
        "recovery_code": code.lower(),
        "new_password": "recovered-123", "confirm_password": "recovered-123"})
    assert r.status_code == 302
    assert check_password_hash(_Fake.users["admin"]["password"], "recovered-123")
    # same code cannot be reused
    with client.session_transaction() as s:
        s["_csrf_token"] = "tok"
    r = client.post("/forgot_password", data={
        "_csrf_token": "tok", "action": "recovery", "username": "Admin",
        "recovery_code": code,
        "new_password": "again-12345", "confirm_password": "again-12345"})
    assert r.status_code == 400
    assert b"Recovery failed" in r.data
    assert check_password_hash(_Fake.users["admin"]["password"], "recovered-123")


def test_staff_two_self_resets_then_admin_approval_resets_counter(client):
    for i in range(2):
        _session(client, "Amir", "Valet Staff", auth="passkey")
        r = client.post("/account/change-password", data={
            "_csrf_token": "tok",
            "new_password": "staff-new-%d" % i,
            "confirm_password": "staff-new-%d" % i})
        assert r.status_code == 302, r.data
    assert _Fake.users["amir"]["self_password_reset_count"] == 2
    # third self reset blocked, request created
    _session(client, "Amir", "Valet Staff", auth="passkey")
    r = client.post("/account/change-password", data={
        "_csrf_token": "tok", "new_password": "staff-third-1",
        "confirm_password": "staff-third-1"})
    assert r.status_code == 403
    assert b"Admin approval is now required" in r.data
    assert b"Remaining self resets: 0" in r.data
    assert len(_Fake.requests) == 1
    assert not check_password_hash(_Fake.users["amir"]["password"],
                                   "staff-third-1")
    # admin approves -> password set, counter reset
    _session(client, "Admin", "admin")
    r = client.post("/account_approvals/password-reset/1", data={
        "_csrf_token": "tok", "action": "approve",
        "new_password": "approved-123",
        "admin_password": "admin-pass-123"})
    assert r.status_code == 302
    assert check_password_hash(_Fake.users["amir"]["password"], "approved-123")
    assert _Fake.users["amir"]["self_password_reset_count"] == 0
    assert _Fake.requests[0]["status"] == "approved"


def test_staff_request_generic_and_admin_unlimited(client):
    r = client.post("/forgot_password", data={
        "_csrf_token": "tok", "action": "request", "username": "Amir"})
    assert r.status_code == 200
    assert b"sent to the Admin for approval" in r.data
    assert len(_Fake.requests) == 1
    # unknown user: same generic message, no request
    with client.session_transaction() as s:
        s["_csrf_token"] = "tok"
    r = client.post("/forgot_password", data={
        "_csrf_token": "tok", "action": "request", "username": "Nobody"})
    assert b"sent to the Admin for approval" in r.data
    assert len(_Fake.requests) == 1
    # admin self change unlimited even with high counter
    _Fake.users["admin"]["self_password_reset_count"] = 99
    _session(client, "Admin", "admin", auth="passkey")
    r = client.post("/account/change-password", data={
        "_csrf_token": "tok", "new_password": "admin-new-123",
        "confirm_password": "admin-new-123"})
    assert r.status_code == 302
    assert check_password_hash(_Fake.users["admin"]["password"],
                               "admin-new-123")
