"""V35 (Aamir): first open = login page; after logout the dashboard
must never appear, not even a flash before the login page."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_head_guard_runs_before_body_paint():
    page = APP.index('PAGE = """')
    guard = APP.index('id="ips-auth-head-guard"')
    assert page < guard < APP.index("</head>", guard)
    assert guard < APP.index('<div id="ipsSplash"')
    assert guard < APP.index('<div class="box">')
    # Blocked state hides everything except the navy splash.
    assert "html.ips-auth-blocked body>*:not(#ipsSplash)" in APP
    assert "window.__ipsAuthBlocked = true" in APP
    # Splash hide script must not reveal a blocked dashboard.
    assert "if(window.__ipsAuthBlocked && !force)return;" in APP  # v40 hard hide 2s


def test_head_guard_decision_rules():
    start = APP.index('id="ips-auth-head-guard"')
    head = APP[start:APP.index("</head>", start)]
    assert 'localStorage.getItem("ips_logged_out_v1") === "1"' in head
    assert "if (remember) return;" in head
    assert 'navType === "reload"' in head          # refresh stays
    assert "if (wasClosed && !tabSession) { goLogin(); return; }" in head
    assert "internalNav" in head  # V44 Back-to-Dashboard stays
    assert "if (!tabSession) { goLogin(); return; }" in head  # first open
    assert 'fetch("/logout"' in head
    assert 'window.location.replace("/?logged_out=1")' in head
    # Login page records logged-out state for BFCache restores.
    assert 'localStorage.setItem("ips_logged_out_v1", "1")' in head


def test_bfcache_restore_after_logout_blocked():
    assert "event.persisted" in APP
    assert 'window.addEventListener("pageshow"' in APP


def test_logout_tap_hides_dashboard_and_awaits_cache_clear():
    block = APP[APP.index("window.ipsLogout"):APP.index("IPS form selection")]
    assert 'document.documentElement.classList.add("ips-auth-blocked")' in block
    assert 'localStorage.setItem("ips_logged_out_v1", "1")' in block
    assert 'sessionStorage.removeItem("ips_tab_session")' in block
    assert 'localStorage.removeItem("ips_last_seen_v1")' in block
    assert 'localStorage.removeItem("ips_closed_v1")' in block
    # Sanitized offline shell kept, everything else deleted, awaited.
    assert 'k.indexOf("ips-offline-v2-shell-") !== 0' in block
    assert "Promise.all" in block and "caches.delete(k)" in block
    assert "Promise.race" in block


def test_login_success_clears_logged_out_flag():
    # password + passkey handlers
    assert APP.count('localStorage.removeItem("ips_logged_out_v1")') >= 2


def test_server_logout_destroys_session_and_cookie():
    block = APP[APP.index('def logout():'):APP.index('def offline_sync_api')]
    assert "session.clear()" in block
    assert "response.delete_cookie(" in block
    assert "samesite=" in block and "httponly=True" in block
    assert 'response.headers["Cache-Control"] = "no-store, private"' in block
    assert 'response.headers["Expires"] = "0"' in block


def test_sw_navigations_never_cached_except_offline_shell():
    # V43: one direct network fetch for all navigations.
    assert SW.count('fetch(req, { cache: "no-store"') == 1
    assets = SW.split("OFFLINE_ASSETS = [")[1].split("]")[0]
    assert '"/"' not in assets
    assert "ips-offline-v2-shell-20261222-v57" in SW


def test_version_v35_and_emoji_intact():
    assert "20261222-v57" in HTML and "20261222-v57" in SW
    assert "20261221-v34" not in HTML and "20261221-v34" not in SW
    assert "🟢" in APP and "🔴" in APP
