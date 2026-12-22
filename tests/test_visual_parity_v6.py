from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
HTML=(ROOT/"static/offline-work-v2.html").read_text()
JS=(ROOT/"static/offline-work-v2.js").read_text()
SW=(ROOT/"static/service-worker.js").read_text()
APP=(ROOT/"app_postgres.py").read_text()

def test_menu_white_readable_online_names_order():
    assert "#workspace .ips-corner-menu-panel{background:#fff}" in HTML
    assert "color:#173e5c;background:transparent" in HTML
    assert "text-transform:uppercase" in HTML
    names=["ACCOUNT APPROVALS","ADMIN ACCOUNT","PASSKEYS / DEVICE SECURITY",
      "QUICK LINKS","SHORT-TIME WAITING","VEHICLE OBSERVATION",
      "ACTIVE SHORT-TIME WAITING","CENTRAL BARCODE SCANNER",
      "SMART NUMBER PLATE SCANNER","TICKET NUMBER SETTINGS","STAFF MANAGEMENT",
      "MANAGER MANAGEMENT","STAFF-WISE VEHICLE REPORT","DAILY &amp; MONTHLY REPORTS",
      "EXPORT EXCEL","EXPORT PDF","VEHICLE SEARCH","VEHICLE RECORDS","IPS WORKSPACE"]
    menu=JS.split('function buildOfflineCornerMenu')[1]  # V41 helper comment mentions VEHICLE OBSERVATION earlier
    pos=[menu.index(n) for n in names]
    assert pos==sorted(pos)
    for extra in ["DOWNLOAD / REFRESH DATA","SYNC PENDING OPERATIONS",
                  "ENABLE FINGERPRINT UNLOCK","BACK TO ONLINE IPS","⏻ LOCK"]:
        assert extra in JS
    assert "ips-menu-logout" in HTML and "#fff0f0" in HTML
    assert "ips-menu-online-only" in JS and "disabled aria-disabled" in JS

def test_no_role_overlap_menu_in_header():
    assert ".workspace-top{position:static" in HTML
    assert ".ips-corner-menu{top:18px;right:18px}" in HTML
    assert "#ipsOfflineBrand{padding-right:72px}" in HTML
    assert ".user-welcome .role-green{white-space:nowrap" in HTML

def test_stat_cards_online_size_one_line():
    assert "grid-template-columns:repeat(3,minmax(0,1fr))" in HTML
    assert "min-height:112px" in HTML
    # v7: labels wrap fully instead of truncating (Total Receivec bug)
    assert "white-space:normal;overflow:visible;text-overflow:clip" in HTML
    assert "Total Received Cars" in HTML

def test_staff_table_blue_header_all_staff():
    assert "linear-gradient(110deg,#102b46,#28669b)" in HTML
    assert '"Staff Name", "Focal ID", "Rec.", "Del.", "Pend."' in JS
    assert "(config().staff || []).forEach" in JS
    assert "ips-staff-report-table" in HTML

def test_info_boxes_hidden_after_unlock_success_autohide():
    assert "main:has(#lockSection.hidden) #lockMessage" in HTML
    assert "main:has(#lockSection.hidden) > small{display:none!important}" in HTML
    assert "target._ipsAutoHide = setTimeout" in JS and "}, 4000)" in JS

def test_pin_page_no_duplicate_username_short_hint():
    assert 'id="usernameFieldWrap"' in HTML
    assert 'usernameWrap.hidden = options.length > 0' in JS  # V57 signed-in first-time account included
    assert 'id="username"' in HTML  # kept in DOM, synced
    assert "Your PIN is your offline password for this phone only" in HTML
    assert "never stored or checked offline" not in HTML
    assert 'id="resetOfflineStorageButton"' in HTML

def test_faster_auto_switch_and_v7():
    assert "setInterval(checkConnection, 2000)" in APP
    assert "!navigator.onLine && failures >= 1" in APP  # V44
    assert "20261222-v58" in HTML and "20261222-v58" in SW
    assert "same-look-v6" not in HTML and "same-look-v6" not in SW
    assert '"manage_ticket_settings": has_permission("manage_ticket_settings")' in APP
