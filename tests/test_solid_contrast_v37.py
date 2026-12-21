from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
APP=(ROOT/"app_postgres.py").read_text(encoding="utf-8")
HTML=(ROOT/"static/offline-work-v2.html").read_text(encoding="utf-8")
SW=(ROOT/"static/service-worker.js").read_text(encoding="utf-8")

def test_version_v37():
    assert "20261221-v42" in HTML and "20261221-v42" in SW

def test_online_solid_buttons_badge_menu_quick():
    layer=APP[APP.index("V37 solid contrast"):]
    for needle in [
        "button,.btn", ".ips-dashboard-shortcut", ".ips-corner-menu>summary",
        "background-color:#173e5c!important",
        'form[action="/receive"] button[type="submit"]',
        "background-color:#246b37!important",
        "background-color:#b32626!important",
        "#ipsConnectionBadge{background-color:#246b37",
        ".ips-corner-menu-panel>a",
        "color:#173e5c!important",
    ]:
        assert needle in layer, needle
    # badge JS solid, no gradient-only background
    assert 'el.style.background = online ? "#246b37" : "#b32626"' in APP
    assert "🟢 ONLINE" in APP and "🔴 OFFLINE" in APP

def test_offline_solid_buttons_badge_menu_lock():
    layer=HTML[HTML.index("V37 solid contrast offline"):]
    for needle in [
        "#lockSection button", ".ips-corner-menu>summary",
        "#offlineQuickActions button",
        "background-color:#173e5c!important",
        "#ipsConnectionBadge.is-online{background-color:#246b37!important}",
        "#ipsConnectionBadge.is-offline{background-color:#b32626!important}",
        "#workspace button.danger",
        "#workspace #startOfflineBarcodeButton",
        ".ips-attendance-card",
        "background-color:#4b1d7a!important",
    ]:
        assert needle in layer, needle

def test_no_white_on_white_gradient_removal():
    # The V34 rule that caused the bug must be overridden by V37 solid
    # backgrounds appearing after it in both files.
    assert APP.index("V34 ghost-free") < APP.index("V37 solid contrast")
    assert HTML.index("V34 ghost-free") < HTML.index("V37 solid contrast offline")
    for text in (APP, HTML):
        assert "animation:none!important" in text

def test_splash_max_one_second_and_navy_first_paint():
    assert "setTimeout(function(){hide(false);},900)" in APP  # v40 + hard 2000
    assert "setTimeout(h,900)" in HTML
    assert "setTimeout(hide,4000)" not in APP
    assert 'html,body{background:#102b46!important}' in APP
    assert 'html,body{background:#102b46!important}' in HTML

def test_inputs_solid_white_dark_text():
    for text in (APP, HTML):
        assert "input,select,textarea{background-color:#fff!important" in text
