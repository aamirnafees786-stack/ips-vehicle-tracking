"""V40: splash stuck 30s+ after Back-online return, white blank,
ghost on scroll/clock, PIN keyboard password suggestion.

Video: Pending Sync cleared, fingerprint unlock and login-first OK,
but the Loading splash stuck 30s+ on return, a white/light blank
showed ~2s before the splash, ghost double text on scroll/clock,
and Chrome offered a saved-password suggestion on the PIN field.
Root causes: the ips_online navigation fetch in the service worker
had no timeout (slow server = hung navigation), the auth-blocked
splash never hid, the clock repainted every second mid-scroll, and
the PIN input was type=password autocomplete=new-password.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")
MANIFEST = (ROOT / "static/manifest.webmanifest").read_text(encoding="utf-8")


def test_version_v40_and_real_emoji():
    assert "20261221-v43" in HTML and "20261221-v43" in SW
    assert "20261221-v40" not in HTML and "20261221-v40" not in SW
    assert "🟢" in APP + HTML + JS and "🔴" in APP + HTML + JS


def test_online_splash_hard_hides_within_2s():
    assert "setTimeout(function(){hide(true);},2000)" in APP
    assert "if(window.__ipsAuthBlocked && !force)return;" in APP
    # Auth-blocked CSS still hides the dashboard, so force-hiding the
    # splash shows navy only, never a dashboard flash.
    assert "html.ips-auth-blocked body>*:not(#ipsSplash){display:none!important}" in APP
    # Login redirect also bounded inside the splash window.
    assert "setTimeout(finish, 1800);" in APP
    # Processing overlay can no longer sit for 15s.
    assert "},15000);}" not in APP and APP.count("},8000);}") == 2


def test_offline_splash_hard_hides_and_is_removed():
    assert "setTimeout(h,900);setTimeout(h,2000);" in HTML
    assert "s.remove()" in HTML
    assert 'if(splash){splash.hidden=true;splash.remove();}' in JS


def test_return_navigation_has_timeouts_no_30s_hang():
    # V43 supersedes V41/V42: startup splash interception removed
    # completely; navigations go straight to the network, no race,
    # no polling, no redirect loop.
    assert "ctl.abort(), 15000" not in SW
    assert 'return await fetch(req, { cache: "no-store" });' in SW
    assert "timedOut: true" not in SW
    assert "IPS_STARTUP" not in SW and "ipsStartup" not in SW
    # Offline shell return splash recovers in 8s if navigation hangs.
    assert 'id="ipsReturnSplash"' in JS or 'sp.id="ipsReturnSplash"' in JS
    assert "Server is slow. Still opening online IPS" in JS
    assert "ipsAutoReturning=false; ipsWasOffline=true;" in JS


def test_no_white_blank_navy_first_paint():
    assert '<html style="background:#102b46">' in APP
    assert "html,body{background:#102b46!important}" in APP
    assert '"background_color": "#102b46"' in MANIFEST
    assert '"theme_color": "#102b46"' in MANIFEST


def test_clock_static_no_ghost_mid_scroll():
    for src in (APP, HTML):
        assert ".ips-dubai-clock{background-color:#173e5c!important" in src
        assert "contain:layout paint" in src
        assert "text-shadow:none!important" in src
    # Ticking pauses while scrolling / hidden, both sides.
    assert "Date.now()-ipsLastScroll<350" in APP
    assert "Date.now() - ipsLastScrollAt < 350" in JS
    assert "if(document.hidden)return;" in APP
    assert "if (document.hidden) return;" in JS


def test_pin_no_password_suggestion():
    pin = HTML.split('id="offlinePin"')[1].split(">")[0]
    confirm = HTML.split('id="offlinePinConfirm"')[1].split(">")[0]
    for field in (pin, confirm):
        assert 'type="text"' in field
        assert 'autocomplete="off"' in field
        assert "new-password" not in field
        assert "readonly" in field
        assert 'data-form-type="other"' in field
    # Masked visually without type=password.
    assert ".ips-pin-mask{-webkit-text-security:disc" in HTML
    # Readonly removed on first tap/focus so typing still works.
    assert 'el.removeAttribute("readonly")' in JS
    assert '"offlinePin","offlinePinConfirm"' in JS
