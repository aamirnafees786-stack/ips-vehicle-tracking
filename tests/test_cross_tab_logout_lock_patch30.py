"""Patch 30 source checks for cross-tab logout isolation."""
from pathlib import Path
import ast

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")


def logout_function_source():
    tree = ast.parse(APP)
    # ipsLogout is embedded in the application's shared authenticated-page script.
    start = APP.index("window.ipsDoLogout = function(){")  # V46: ipsLogout opens confirmation, ipsDoLogout is secure logout
    end = APP.index("\n  };", start) + len("\n  };")
    return APP[start:end]


def start_function_source():
    start = JS.index("function start() {")
    end = JS.index("\n  if(!(", start)
    return JS[start:end]


def test_logout_announces_to_other_same_origin_tabs_before_session_post():
    block = logout_function_source()
    assert 'new BroadcastChannel("ips-session-events-v1")' in block
    assert 'localStorage.setItem("ips_session_event_v1"' in block
    assert block.index('channel.postMessage(notice)') < block.index('form.submit()')
    assert 'type:"ips-logout"' in block


def test_offline_workspace_listens_for_broadcast_and_storage_logout_events():
    block = start_function_source()
    assert 'new BroadcastChannel("ips-session-events-v1")' in block
    assert 'sessionEventChannel.addEventListener("message", handleRemoteSessionEvent)' in block
    assert 'window.addEventListener("storage"' in block
    assert 'event.key !== "ips_session_event_v1"' in block


def test_remote_logout_locks_only_decrypted_memory_and_preserves_offline_access():
    block = start_function_source()
    assert '["ips-logout", "ips-vault-open"].includes(notice.type)' in block
    assert 'clearUnlockedWorkspace(' in block
    assert 'The encrypted offline data and pending queue remain saved.' in block
    lock = JS[JS.index("function clearUnlockedWorkspace(message)"):JS.index("function lockForAccountSwitch()")]
    assert 'currentKey=null' in lock and 'vaultData=null' in lock
    assert 'indexedDB.deleteDatabase' not in lock
    assert 'objectStore(STORE).clear' not in lock


def test_logout_signal_contains_no_username_or_session_identifier():
    block = logout_function_source()
    notice_block = block[:block.index("    playIPSNotes")]
    assert 'type:"ips-logout"' in notice_block
    assert 'removeItem("ips_signed_in_username_v1")' in notice_block
    assert 'IPS_CURRENT_USERNAME' not in notice_block
    assert 'username:' not in notice_block.lower()
    assert 'session_id' not in notice_block.lower()
    assert 'csrf' not in notice_block.lower()


def test_patch30_asset_versions_are_bumped():
    assert 'offline-work-v2.js?v=20261222-v57' in HTML
    assert 'offline-work-v2-shell.js?v=20261222-v57' in HTML
