"""V47: passkey page restored to previous dark look.

Aamir: passkey wala pehle theek tha, ab bura ho gaya. The V45 light
professional layer turned the dark glass passkey card white while its
light text stayed, making header/body/labels unreadable, with a
duplicate ONLINE badge and bell overlap. V47 exempts
/security/passkeys from that layer, keeps a single badge, and adds a
readable-contrast layer for the remaining subpages.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_version_v47_emoji():
    assert "20261221-v47" in HTML and "20261221-v47" in SW
    assert "🟢 ONLINE" in APP and "🔴 OFFLINE" in APP


def test_passkey_exempt_from_v45_light_layer():
    assert 'request.path not in ("/", "/security/passkeys", "/register")' in APP
    assert "passkey wala pehle theek tha" in APP


def test_passkey_previous_dark_look_kept():
    # original dark glass design untouched
    assert "linear-gradient(135deg,#061326,#0a2342 55%,#071b35)" in APP
    assert "color:#f4f8ff" in APP
    assert ".logo-wrap{display:inline-flex" in APP
    assert "Passkeys / Device Security" in APP


def test_passkey_bell_clear_and_ghost_contain():
    assert "body{padding-top:72px}" in APP
    assert "#ips-notification-bell{background:#fff!important" in APP
    assert ".card,.logo-wrap{contain:layout paint}" in APP
    assert "backdrop-filter:none!important" in APP


def test_single_badge_guard_removes_all():
    assert "window.__ipsConnectionInstalled" in APP
    assert 'querySelectorAll("#ipsConnectionBadge")' in APP


def test_v47_contrast_layer_subpages():
    assert 'id="ips-v47-contrast"' in APP
    assert "body.ips-v45-subpage .subtitle" in APP
    assert "color:#24384c!important" in APP
    assert "padding-left:76px!important" in APP  # bell inside header
    assert "input::placeholder" in APP
    # passkey page excluded from the light contrast layer too
    layer = APP.split("ips-v47-contrast")[0].rsplit("if (", 1)[-1]
    assert "/security/passkeys" in layer
