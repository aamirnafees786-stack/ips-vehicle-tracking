from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text()
HTML = (ROOT / "static/offline-work-v2.html").read_text()
JS = (ROOT / "static/offline-work-v2.js").read_text()
SW = (ROOT / "static/service-worker.js").read_text()


def test_offline_period_flag_survives_pull_refresh():
    # sessionStorage alone was lost on pull-refresh / PWA tab restore;
    # a timestamped localStorage copy (30-minute window, refreshed by
    # the 2-second ping while open offline) survives the reload.
    assert 'IPS_OFFLINE_PERIOD_KEY = "ips_offline_period_v1"' in JS
    assert "IPS_OFFLINE_PERIOD_MAX_AGE_MS = 30 * 60 * 1000" in JS
    assert "localStorage.setItem(IPS_OFFLINE_PERIOD_KEY, String(Date.now()))" in JS
    assert "localStorage.getItem(IPS_OFFLINE_PERIOD_KEY)" in JS
    assert "localStorage.removeItem(IPS_OFFLINE_PERIOD_KEY)" in JS
    # Flag cleared only on redirect / manual return / manual open.
    assert "ipsForgetOfflinePeriod();" in JS
    assert 'event.target.closest("#menuOnlineBtn")' in JS
    # Manual online open (menu IPS WORKSPACE) clears the stale flag.
    assert "a[href^=\"/offline-work-v2\"]" in APP  # V56 manual link
    assert 'localStorage.removeItem("ips_offline_period_v1")' in APP
    # Passkey-login handoff is a manual open: stay in the workspace.
    assert "ips_sound=login" in JS


def test_reload_locked_auto_returns_without_pin():
    # Immediate recovery check on load, not only the 2-second interval.
    assert "window.setInterval(recoverWhenOnline, 1000);" in JS
    start = JS[JS.index("function start()"):]
    assert "recoverWhenOnline();" in start
    # Locked after offline + ping-confirmed online -> '/', no PIN.
    block = JS[JS.index("async function recoverWhenOnline()"):JS.index("\nfunction start()")]
    assert 'scheduleAutoReturnOnline("Back online. Opening online IPS…")' in block
    assert 'window.location.replace("/?ips_online=1")' in JS
    # Opened online with no offline period: still no bounce.
    assert "stay on the PIN page" in JS


def test_auto_return_timer_trusts_ping_not_navigator_online():
    # Root cause: navigator.onLine flapped false 800ms after a good
    # ping, cancelling the redirect and stranding the user on the PIN
    # page while ONLINE. The timer now re-pings instead.
    block = JS[JS.index("function scheduleAutoReturnOnline"):JS.index("async function recoverWhenOnline()")]
    assert "if(!navigator.onLine)" not in block
    assert 'fetch("/api/offline-ping"' in block
    assert "}, 150);" in block  # V25 faster return
    # A real offline event still cancels a pending return.
    assert "clearTimeout(ipsAutoReturnTimer)" in JS


def test_badge_flap_guard_two_ping_failures():
    assert "let ipsPingFailures = 0;" in JS
    assert "function ipsNotePingFailure()" in JS
    assert "if (ipsPingFailures >= 2)" in JS
    assert "ipsNotePingFailure();" in JS
    # Recent successful ping outranks a flapping navigator.onLine.
    assert "Date.now() - ipsLastPingOkAt < 10000" in JS
    # Online pages: same guard before flipping the badge OFFLINE.
    assert "if (failures >= 2 || !navigator.onLine) setBadge(false);" in APP


def test_net_drop_while_unlocked_does_not_lock():
    block = JS[JS.index('window.addEventListener("offline",()=>{'):]
    block = block[:block.index("});")]
    assert "clearUnlockedWorkspace" not in block
    assert "updateConnection(false)" in block  # badge flips only
    assert "must NOT lock" in JS


def test_no_pull_to_refresh_in_workspace():
    assert "html,body{overscroll-behavior-y:none}" in HTML


def test_success_message_still_auto_hides():
    assert "target._ipsAutoHide = setTimeout" in JS and "}, 4000)" in JS
    assert "[hidden]{display:none!important}" in HTML


def test_v9_version_and_safeguards_preserved():
    assert "20261222-v58" in HTML and "20261222-v58" in SW
    assert "same-look-v8" not in HTML and "same-look-v8" not in SW
    assert "ips-offline-v2-request-lock" in JS  # patch41
    assert "resetOfflineStorage" in JS  # PIN reset
    assert "enableFingerprintUnlock" in JS  # fingerprint
    assert "🟢 ONLINE" in JS and "🔴 OFFLINE" in JS
    assert "🟢 ONLINE" in APP and "🔴 OFFLINE" in APP
