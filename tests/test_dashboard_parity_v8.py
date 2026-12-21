"""V8 dashboard parity from Aamir's very-careful valet video comparison.

Online valet dashboard order: header, ONLINE badge, Welcome/ROLE pill,
Dubai clock, four big quick buttons, stat cards incl. Recently Parked
Cars card + section, Vehicle Receiving form, Staff-wise report,
Vehicle Records. No Vehicle Search section (valet/admin).
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SHELL = (ROOT / "static/offline-work-v2-shell.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")


def test_valet_quick_buttons_same_as_online():
    assert 'id="offlineQuickActions"' in HTML
    # Under the clock in workspace-top, before the dashboard page.
    assert HTML.index('id="ipsDubaiClockTime"') < HTML.index('id="offlineQuickActions"')
    assert HTML.index('id="offlineQuickActions"') < HTML.index('id="offlineSummary"')
    block = JS[JS.index("function renderOfflineQuickActions()"):
               JS.index("function renderOfflineRecentlyParked()")]
    for label in ["CENTRAL BARCODE SCANNER", "SMART NUMBER PLATE SCANNER",
                  "PAYMENT STATUS", "VEHICLE CONDITIONS"]:
        assert label in block
    order = [block.index(label) for label in
             ["CENTRAL BARCODE SCANNER", "SMART NUMBER PLATE SCANNER",
              "PAYMENT STATUS", "VEHICLE CONDITIONS"]]
    assert order == sorted(order)
    # Same role/permission gates as online; scanner button green.
    assert 'role === "Valet Staff" && permission("use_barcode_scanner")' in block
    assert 'permission("use_photo_plate_scanner")' in block
    assert 'permission("edit_payments")' in block
    assert 'permission("view_condition_reports")' in block
    assert "ips-quick-scanner" in block and "#offlineQuickActions button.ips-quick-scanner{background:#328342}" in HTML
    # Link to existing offline pages.
    for target in ["phase6ScannerSection", "phase6PlateSection",
                   "paymentUpdateSection", "offlineVehicleRecords"]:
        assert target in block


def test_recently_parked_card_and_section_valet_only():
    assert 'id="offlineRecentlyParked"' in HTML
    assert 'id="offlineRecentlyParkedCount"' in HTML
    assert "<h3>Recently Parked Cars</h3>" in HTML
    # Inside summary after the stat cards, before staff report markup.
    assert HTML.index('id="offlineDelivered"') < HTML.index('id="offlineRecentlyParked"')
    assert HTML.index('id="offlineRecentlyParked"') < HTML.index('id="offlineStaffReport"')
    block = JS[JS.index("function renderOfflineRecentlyParked()"):
               JS.index("function updateOfflineBell()")]
    assert 'config().role || "") === "Valet Staff"' in block
    assert ".slice(0, 5)" in block  # online LIMIT 5
    assert "!v.delivery_time || v.offline_delivery_pending" in block
    for header in ['"Ticket"', '"Vehicle"', '"Emirate"', '"Received"']:  # v29: Vehicle = plate number
        assert header in block
    assert "No recently parked vehicles." in block


def test_dashboard_order_and_search_off_dashboard():
    # Shell: summary -> receiving (valet) -> staff report -> records last.
    assert SHELL.index('move($("offlineSummary"),"dashboard")') < \
        SHELL.index('move(receiveSectionEl, role==="Valet Staff" ? "dashboard" : "operations")')
    assert SHELL.index("move(receiveSectionEl") < \
        SHELL.index('move($("offlineStaffReport"),"dashboard")')
    assert SHELL.index('move($("offlineStaffReport"),"dashboard")') < \
        SHELL.index('move($("offlineVehicleRecords"),"dashboard")')
    # Search section on dashboard only for the roles that have it online;
    # valet/admin get it as its own page via the menu.
    assert 'dashboardSearchRoles=["IPS Area Manager","Security Staff","Supervisor / Team Leader"]' in SHELL
    assert "pages.vehicles.append(searchBlock)" in SHELL
    # Receiving heading matches online; menu jump still targets it.
    assert '<span id="receiveSection">Vehicle Receiving</span>' in HTML
    assert 'jump("RECEIVE VEHICLE", "receiveSection", can("operate"))' in JS
    # Search-result actions: online wording, blue not grey.
    assert 'printButton.textContent="Print Ticket";' in JS
    assert 'toggle.textContent="View Condition & Valuables";' in JS
    assert 'historyButton.textContent="View Vehicle History";' in JS
    assert "Print Cached Ticket" not in JS
    assert "#searchResults .vehicle button{background:linear-gradient(120deg,#173e5c,#28669b)}" in HTML


def test_success_message_truly_hides():
    # Root cause: .status{display:block} overrode the hidden attribute.
    assert "[hidden]{display:none!important}" in HTML
    # Success/info cannot be re-timed by later refresh/sync chatter.
    assert 'if ((type === "success" || type === "info") && !target.hidden &&' in JS
    # Unlock banner once per unlock only.
    assert "let ipsUnlockMessageShown = false;" in JS
    assert "if (!ipsUnlockMessageShown) {" in JS
    assert "ipsUnlockMessageShown = false;" in JS.split("function clearUnlockedWorkspace")[1][:400]
    # Hidden when badge flips online / auto-return starts.
    assert "function hideWorkspaceMessage()" in JS
    auto = JS[JS.index("function scheduleAutoReturnOnline"):]
    assert "hideWorkspaceMessage();" in auto[:300]
    online = JS[JS.index('window.addEventListener("online",()=>{'):]
    assert "hideWorkspaceMessage();" in online[:200]
    assert "}, 4000)" in JS  # still auto-hides after 4s


def test_role_pill_menu_box_bell_subtitle():
    # ROLE light-green pill exactly like online .role-green.
    assert ".user-welcome .role-green{display:inline-block;color:#328342" in HTML
    assert "background:#e4f1e7;border:1px solid #c7e2ce;border-radius:20px" in HTML
    # Menu button white rounded square, navy hamburger.
    assert ".ips-corner-menu>summary{background:#fff;color:#173e5c" in HTML
    # Header subtitle one line.
    assert "#ipsOfflineBrand .brand-subtitle{white-space:nowrap}" in HTML
    assert "INTEGRATED PARKING SERVICES · UAE" in HTML
    # Bell with red unread count from cached notifications.
    assert 'id="ipsOfflineBell"' in HTML and 'id="ipsOfflineBellCount"' in HTML
    assert "background:#d62828" in HTML
    block = JS[JS.index("function updateOfflineBell()"):
               JS.index("function renderOfflineDashboard()")]
    assert "feature_snapshot" in block and "notifications" in block
    assert "filter(row => !row.is_read).length" in block
    assert "count.hidden = unread <= 0" in block
    # Bell tap opens notifications page; count refreshes on snapshot render.
    assert '$("ipsOfflineBell")?.addEventListener("click"' in JS
    assert "updateOfflineBell();" in JS.split("function renderPhase5Snapshot()")[1][:200]


def test_subtle_online_only_tag():
    assert '<span class="ips-menu-online-only">online</span>' in JS
    assert "Online only</span>" not in JS
    assert "#workspace .ips-corner-menu-panel .ips-menu-online-only{float:right" in HTML
    assert "color:#8aa0b4" in HTML
    # Still honest: disabled + aria-disabled.
    assert "disabled aria-disabled" in JS


def test_faster_switch_ping_2s_both_ways():
    assert "setInterval(checkConnection, 2000)" in APP
    assert "failures >= 2" in APP  # flap guard kept
    assert "!navigator.onLine && failures >= 1" in APP  # V44
    assert "window.setInterval(recoverWhenOnline, 1000);" in JS
    assert "ipsAutoReturning" in JS  # single-flight guard kept


def test_v8_version_and_safeguards_preserved():
    assert "20261221-v47" in HTML and "20261221-v47" in SW
    assert "same-look-v7" not in HTML and "same-look-v7" not in SW
    assert "ips-offline-v2-request-lock" in JS  # patch41
    # patch42 superseded in v30: passkey LOGIN must land on the online
    # dashboard, not the offline page (Aamir). Offline fingerprint
    # unlock is separate and unchanged.
    assert '{"ok": True, "redirect": "/?ips_sound=login"}' in APP
    assert "/offline-work-v2?ips_sound=login" not in APP
    assert "resetOfflineStorage" in JS  # PIN reset
    assert "enableFingerprintUnlock" in JS  # fingerprint
    assert "offlineAccountSelect" in HTML  # multi-account
    assert "🟢 ONLINE" in JS and "🔴 OFFLINE" in JS
    assert "\\uD83D" not in APP  # no surrogate escapes
