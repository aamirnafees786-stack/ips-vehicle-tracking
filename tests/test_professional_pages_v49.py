"""V49: sab professional hon aur page bhi.

Long Parking & Vehicle Observation pages had no navy IPS brand
header (plain title + back link). V49 gives them (and short-time
waiting / staff monitoring) the dashboard-matching navy IPS logo
header with ONLINE badge, professional title card, green-accent
panels and solid navy/green/red buttons. V48 compact tables kept.
Passkey/register previous dark look exempt, untouched.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_version_v49_emoji():
    assert "20261221-v50" in HTML and "20261221-v50" in SW
    assert "🟢 ONLINE" in APP and "🔴 OFFLINE" in APP


def test_parking_observation_pages_get_brand_header():
    plain = APP.split("_v45_plain = (", 1)[1].split("# V47", 1)[0]
    for path in ('"/parking_monitoring"', '"/vehicle_observation"',
                 '"/short_time_waiting"', '"/staff_monitoring"'):
        assert path in plain
    # header is the navy IPS logo brand header, injected once only
    assert 'class="ips-v45-brand brand-header"' in APP
    assert '"brand-header" not in html' in APP
    assert "/static/ips_logo.png" in APP
    assert "INTEGRATED PARKING SERVICES" in APP


def test_v49_professional_layer():
    assert 'id="ips-v49-professional"' in APP
    # professional title card + green-accent panel headings
    assert "border-left:6px solid #328342" in APP
    assert "border-bottom:3px solid #e3f4e5" in APP
    # solid green submit, red/navy buttons never repainted green
    assert ':not(.btn-red):not(.btn-navy)' in APP
    assert "background:#246b37!important" in APP
    assert "background:#b32626!important" in APP  # reject stays red
    # police link + parking-monitoring back link are navy/green buttons
    assert ".police-link" in APP and "#0b6b4b" in APP
    assert 'a[href="/parking_monitoring"]' in APP
    # alert/tag pills readable
    assert ".tag.danger" in APP and ".alert15" in APP


def test_passkey_previous_look_exempt():
    layer = APP.split("ips-v49-professional")[0].rsplit("if (", 1)[-1]
    assert '"/security/passkeys"' in layer
    assert '"/register"' in layer


def test_v48_compact_tables_kept():
    assert 'id="ips-v48-compact"' in APP
    assert APP.count("ips-compact-table") >= 6
    assert "white-space:nowrap!important" in APP
    assert "Resolve — Vehicle Removed" in APP


def test_no_gradient_ghost_in_v49_layer():
    css = APP.split('id="ips-v49-professional">', 1)[1].split("</style>", 1)[0].split("*/", 1)[-1]
    assert "linear-gradient" not in css
    assert "animation" not in css
    assert "shimmer" not in css
