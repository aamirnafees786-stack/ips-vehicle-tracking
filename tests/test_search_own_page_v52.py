"""V52: Search Vehicle opens its own page, online + offline.

Aamir 2026-12-21 23:46: menu se search vehicle select kro to next
page sirf search vehicle aaye, neeche scroll na jaye phir uper
aana pade, usi page se wapis dashboard. Border dekho.
Root cause offline: vehicleSearchBlock sits on the dashboard for
Area/Security/Supervisor (online parity) but was not in the V51
dashboard focus list, so the menu tap scrolled down the dashboard.
Online /vehicle_search is its own route but Back to Dashboard was
only a plain link at the very bottom.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SHELL = (ROOT / "static/offline-work-v2-shell.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_version_v52_emoji():
    assert "20261221-v53" in HTML and "20261221-v53" in SW
    assert "🟢 ONLINE" in APP and "🔴 OFFLINE" in APP


def test_offline_search_own_page():
    assert ('dashboardPageIds=["offlineStaffReport","offlineVehicleRecords",'
            '"vehicleSearchBlock"]') in SHELL
    # focus resolves the child block (target is the h3 inside it)
    assert "dashboardPageIds.includes(child.id)" in SHELL
    assert 'jump("VEHICLE SEARCH", "searchSection"' in JS
    # Back to Dashboard bar inside the search block itself
    assert '["offlineStaffReport","vehicleSearchBlock"]' in SHELL
    assert "#vehicleSearchBlock{background:#fff" in HTML
    assert "border-left:6px solid #328342" in HTML


def test_offline_focused_page_starts_at_top():
    # no scroll-down-then-up after a menu tap
    assert "target.scrollIntoView" not in SHELL
    assert 'target.scrollIntoView({ block: "start" })' not in JS
    assert "window.scrollTo(0,0)" in SHELL


def test_online_search_own_page_back_bar_top():
    # dashboard roles: page-mode section; other roles: own route
    assert "ipsOpenDashboardSection('ips-dashboard-search')" in APP
    assert '<a href="/vehicle_search">VEHICLE SEARCH</a>' in APP
    assert 'class="back ips-search-back-top" href="/"' in APP
    assert "← Back to Dashboard" in APP
    css = APP.split('id="ips-v52-search-page">', 1)[1].split("</style>", 1)[0]
    assert "body.ips-v45-subpage a.back" in css
    assert "background:#173e5c" in css and "color:#fff!important" in css
    # professional header border
    assert "border-bottom:4px solid #328342!important" in css
    assert "linear-gradient" not in css and "animation" not in css


def test_all_menu_destinations_own_page():
    # online dashboard sections are page-mode, routes are own pages
    for section in ("ips-ticket-settings", "ips-staff-report",
                    "ips-vehicle-records", "ips-admin-account",
                    "ips-staff-management", "ips-manager-management",
                    "ips-quick-links", "ips-dashboard-search"):
        assert "ipsOpenDashboardSection('%s')" % section in APP
    for route in ("/account_approvals", "/security/passkeys",
                  "/short_time_waiting", "/vehicle_observation",
                  "/scan", "/plate_scanner", "/reports",
                  "/attendance_sheet", "/vehicle_search"):
        assert 'href="%s"' % route in APP
    # offline every menu jump target exists in the shell html/js
    for target in ("phase5ApprovalsSection", "offlineQuickLinksSection",
                   "shortWaitingOfflineSection",
                   "vehicleObservationOfflineSection",
                   "phase6ScannerSection", "phase6PlateSection",
                   "offlineTicketSettingsSection",
                   "phase5StaffManagementSection",
                   "phase5ManagerManagementSection", "offlineStaffReport",
                   "phase6ReportsSection", "searchSection",
                   "offlineVehicleRecords", "offlineSummary",
                   "receiveSection", "deliverySection",
                   "paymentUpdateSection", "guestCheckoutSection",
                   "parkingManualOfflineSection",
                   "phase5NotificationsSection",
                   "onlineOnlyBoundariesSection", "queueSection"):
        assert ('id="%s"' % target) in HTML or target in SHELL


def test_passkey_previous_look_exempt_v52():
    layer = APP.split("ips-v52-search-page")[0].rsplit("if (", 1)[-1]
    assert '"/security/passkeys"' in layer
    assert '"/register"' in layer
