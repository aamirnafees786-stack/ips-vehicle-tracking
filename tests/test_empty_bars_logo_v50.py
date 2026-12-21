"""V50: empty navy bars + tiny logo on Vehicle Observation.

Aamir screenshot 2026-12-21 22:58: two navy bars below the ONLINE
badge with no text at all. Root cause: the V49 rule
p:has(>a[href="/parking_monitoring"]){font-size:0} hid the separator
dot but font-size inherits, so both back links (Dashboard + Parking
Monitoring) rendered at 0px inside their navy bars. The logo file
/static/ips_logo.png is wide (3393x1280) with the IPS puzzle on the
left third, so object-fit:contain made it tiny/broken-looking.
Passkey/register previous dark look stays exempt.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_version_v50_emoji():
    assert "20261221-v53" in HTML and "20261221-v53" in SW
    assert "🟢 ONLINE" in APP and "🔴 OFFLINE" in APP


def test_back_link_text_never_zero_size():
    # the only font-size:0 rules hide separator dots, and every one
    # is paired with an explicit 16px white size on the links inside
    assert APP.count("font-size:0") == APP.count(
        'p:has(>a[href="/parking_monitoring"]){font-size:0}') + APP.count(
        'p:has(>a[href^="/vehicle_search"]){font-size:0}')
    assert 'p:has(>a[href="/parking_monitoring"])>a{font-size:16px!important' in APP
    assert 'p:has(>a[href^="/vehicle_search"])>a{' in APP
    assert 'a[href="/"],body.ips-v45-subpage a[href="/parking_monitoring"]{' in APP


def test_vehicle_observation_bars_have_text():
    # both bars on the page Aamir screenshotted carry real link text
    assert "<p><a href='/'>← Dashboard</a> · <a href='/parking_monitoring'>Parking Monitoring</a></p>" in APP
    assert 'id="ips-v50-bars-logo"' in APP


def test_vehicle_search_back_links_are_visible_bars():
    assert 'p>a[href^="/vehicle_search"]{display:block' in APP
    assert "Back to Vehicle Search" in APP


def test_logo_crops_white_space_not_tiny():
    css = APP.split('id="ips-v50-bars-logo">', 1)[1].split("</style>", 1)[0]
    assert "object-fit:cover!important" in css
    assert "object-position:left center!important" in css
    assert "width:56px!important;height:46px!important" in css
    # correct path, and a failed load never shows a broken icon
    assert '<img src="/static/ips_logo.png" alt="Integrated Parking Services IPS Logo" onerror=' in APP
    assert (ROOT / "static/ips_logo.png").exists()


def test_passkey_previous_look_exempt_v50():
    layer = APP.split("ips-v50-bars-logo")[0].rsplit("if (", 1)[-1]
    assert '"/security/passkeys"' in layer
    assert '"/register"' in layer
    css = APP.split('id="ips-v50-bars-logo">', 1)[1].split("</style>", 1)[0]
    assert "linear-gradient" not in css
    assert "animation" not in css
