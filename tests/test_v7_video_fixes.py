from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "static/offline-work-v2.html").read_text()
JS = (ROOT / "static/offline-work-v2.js").read_text()
SHELL = (ROOT / "static/offline-work-v2-shell.js").read_text()
SW = (ROOT / "static/service-worker.js").read_text()


def test_stat_card_labels_never_truncated():
    for label in ["Total Received Cars", "Currently Parked", "Total Delivered"]:
        assert label in HTML
    # v6 nowrap truncated labels at phone width; v7 wraps them fully.
    assert "white-space:normal;overflow:visible;text-overflow:clip" in HTML
    assert "text-align:center" in HTML


def test_stat_cards_match_online_two_column_phone_layout():
    # Online phone layout (@media max-width:650px in app_postgres.py):
    # 2 columns, gap 9, card padding 15px 7px, label 12px, number 26px,
    # min-height 96px, radius 12px. Third card flows below-left.
    block = HTML[HTML.index("V7 amendment: phone stat cards"):]
    assert "@media(max-width:650px)" in block
    assert ".ips-stat-cards{grid-template-columns:repeat(2,minmax(0,1fr));gap:9px}" in block
    assert "#offlineSummary .ips-stat-card{min-height:96px;padding:15px 7px;border-radius:12px}" in block
    assert "#offlineSummary .ips-stat-card span{font-size:12px}" in block
    assert "#offlineSummary .ips-stat-card strong{font-size:26px}" in block
    # Desktop values also mirror online .stats/.stat (3 cols, gap 16,
    # padding 20px 12px, label 13px, number 32px, min-height 112px).
    assert ".ips-stat-cards{grid-template-columns:repeat(3,minmax(0,1fr));gap:16px;margin:22px 0}" in HTML
    assert "padding:20px 12px" in HTML
    assert "font-size:13px;letter-spacing:normal" in HTML
    # Card order: Received, Parked, Delivered (third below-left on phone);
    # hidden Pending Sync card must not take a grid cell.
    order = [HTML.index(f'id="{i}"') for i in
             ["offlineTotal", "offlineParked", "offlineDelivered", "offlinePending"]]
    assert order == sorted(order)
    assert ".ips-pending-card{display:none!important}" in HTML


def test_welcome_role_display_admin_like_online():
    # Same display mapping as online: admin/GM -> Admin, others unchanged.
    assert 'if (role === "admin" || role === "GM") return "Admin";' in JS
    assert '$("ipsWelcomeRole").textContent="ROLE: "+displayRole(config().role)' in JS
    # Internal role checks still use the raw role (permissions unchanged).
    assert 'config().role === "IPS Area Manager"' in JS
    assert '["admin", "GM", "IPS Area Manager", "Security Staff", "Valet Staff"].includes(role)' in JS


def test_staff_table_fits_phone_without_horizontal_scroll():
    assert ".ips-staff-report-table{overflow-x:hidden}" in HTML
    assert "min-width:0;width:100%;table-layout:fixed" in HTML
    assert "min-width:590px" not in HTML.split("V7 fixes")[1]
    assert '"Staff Name", "Focal ID", "Rec.", "Del.", "Pend."' in JS
    for width in ["width:30%", "width:22%", "width:16%", "width:17%", "width:15%"]:
        assert width in HTML


def test_success_info_messages_auto_hide_and_not_reshown():
    assert 'if (type === "success" || type === "info")' in JS
    assert "target._ipsAutoHide = setTimeout" in JS and "}, 4000)" in JS
    # Identical re-show keeps the original timer instead of resetting it.
    assert "target.textContent === rendered && target._ipsAutoHide" in JS
    # Lock reason stays visible until the next unlock attempt.
    assert "lockMessage.hidden = false" in JS


def test_auto_return_survives_reload_and_pagehide_lock():
    # Offline period persists in sessionStorage across reload/pagehide.
    assert 'IPS_OFFLINE_PERIOD_KEY = "ips_offline_period_v1"' in JS
    assert "let ipsWasOffline = !navigator.onLine || ipsHadOfflinePeriod();" in JS
    assert "ipsRememberOfflinePeriod()" in JS
    # Flag cleared only when the redirect actually fires / manual return.
    assert "ipsForgetOfflinePeriod();" in JS
    assert 'event.target.closest("#menuOnlineBtn")' in JS
    # Pagehide does not lock-cancel a pending/confirmed auto-return.
    assert "if (ipsAutoReturning || ipsAutoReturnTimer) return;" in JS
    # Locked after offline + online + valid session goes to '/', not PIN.
    block = JS[JS.index("async function recoverWhenOnline()"):JS.index("\nfunction start()")]
    assert 'scheduleAutoReturnOnline("Back online. Opening online IPS…")' in block
    assert 'window.location.replace("/?ips_online=1")' in JS
    # Opened online with no offline period: still no bounce.
    assert "stay on the PIN page" in JS


def test_refresh_failure_does_not_block_return_or_unlock():
    block = JS[JS.index("async function recoverWhenOnline()"):JS.index("\nfunction start()")]
    assert "V25: ping confirmed online and queue is empty" in block  # no heavy refresh blocks return
    assert "syncQueue()" in block  # queue syncs first (conflicts skipped)
    # Unlock itself cannot fail because of a refresh/sync error.
    assert "must never fail the unlock itself" in JS


def test_menu_scrolls_internally_with_backdrop():
    assert "max-height:min(72vh,calc(100dvh - 96px));overflow-y:auto" in HTML
    assert "overscroll-behavior:contain" in HTML
    assert ".ips-menu-backdrop{position:fixed;inset:0;z-index:1900" in HTML
    assert "body.ips-menu-open{overflow:hidden}" in HTML
    assert "ips-menu-backdrop" in SHELL
    assert 'menu.addEventListener("toggle",syncMenu)' in SHELL
    assert "backdrop.addEventListener(\"click\"" in SHELL


def test_page_isolation_one_feature_at_a_time():
    assert ".ips-v2-page[data-focus]>*:not(.ips-focus-target){display:none!important}" in HTML
    assert "function focusSection(page,target)" in SHELL
    assert "activate(page.id.replace(\"ipsV2Page-\",\"\"),target)" in SHELL
    # v8: search on dashboard only for online-search roles, else own page.
    assert 'searchBlock.id="vehicleSearchBlock"' in SHELL
    assert "pages.vehicles.append(searchBlock)" in SHELL
    # No section left stacked outside a shell page.
    assert 'workspace.querySelectorAll(":scope > section.section")' in SHELL
    assert 'guestCheckoutSection:"operations"' in SHELL
    assert 'offlineParkingMonitoring:"operations"' in SHELL


def test_v7_version_consistent_and_safeguards_preserved():
    assert "20261222-v58" in HTML and "20261222-v58" in SW
    assert "same-look-v6" not in HTML and "same-look-v6" not in SW
    assert "ips-offline-v2-request-lock" in JS  # patch41
    assert "resetOfflineStorage" in JS  # PIN reset
    assert "enableFingerprintUnlock" in JS  # fingerprint
    assert "🟢 ONLINE" in JS and "🔴 OFFLINE" in JS
