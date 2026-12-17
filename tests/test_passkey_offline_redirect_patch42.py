from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text()


def test_successful_passkey_login_redirects_to_offline_v2():
    start = APP.index('@app.route("/webauthn/auth/verify"')
    end = APP.index('@app.route("/webauthn/register/options"', start)
    block = APP[start:end]
    assert 'session["user"] = username' in block
    assert 'session["role"] = row["role"]' in block
    assert '"redirect": "/offline-work-v2?ips_sound=login"' in block


def test_passkey_login_frontend_uses_server_redirect():
    assert 'window.location.href = verified.redirect || "/"' in APP


def test_offline_v2_route_requires_authenticated_session():
    start = APP.index('@app.route("/offline-work-v2"')
    block = APP[start:start + 1800]
    assert 'session.get("user")' in block
