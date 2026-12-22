import pathlib, re, collections
ROOT = pathlib.Path(__file__).resolve().parents[1]
HTML = (ROOT/"static/offline-work-v2.html").read_text()
JS = (ROOT/"static/offline-work-v2.js").read_text()
SHELL = (ROOT/"static/offline-work-v2-shell.js").read_text()
SW = (ROOT/"static/service-worker.js").read_text()
APP = (ROOT/"app_postgres.py").read_text()

def test_version_v25():
    assert "20261222-v58" in HTML and "20261222-v58" in SW
    assert "20261221-final-v24" not in HTML and "20261221-final-v24" not in SW

def test_no_duplicate_ids_or_pin_confirm():
    ids = re.findall(r'\bid="([^"]+)"', HTML)
    dup = [k for k, v in collections.Counter(ids).items() if v > 1]
    assert dup == [], dup
    assert HTML.count('id="offlinePinConfirmWrap"') == 1
    assert HTML.count(".ips-back-bar{position:sticky") == 1

def test_single_bell_offline_and_online():
    # Offline shell has exactly one bell; server must not inject the
    # online bell into it (duplicate bells in the final video).
    assert HTML.count('id="ipsOfflineBell"') == 1
    assert 'id="ips-notification-root"' not in HTML
    assert '"/offline-work-v2"' in APP and 'id="ipsOfflineBrand"' in APP
    assert "#ips-notification-root{display:none!important}" in HTML
    # Online bell sits in header flow, never fixed over content.
    assert "#ips-notification-root{position:absolute" in APP
    assert "#ips-notification-root{position:fixed" not in APP
    # Cached older shells are cleaned at runtime too.
    assert 'querySelectorAll("#ips-notification-root")' in JS
    assert 'querySelectorAll("#ips-notification-root")' in SHELL

def test_role_pill_full_and_clear_of_menu():
    assert ".user-welcome .role-green{flex:0 0 auto;white-space:nowrap" in HTML
    assert "#ipsOfflineBrand{padding-right:76px}" in HTML
    assert ".role-green{flex:0 0 auto;white-space:nowrap" in APP
    assert ".brand-header{padding-left:76px;padding-right:66px}" in APP

def test_back_to_scanner_not_on_dashboard():
    assert 'id="backToScannerButton" class="secondary" hidden' in HTML
    assert 'if(backScanner && id==="dashboard") backScanner.hidden=true' in SHELL
    assert 'backScanner.hidden=false' in JS  # only scanner-started search

def test_menu_solid_still_dashboard_locked():
    for src in (HTML, APP):
        assert "body:has(.ips-corner-menu[open]){overflow:hidden!important" in src
        assert ".ips-corner-menu-panel{position:fixed" in src or \
               ".ips-corner-menu-panel{contain:layout paint" in src
        assert "transition:none!important;animation:none!important" in src
    assert ".ips-corner-menu-panel::after{content:none!important" in HTML
    assert "contain:layout paint" in HTML and "contain:layout paint" in APP
    assert "lockMenuScroll" in SHELL and "position:fixed" in HTML

def test_fast_online_return_no_heavy_refresh():
    assert "V25: ping confirmed online and queue is empty" in JS
    assert "await refreshOfflineData(true); } catch (_) {}" not in JS
    assert "setTimeout(()=>controller.abort(), 1500)" in JS
    assert 'window.location.replace("/?ips_online=1");\n  }, 150);' in JS

def test_records_staff_compact_proper_widths():
    # Online records wrapper now carries the table class (it was a
    # plain .tablewrap, so columns squeezed to generic widths).
    assert '<div class="tablewrap ips-vehicle-records-table">' in APP
    for src in (HTML, APP):
        assert "table-layout:fixed" in src
        assert "width:1120px;min-width:1120px" in src
        assert "width:230px" in src  # vehicle column
        assert "overscroll-behavior-x:contain" in src
    assert "ips-records-scroll-hint" in APP and "ips-records-scroll-hint" in HTML

def test_attendance_tap_opens_attendance_card():
    assert 'jump("ATTENDANCE SHEET", "offlineAttendanceCard", staffReport)' in JS
    assert 'id="offlineAttendanceCard"' in HTML
    assert 'href="/attendance_sheet"' in HTML

def test_pin_page_single_labels():
    assert ">Account</label>" in HTML
    assert ">Offline PIN</label>" in HTML
    assert "Account on this phone" not in HTML
    assert '"Enter your PIN for " + selected' not in JS
    assert HTML.count(">Unlock Offline Workspace</button>") == 1

def test_section_isolation_unlock_dashboard():
    assert ".ips-v2-page:not(.active){display:none!important}" in HTML
    assert 'activate(wantPending ? "sync" : "dashboard"' in SHELL
    assert "ips_offline_v2_page" not in SHELL.split("wantPending")[0].split("updateOnlineOnly();")[-1]
    assert "document.body.dataset.ipsPage=id" in SHELL
    # Quick actions only on dashboard; scanner opens alone.
    # V51: quick actions hidden also on focused dashboard pages
    assert 'quick.style.display = (id==="dashboard" && !pages.dashboard.hasAttribute("data-focus")) ? "" : "none"' in SHELL

def test_no_smooth_scroll_overlap_frames():
    assert 'behavior:"smooth"' not in JS
    assert "behavior: 'smooth'" not in APP.split("ipsOpenDashboardSection")[1].split("</script>")[0]
