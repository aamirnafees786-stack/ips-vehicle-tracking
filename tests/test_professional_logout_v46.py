"""V46: professional logout (Aamir: online application mein logout
bhi old version wala hai, latest professional hona chahiye)."""
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
APP=(ROOT/"app_postgres.py").read_text(encoding="utf-8")
HTML=(ROOT/"static/offline-work-v2.html").read_text(encoding="utf-8")
SW=(ROOT/"static/service-worker.js").read_text(encoding="utf-8")

def test_version_v46_emoji():
    assert "20261221-v53" in HTML and "20261221-v53" in SW
    assert "20261221-v45" not in HTML and "20261221-v45" not in SW
    assert "🟢" in APP and "🔴" in APP

def test_logout_confirmation_card_professional():
    assert 'id="ipsLogoutOverlay"' in APP
    assert 'class="ips-logout-card"' in APP
    assert 'class="ips-logout-brand"' in APP
    assert '/static/ips_logo.png' in APP
    assert "INTEGRATED PARKING SERVICES · UAE" in APP
    assert 'class="ips-logout-badge">🟢 ONLINE' in APP
    assert "Logout from IPS?" in APP
    assert 'id="ipsLogoutConfirm"' in APP and "⏻ LOGOUT" in APP
    assert 'id="ipsLogoutCancel"' in APP and "Stay Logged In" in APP
    assert "background:#173e5c" in APP
    assert "border-bottom:4px solid #328342" in APP

def test_logout_buttons_red_navy():
    assert "#ipsLogoutConfirm{background-color:#b32626!important" in APP
    assert "#ipsLogoutCancel{background-color:#173e5c!important" in APP
    assert ".ips-corner-menu-panel>a.ips-menu-logout{" in APP
    assert "background-color:#b32626!important" in APP

def test_logout_flow_security_unchanged():
    # confirmation first, cancel untouched, confirm = exact secure logout
    assert "window.ipsLogout = function(event){" in APP
    assert "window.ipsDoLogout = function(){" in APP
    assert "ipsCloseLogoutConfirm" in APP
    block=APP[APP.index("window.ipsDoLogout"):APP.index("IPS form selection")]
    assert 'document.documentElement.classList.add("ips-auth-blocked")' in block
    assert 'localStorage.setItem("ips_logged_out_v1", "1")' in block
    assert 'form.action = "/logout"' in block
    assert "caches.delete(k)" in block
    assert "Logging out securely" in block
    # server logout unchanged
    srv=APP[APP.index("def logout():"):APP.index("def offline_sync_api")]
    assert "session.clear()" in srv and "delete_cookie" in srv
    assert 'redirect("/?logged_out=1")' in srv

def test_logged_out_message_professional_card():
    assert "You have been logged out securely. Please login again." in APP
    assert 'id="loginMessage" class="ips-auth-message"' in APP
    assert '<p style="color:green">{{message}}</p>' not in APP
    assert '<p id="loginError" style="color:red">' not in APP
    assert ".ips-auth-message{" in APP and ".ips-auth-error{" in APP

def test_offline_lock_button_parity():
    assert "V46 professional logout/lock parity" in HTML
    assert "button.ips-menu-logout" in HTML
