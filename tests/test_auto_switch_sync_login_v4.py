from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text()
JS = (ROOT / "static" / "offline-work-v2.js").read_text()
SW = (ROOT / "static" / "service-worker.js").read_text()
HTML = (ROOT / "static" / "offline-work-v2.html").read_text()


def test_online_pages_switch_offline_automatically_fast():
    assert "setInterval(checkConnection, 2000)" in APP
    assert 'window.addEventListener("offline"' in APP
    assert 'window.location.replace("/offline-work-v2")' in APP
    assert 'window.addEventListener("focus", checkConnection)' in APP
    assert 'window.addEventListener("pageshow", checkConnection)' in APP
    assert '"visibilitychange"' in APP
    assert "failures >= 2" in APP  # flap-safe ping-failure redirect
    assert "🟢 ONLINE" in APP and "🔴 OFFLINE" in APP


def test_offline_shell_auto_returns_online_after_ping_and_sync():
    assert "let ipsWasOffline = !navigator.onLine || ipsHadOfflinePeriod();" in JS
    assert "function scheduleAutoReturnOnline(message)" in JS
    assert "}, 150);" in JS  # V25 badge/message briefly, faster return
    assert "window.setInterval(recoverWhenOnline, 1000);" in JS
    block = JS[JS.index("async function recoverWhenOnline()"):JS.index("\nfunction start()")]
    assert 'fetch("/api/offline-ping"' in block  # ping-confirmed, not just navigator.onLine
    assert "syncQueue()" in block  # auto-sync before return (skips permanent conflicts)
    assert 'scheduleAutoReturnOnline("Back online — synced. Opening online IPS…")' in block
    assert "pending work could not sync: " in block  # stay + retry, queue kept


def test_locked_auto_return_and_no_bounce_when_opened_online():
    block = JS[JS.index("async function recoverWhenOnline()"):JS.index("\nfunction start()")]
    assert 'scheduleAutoReturnOnline("Back online. Opening online IPS…")' in block
    assert 'scheduleAutoReturnOnline("Back online. Opening online IPS login…")' in block  # 401
    assert "stay on the PIN page" in JS  # opened online: unlock/reset/download
    # Flap guard: offline event cancels a pending auto-return.
    assert "clearTimeout(ipsAutoReturnTimer)" in JS
    assert "ipsAutoReturning" in JS  # single-flight


def test_auto_sync_on_online_focus_and_visibility():
    assert 'window.addEventListener("online",()=>{' in JS
    assert "recoverWhenOnline();" in JS
    assert 'document.addEventListener("visibilitychange"' in JS
    assert 'window.addEventListener("focus",()=>{' in JS
    assert "Pending sync: " in JS  # badge pending count updates


def test_lock_page_same_look_as_online_login():
    assert 'id="ipsOfflineBrand"' in HTML
    assert "Vehicle Tracking System" in HTML
    assert "INTEGRATED PARKING SERVICES · UAE" in HTML
    assert "max-width: 460px" in HTML  # same as online #loginForm
    assert "max-width: 1280px" in HTML  # same as online .box
    assert 'placeholder="Username"' in HTML
    assert '>Offline PIN</label>' in HTML  # V25 single clean PIN label
    assert "Unlock Offline Workspace" in HTML
    assert "IPS Secure Offline Workspace" not in HTML
    assert 'id="resetOfflineStorageButton"' in HTML  # Forgot PIN reset visible
    assert "Forgot PIN? Reset offline storage" in HTML
    assert "not your IPS password" in HTML


def test_amir_fake_account_does_not_interfere_and_v5():
    # Username comes from the signed-in account (Admin), readonly; the old
    # fake 'Amir' vault is a separate record and is never auto-used.
    assert "prefillLockUsername" in JS
    assert "ips-username-readonly" in JS or "ips-username-readonly" in HTML
    assert "20261221-v41" in HTML
    assert "20261221-v41" in SW
    assert "same-look-v6" not in HTML and "same-look-v6" not in SW
    assert "ips-offline-v2-request-lock" in JS  # patch41 preserved
