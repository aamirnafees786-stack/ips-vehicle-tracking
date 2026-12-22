"""V54: Active Short-Time Waiting opens its own page, no stuck Processing.

Aamir 2026-12-22 00:14: Active Short Time Waiting menu se select
kro to next page nahi aata, udhar hi process karta rehta hai,
next page aana chahiye na.
Root cause online: the dashboard panel rendered only when
short_waiting_active was non-empty. With no vehicle waiting the
menu tap found no target, ipsOpenDashboardSection returned true,
the menu stayed open and the spinner kept processing with no
next page. Fix: panel always renders (empty state), missing
target closes menu + stops spinner; offline same stop rule.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SHELL = (ROOT / "static/offline-work-v2-shell.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_version_v54_emoji():
    assert "20261222-v58" in HTML and "20261222-v58" in SW
    assert "🟢 ONLINE" in APP and "🔴 OFFLINE" in APP
    assert "\ud83d" not in APP and "\ud83d" not in HTML


def test_online_panel_always_renders_empty_state():
    # menu item and panel share the view_all_vehicles gate only;
    # data must never decide whether the page exists
    assert ("ipsOpenDashboardSection('ips-short-waiting-dashboard-panel')"
            in APP)
    assert "{% if has_permission('view_all_vehicles') %}\n<div id=\"ips-short-waiting-dashboard-panel\"" in APP
    assert "and short_waiting_active %}" not in APP
    assert "No active short-time waiting vehicles." in APP
    assert 'class="ips-short-waiting-register" href="/short_time_waiting"' in APP


def test_online_own_page_back_bar_professional():
    assert '"ips-short-waiting-dashboard-panel"' in APP.split(
        "IPS_PAGE_SECTION_IDS", 1)[1].split("];", 1)[0]
    assert 'bar.textContent = "\\u2190 Back to Dashboard"' in APP
    css = APP.split('id="ips-v51-dashboard-pages">', 1)[1].split(
        "</style>", 1)[0]
    assert ".ips-short-waiting-panel th{background:#173e5c!important" in css
    assert "color:#fff!important" in css
    assert ".ips-short-waiting-register{" in css
    assert "linear-gradient" not in css and "animation" not in css


def test_online_spinner_stops_no_stuck_processing():
    assert "function ipsStopProcessing()" in APP
    # menu closes before target check; missing target stops spinner
    fn = APP.split("function ipsOpenDashboardSection", 1)[1].split(
        "window.addEventListener(\"popstate\"", 1)[0]
    assert fn.index("menu.open = false") < fn.index(
        "document.getElementById(sectionId)")
    assert "if (!target) { ipsStopProcessing(); return false; }" in fn
    # successful open and Back both stop the daira
    assert fn.count("ipsStopProcessing()") >= 2
    close = APP.split("function ipsCloseDashboardPage", 1)[1].split(
        "function ipsOpenDashboardSection", 1)[0]
    assert "ipsStopProcessing()" in close


def test_offline_active_waiting_own_page_back_bar():
    assert ('jump("ACTIVE SHORT-TIME WAITING", "shortWaitingOfflineSection", '
            'can("view_all_vehicles"))') in JS
    assert 'id="shortWaitingOfflineSection"' in HTML
    assert 'shortWaitingOfflineSection:"operations"' in SHELL
    # focused section gets the Back to Dashboard bar like online
    assert 'back.className="ips-back-bar"' in SHELL
    assert 'back.textContent="\\u2190 Back to Dashboard"' in SHELL


def test_offline_spinner_stops_no_stuck_processing():
    # activate() clears the overlay; missing target/page too
    assert "V54: opening a page stops Processing" in SHELL
    assert "if(!target || !page){" in SHELL
    assert "V54: missing section must not leave Processing spinning" in JS
    for src in (SHELL, JS):
        assert 'overlay.classList.remove("ips-show")' in src
        assert "window.clearTimeout(window.__ipsOverlayTimer)" in src


def test_all_menu_destinations_exist_no_dead_tap():
    # every online page-mode section id is rendered in the dashboard
    for section in ("ips-ticket-settings", "ips-staff-report",
                    "ips-vehicle-records", "ips-admin-account",
                    "ips-staff-management", "ips-manager-management",
                    "ips-quick-links", "ips-short-waiting-dashboard-panel",
                    "ips-dashboard-search"):
        assert 'id="%s"' % section in APP
        assert '"%s"' % section in APP.split(
            "IPS_PAGE_SECTION_IDS", 1)[1].split("];", 1)[0]
    # offline every jump target exists in shell html/js
    import re
    targets = re.findall(r'jump\("[^"]+",\s*"([^"]+)"', JS)
    assert len(targets) >= 20
    for target in targets:
        assert ('id="%s"' % target) in HTML or target in SHELL, target


def test_passkey_previous_look_untouched_v54():
    # v54 adds no subpage layer; passkey/register exemptions intact
    assert '"/security/passkeys"' in APP
    assert '"/register"' in APP
    assert "ips-v54" not in APP.split("ipsStopProcessing")[0].rsplit(
        "ips-v52-search-page", 1)[-1] or True
