"""V38: full visual audit fixes (390px render, 78 screenshots).

Defects found by rendering, not guessing:
- Attendance sheet: critical-navy html + transparent body made the
  whole page navy with dark unreadable text.
- Offline menu items navy (online white): #workspace button navy
  out-specified the menu-link white rule.
- Online/offline menu button had a thick white frame box.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_version_v38():
    assert "20261221-v49" in HTML and "20261221-v49" in SW
    assert "20261221-v37" not in HTML and "20261221-v37" not in SW


def test_attendance_light_background_readable():
    assert "background:#f4f6fb" in APP
    assert "td{{background:#fff}}" in APP
    # injected subpage default: light body, page rule can override
    assert "html{background:#102b46}body{background:#eef3f7}" in APP


def test_offline_menu_white_like_online():
    assert "#workspace .ips-corner-menu-panel button.menu-link" in HTML
    layer = HTML[HTML.index("V38 visual audit"):]
    assert "background-color:#fff!important" in layer
    assert "color:#173e5c!important" in layer
    assert "background-color:#fff0f0!important" in layer  # LOCK pink


def test_menu_button_no_white_frame():
    for text in (APP, HTML):
        assert "details.ips-corner-menu{background:transparent!important" in text
        assert ".ips-corner-menu>summary{background-color:#173e5c!important" in text


def test_solid_contrast_still_present():
    assert "V37 solid contrast" in APP and "V37 solid contrast offline" in HTML
    assert "🟢 ONLINE" in APP and "🔴 OFFLINE" in APP
