"""V51: menu destinations open their own page + header contrast.

Aamir 2026-12-21 23:39, three points with screenshots:
1. Ticket Setting menu select -> next page open, not dashboard
   below + scroll up; Back to Dashboard on that page, professional.
2. Staff-wise report / Vehicle Details menu -> own page, not
   dashboard; Back to Dashboard on that page, professional.
3. Daily & Monthly Reports navy header text invisible; Attendance
   Sheet no header/border, title cut by bell/badge; Search Vehicle
   navy header "IPS VEHICLE TRACKING" dark invisible.
Root cause of 3: V47 forced every h1/h2/h3 dark !important, even
headings on navy bars (reports h2 is the navy bar; search uses
div.header). Attendance/reports had no brand header at all.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SHELL = (ROOT / "static/offline-work-v2-shell.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_version_v51_emoji():
    assert "20261222-v58" in HTML and "20261222-v58" in SW
    assert "🟢 ONLINE" in APP and "🔴 OFFLINE" in APP


def test_online_menu_items_open_own_page():
    for section in ("ips-ticket-settings", "ips-staff-report",
                    "ips-vehicle-records"):
        assert ("onclick=\"return ipsOpenDashboardSection('%s')\""
                % section) in APP
    # page mode hides the rest of the dashboard, keeps header/badge/menu
    assert 'id="ips-v51-dashboard-pages"' in APP
    assert ".box.ips-page-mode>*:not(.brand-header)" in APP
    assert ":not(#ipsConnectionBadgeWrap)" in APP
    assert 'badge.id = "ipsConnectionBadgeWrap"' in APP
    assert "ipsPageBackBar" in APP
    assert "Back to Dashboard" in APP
    # section node is moved and restored, forms keep working
    assert "ips-page-placeholder" in APP
    assert "ipsRestoreDashboardPage" in APP
    assert "window.scrollTo(0, 0)" in APP


def test_online_secondary_sections_wrapped_as_pages():
    for wrapper in ("ips-ticket-settings-page", "ips-staff-management-page",
                    "ips-admin-account-page", "ips-manager-management-page"):
        assert 'class="ips-dashboard-page-section" id="%s"' % wrapper in APP
    # ticket form still posts to the same endpoint
    assert '<form method="POST" action="/ticket_setting">' in APP
    assert '<h3 id="ips-ticket-settings">Ticket Number Settings</h3>' in APP
    assert '<h3 id="ips-staff-report">Staff-wise Vehicle Report</h3>' in APP
    assert '<h3 id="ips-vehicle-records">Vehicle Records</h3>' in APP


def test_offline_menu_items_open_own_page():
    # ticket settings is a real offline page now, not a disabled item
    assert 'jump("TICKET NUMBER SETTINGS", "offlineTicketSettingsSection"' in JS
    assert 'id="offlineTicketSettingsSection"' in HTML
    assert 'id="offlineNextTicket"' in HTML
    # staff report / vehicle records focus as their own page
    assert 'dashboardPageIds=["offlineStaffReport","offlineVehicleRecords","vehicleSearchBlock"]' in SHELL
    assert "#ipsV2Page-dashboard[data-focus] .ips-focus-target>.ips-back-bar" in HTML
    assert "Back to Dashboard" in SHELL


def test_navy_header_text_white():
    css = APP.split('id="ips-v51-headers">', 1)[1].split("</style>", 1)[0]
    assert "body.ips-v45-subpage>h2" in css
    assert "body.ips-v45-subpage .header" in css
    assert "color:#fff!important" in css
    assert "background-color:#173e5c!important" in css
    assert "border-bottom:4px solid #328342" in css
    assert "linear-gradient" not in css
    assert "animation" not in css


def test_attendance_reports_brand_header():
    plain = APP.split("_v45_plain = (", 1)[1].split('"/reports")', 1)[0]
    assert '"/attendance_sheet"' in plain
    assert '"/attendance_sheet", "/reports")' in APP
    css = APP.split('id="ips-v51-headers">', 1)[1].split("</style>", 1)[0]
    # attendance title in a white professional card, table bordered
    assert "body.ips-v45-subpage>h1" in css
    assert "body.ips-v45-subpage .att-wrap" in css
    # bell clear of the header/title
    assert "#ips-notification-root{top:20px!important;left:18px!important" in css


def test_passkey_previous_look_exempt_v51():
    layer = APP.split("ips-v51-headers")[0].rsplit("if (", 1)[-1]
    assert '"/security/passkeys"' in layer
    assert '"/register"' in layer
