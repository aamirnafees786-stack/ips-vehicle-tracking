"""V56: offline workspace open nahi hota (Aamir 2026-12-22 06:18).

Root causes reproduced in a headless-Chrome harness:
1. A stale offline-period flag (30-min localStorage) or slow/cold
   server ping failures armed ipsWasOffline; the next successful
   ping auto-returned from the LOCKED PIN page straight to the
   dashboard, so tapping IPS WORKSPACE never stayed open to unlock.
2. A new service-worker cache version deleted the previous v2
   cache on activate even when the new shell failed to cache
   (slow server at install), leaving no offline shell at all.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_version_v56_emoji():
    assert "20261222-v58" in HTML and "20261222-v58" in SW
    assert "20261222-v55" not in HTML and "20261222-v55" not in SW
    assert "🟢 ONLINE" in APP and "🔴 OFFLINE" in APP
    assert "\\ud83d" not in APP and "\\ud83d" not in JS


def test_menu_workspace_link_is_manual_open():
    menu = APP.split('<div class="ips-corner-menu-panel">', 1)[1].split(
        "</details>", 1)[0]
    assert '<a href="/offline-work-v2?ips_manual=1">IPS WORKSPACE</a>' in menu
    # dashboard click handler still clears the stale offline flag
    assert "a[href^=\"/offline-work-v2\"]" in APP
    assert 'sessionStorage.removeItem("ips_offline_period_v1")' in APP


def test_manual_open_never_bounces_from_locked_pin_page():
    assert "ips_manual=1" in JS
    assert "ips_manual_workspace_v1" in JS
    assert "function ipsLockedManualStay()" in JS
    # locked-vault auto-return and expired-session bounce both guarded
    assert "if (ipsWasOffline && !ipsLockedManualStay())" in JS
    assert JS.count("ipsLockedManualStay()") >= 3
    # manual stay clears the stale flag instead of re-bouncing
    stay = JS.split("} else if (ipsLockedManualStay()) {", 1)[1][:300]
    assert "ipsWasOffline = false" in stay
    assert "ipsForgetOfflinePeriod()" in stay


def test_slow_server_ping_failures_do_not_arm_offline_flag():
    failure = JS.split("function ipsNotePingFailure()", 1)[1].split(
        "\n}\n", 1)[0]
    # flag only armed when the device itself is offline
    assert "if (!navigator.onLine)" in failure
    assert failure.index("if (!navigator.onLine)") < failure.index(
        "ipsWasOffline = true")
    # badge flip path also cannot arm it while online
    assert "if(!online && !navigator.onLine)" in JS


def test_pin_interaction_blocks_auto_return():
    assert "let ipsPinInteracted = false" in JS
    assert "ipsPinInteracted=true" in JS
    stay = JS.split("function ipsLockedManualStay()", 1)[1].split(
        "\n}\n", 1)[0]
    assert "ipsPinInteracted" in stay
    assert "offlinePin" in stay
    # unlocked workspace still auto-returns after a real offline period
    assert "if (currentKey && vaultData) return false" in stay


def test_service_worker_preserves_previous_shell():
    assert "preservePreviousV2Cache" in SW
    # preserved on install and on the cache-refresh message
    assert SW.count("preservePreviousV2Cache(") >= 3
    preserve = SW.split("async function preservePreviousV2Cache", 1)[1]
    assert 'previous.match("/offline-work-v2")' in preserve
    assert 'cache.put("/offline-work-v2", shell.clone())' in preserve
    # cache-first shell + offline fallback unchanged
    assert 'cache.match("/offline-work-v2")' in SW
    assert "not cached on this device yet" in SW


def test_passkey_and_login_untouched():
    # passkey login still lands on the online dashboard (V30)
    assert '/?ips_sound=login' in APP
    # offline fingerprint unlock path still present
    assert "fingerprintUnlockButton" in HTML
    assert "unlockWithFingerprint" in JS
