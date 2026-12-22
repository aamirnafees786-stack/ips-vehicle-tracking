"""V30 auth urgent (Aamir): passkey login -> online dashboard,
reopen -> login unless Remember me, password change invalidates
other sessions, username case must not lock anyone out.
Behavioural tests use a fake DB; no real database."""
import os
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_version_v30_supersedes_v29():
    assert "20261222-v57" in HTML and "20261222-v57" in SW
    assert "20261221-v29" not in HTML and "20261221-v29" not in SW


def test_passkey_login_goes_to_online_dashboard_not_offline():
    assert '{"ok": True, "redirect": "/?ips_sound=login"}' in APP
    assert "/offline-work-v2?ips_sound=login" not in APP
    # offline fingerprint unlock untouched
    assert "enableFingerprintUnlock" in (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")


def test_login_page_old_look_small_remember_only():
    # v31: old login look restored (Aamir) - placeholders only, no
    # labels above boxes, no long warning, small Remember me only.
    assert '<label for="loginUsername">' not in APP
    assert '<label for="loginPassword">' not in APP
    assert 'placeholder="Username"' in APP
    assert 'placeholder="Password"' in APP
    assert 'id="loginRemember"' in APP and "Remember me on this device</label>" in APP
    assert "OLD saved password" not in APP
    assert 'autocapitalize="none"' in APP
    assert "Create Account" in APP and "Forgot Password?" in APP


def test_reopen_guard_and_no_store_html():
    assert 'sessionStorage.getItem("ips_tab_session")' in APP
    assert 'sessionStorage.setItem("ips_tab_session","1")' in APP
    assert 'sessionStorage.removeItem("ips_tab_session")' in APP
    assert 'response.headers["Cache-Control"] = "no-store, private"' in APP
    # dashboard HTML is never in the SW cache inventory
    assets = SW.split("OFFLINE_ASSETS = [")[1].split("]")[0]
    assert '"/"' not in assets and "offline-work-v2.html" not in assets


def test_reset_forms_autocomplete_and_username_shown():
    assert "Reset Password for {{s['username'] or s['name']}}" in APP
    assert "Reset Password for {{m['username']}}" in APP
    assert APP.count('autocomplete="new-password"') >= 3
    assert APP.count('autocomplete="current-password"') >= 5
    assert "Password changed successfully. Login with the NEW" in APP


def test_logout_clears_cookie_and_caches_keeps_offline_shell():
    assert "response.delete_cookie" in APP
    assert 'redirect("/?logged_out=1")' in APP
    assert 'k.indexOf("ips-offline-v2-shell-") !== 0' in APP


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
from werkzeug.security import generate_password_hash  # noqa: E402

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
    user = None

    def execute(self, q, p=None):
        ql = q.lower()
        if "to_regclass" in ql:
            return _Cur([{"reg": None, "shifts_reg": None}])
        if "from users" in ql:
            return _Cur([_Fake.user] if _Fake.user else [])
        if "count(*) as total" in ql:
            return _Cur([{"total": 0, "parked": 0, "delivered": 0}])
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
    _Fake.user = {"id": 7, "username": "Amir", "role": "Valet Staff",
                  "active": 1, "permissions": "{}",
                  "password": generate_password_hash("new-pass-123")}
    c = ips.app.test_client()
    with c.session_transaction() as s:
        s["_csrf_token"] = "tok"
    yield c
    ips.database = real


def _login(c, username, password, remember=False):
    data = {"username": username, "password": password, "_csrf_token": "tok"}
    if remember:
        data["remember"] = "1"
    return c.post("/", data=data)


def test_login_username_case_insensitive_new_password_works(client):
    r = _login(client, "amir", "new-pass-123")
    assert r.status_code == 302 and "ips_sound=login" in r.headers["Location"]
    with client.session_transaction() as s:
        assert s["user"] == "Amir"  # canonical DB username
        assert s["_pw_fp"] == ips._password_fingerprint(_Fake.user["password"])
        assert s["_remember"] is False


def test_old_password_fails_after_change(client):
    r = _login(client, "Amir", "old-pass-123")
    assert r.status_code == 200
    assert b"Incorrect username or password" in r.data


def test_remember_me_makes_permanent_cookie(client):
    r = _login(client, "AMIR", "new-pass-123", remember=True)
    assert r.status_code == 302
    cookie = "; ".join(r.headers.getlist("Set-Cookie"))
    assert "Expires=" in cookie or "Max-Age=" in cookie
    with client.session_transaction() as s:
        assert s["_remember"] is True


def test_no_remember_cookie_is_session_only(client):
    r = _login(client, "Amir", "new-pass-123")
    cookie = "; ".join(r.headers.getlist("Set-Cookie"))
    assert "Expires=" not in cookie and "Max-Age=" not in cookie


def test_password_change_invalidates_existing_session(client):
    assert _login(client, "Amir", "new-pass-123").status_code == 302
    # password reset elsewhere: hash changes
    _Fake.user = dict(_Fake.user,
                      password=generate_password_hash("changed-456"))
    r = client.get("/attendance_sheet")
    assert r.status_code == 302
    assert "session=changed" in r.headers["Location"]
    with client.session_transaction() as s:
        assert "user" not in s


def test_logout_clears_session_and_cookie(client):
    assert _login(client, "Amir", "new-pass-123").status_code == 302
    with client.session_transaction() as s:
        s["_csrf_token"] = "tok"
    r = client.post("/logout", data={"_csrf_token": "tok"})
    assert r.status_code == 302 and "logged_out=1" in r.headers["Location"]
    assert "session=;" in "; ".join(r.headers.getlist("Set-Cookie")) or \
        "Expires=Thu, 01 Jan 1970" in "; ".join(r.headers.getlist("Set-Cookie"))
    with client.session_transaction() as s:
        assert "user" not in s
