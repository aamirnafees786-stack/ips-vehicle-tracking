"""V55: Admin Clear Data + Audit History in menu above LOGOUT.

Aamir 2026-12-22 00:21 (Ticket Number Settings screenshot, pink
ADMIN: CLEAR OLD VEHICLE DATA box + ADMIN: VIEW AUDIT HISTORY link
below the form): admin vehicle clear data menu mein logout se
upar aaye, select karne par next page aur back to dashboard
professional look mein; admin audit view history bhi menu mein
ho, select par next page, phir back to dashboard, sab professional.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SHELL = (ROOT / "static/offline-work-v2-shell.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def _online_menu():
    return APP.split('<div class="ips-corner-menu-panel">', 1)[1].split(
        "</details>", 1)[0]


def test_version_v55_emoji():
    assert "20261222-v55" in HTML and "20261222-v55" in SW
    assert "🟢 ONLINE" in APP and "🔴 OFFLINE" in APP
    assert "\\ud83d" not in APP and "\\ud83d" not in HTML


def test_online_menu_clear_and_audit_above_logout():
    menu = _online_menu()
    clear = menu.index('href="/clear_vehicle_data">ADMIN: CLEAR OLD VEHICLE DATA')
    audit = menu.index('href="/audit_logs">ADMIN: VIEW AUDIT HISTORY')
    logout = menu.index('class="ips-menu-logout"')
    # both directly above LOGOUT, clear first then audit
    assert clear < audit < logout
    assert menu[audit:logout].count("<a ") == 1  # only audit before logout
    # existing permission gates kept (never widened)
    assert "{% if has_permission('clear_old_data') %}<a href=\"/clear_vehicle_data\"" in menu
    assert ("{% if is_gm() or session.get('role') == 'IPS Area Manager' %}"
            "<a href=\"/audit_logs\"") in menu


def test_online_ticket_page_no_longer_carries_admin_links():
    ticket = APP.split('id="ips-ticket-settings-page"', 1)[1].split(
        'id="ips-staff-management-page"', 1)[0]
    assert "CLEAR OLD VEHICLE DATA" not in ticket
    assert "VIEW AUDIT HISTORY" not in ticket
    # exactly one menu entry each in the whole dashboard template
    assert APP.count('>ADMIN: CLEAR OLD VEHICLE DATA</a>') == 1
    assert APP.count('>ADMIN: VIEW AUDIT HISTORY</a>') == 1


def test_online_clear_page_own_professional_back_dashboard():
    page = APP.split('def clear_vehicle_data():', 1)[1].split(
        "\ndef refresh_staff_document_alerts", 1)[0]
    assert 'has_permission("clear_old_data")' in page  # server gate kept
    assert "<h2>ADMIN: CLEAR OLD VEHICLE DATA</h2>" in page
    # Back to Dashboard bar top and bottom, professional card + red confirm
    assert page.count('<a href="/">← Back to Dashboard</a>') >= 3
    assert 'class="card"' in page and 'class="btn-red"' in page
    assert "This action cannot be undone" in page
    # success is a full page (brand-header layer applies), not a fragment
    assert "Vehicle records cleared successfully." in page
    assert page.count("<!DOCTYPE html>") >= 2
    # route is in the professional subpage header list
    assert '"/audit_logs", "/clear_vehicle_data",' in APP


def test_online_audit_page_own_professional_back_dashboard():
    page = APP.split('def audit_logs():', 1)[1].split(
        '@app.route("/clear_vehicle_data"', 1)[0]
    assert 'is_gm() or session.get("role") == "IPS Area Manager"' in page
    assert "<h2>ADMIN: VIEW AUDIT HISTORY</h2>" in page
    # Back bar above the title and below the table
    assert page.index('<a href="/">← Back to Dashboard</a>') < page.index(
        "<h2>ADMIN: VIEW AUDIT HISTORY</h2>")
    assert page.count('<a href="/">← Back to Dashboard</a>') == 2
    # compact side-scroll table, headings never squeezed letter by letter
    assert "min-width:820px" in page and "white-space:nowrap" in page
    assert ".table-wrap{overflow-x:auto}" in page


def test_offline_menu_clear_and_audit_above_lock():
    menu = JS.split("function buildOfflineCornerMenu", 1)[1].split(
        "panel.innerHTML", 1)[0]
    clear = menu.index('jump("ADMIN: CLEAR OLD VEHICLE DATA"')
    audit = menu.index('jump("ADMIN: VIEW AUDIT HISTORY"')
    lock = menu.index('id="menuLockBtn">⏻ LOCK')
    assert clear < audit < lock
    assert ('jump("ADMIN: CLEAR OLD VEHICLE DATA", '
            '"offlineClearVehicleDataSection", can("clear_old_data"))') in menu
    assert ('jump("ADMIN: VIEW AUDIT HISTORY", "phase11AuditHistorySection",'
            in menu)
    assert 'isGm || role === "IPS Area Manager"' in menu


def test_offline_own_pages_back_bar_online_only_clear():
    # clear-data own page: online-only explanation, never deletes offline
    assert 'id="offlineClearVehicleDataSection"' in HTML
    section = HTML.split('id="offlineClearVehicleDataSection"', 1)[1].split(
        "</section>", 1)[0]
    assert "ADMIN: CLEAR OLD VEHICLE DATA" in section
    assert "Available when online" in section
    assert "Nothing is deleted from this offline workspace" in section
    assert 'data-online-only href="/clear_vehicle_data"' in section
    # audit cached page kept, both mapped to a shell page + gated
    assert 'id="phase11AuditHistorySection"' in HTML
    assert 'offlineClearVehicleDataSection:"management"' in SHELL
    assert 'setHidden("offlineClearVehicleDataSection",has("clear_old_data"))' in SHELL
    # every focused section gets the navy Back to Dashboard bar
    assert 'back.className="ips-back-bar"' in SHELL
    assert 'back.textContent="\\u2190 Back to Dashboard"' in SHELL


def test_passkey_previous_look_untouched_v55():
    assert '"/security/passkeys"' in APP and '"/register"' in APP
    assert "ips-v55" not in APP  # no new subpage layer over passkey page
