"""Patch 32 source-level tests for cross-tab encrypted-vault write isolation."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")


def function_source(name, next_marker):
    start = JS.index(f"function {name}(")
    end = JS.index(next_marker, start)
    return JS[start:end]


def start_function_source_for_test():
    start = JS.index("function start() {")
    end = JS.index('\n  if(!("indexedDB" in window)', start)
    return JS[start:end]


def test_successful_unlock_announces_single_writer_ownership():
    helper = function_source("announceVaultOpen", "async function unlockOrCreate()")
    unlock = function_source("unlockOrCreate", "async function recoverWhenOnline()")
    assert 'type:"ips-vault-open"' in helper
    assert 'sessionEventChannel.postMessage(notice)' in helper
    assert 'localStorage.setItem("ips_session_event_v1"' in helper
    assert 'sessionEventChannel = new BroadcastChannel("ips-session-events-v1")' in start_function_source_for_test()
    assert unlock.index("announceVaultOpen();") > unlock.index('showMessage("Secure offline storage unlocked successfully.")')
    assert unlock.index("announceVaultOpen();") < unlock.index("await refreshOfflineData(true)")


def test_other_unlocked_tabs_lock_on_vault_open_notice():
    start = function_source("start", '\n  if(!("indexedDB" in window)')
    assert '["ips-logout", "ips-vault-open"].includes(notice.type)' in start
    assert 'notice.type === "ips-logout"' in start
    assert 'unlocked in another tab' in start
    assert 'clearUnlockedWorkspace(message)' in start
    assert 'window.addEventListener("storage"' in start


def test_single_writer_lock_does_not_delete_vault_or_pending_queue():
    clear = function_source("clearUnlockedWorkspace", "function lockForAccountSwitch()")
    assert 'currentKey=null' in clear and 'vaultData=null' in clear
    assert 'indexedDB.deleteDatabase' not in clear
    assert 'objectStore(STORE).clear' not in clear
    assert 'queue' not in clear.lower() or 'pending queue' in clear.lower()


def test_vault_open_broadcast_contains_no_account_or_secret_material():
    helper = function_source("announceVaultOpen", "async function unlockOrCreate()")
    assert 'username' not in helper.lower()
    assert 'pin' not in helper.lower()
    assert 'password' not in helper.lower()
    assert 'ciphertext' not in helper.lower()


def test_patch32_asset_versions_are_bumped():
    assert 'offline-work-v2.js?v=20261219-same-look-v10' in HTML
    assert 'offline-work-v2-shell.js?v=20261219-same-look-v10' in HTML
