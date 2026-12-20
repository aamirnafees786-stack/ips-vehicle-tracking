"""Patch 29 source-level tests for account-switch and page-lifecycle locking."""
from pathlib import Path
import ast

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")


def function_source(name):
    tree = ast.parse(APP)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    return ast.get_source_segment(APP, node)


def block_between(start, end):
    a = JS.index(start)
    b = JS.index(end, a)
    return JS[a:b]


def test_lock_clears_only_in_memory_secrets_and_account_data():
    block = block_between("function clearUnlockedWorkspace(message)", "function lockForAccountSwitch()")
    for item in ("currentKey=null", "currentSalt=null", "currentUsername=null", "vaultData=null"):
        assert item in block
    assert "indexedDB.deleteDatabase" not in block
    assert ".clear()" not in block
    assert "putVault" not in block


def test_lock_hides_workspace_and_returns_to_pin_gate():
    block = block_between("function clearUnlockedWorkspace(message)", "function lockForAccountSwitch()")
    assert 'workspace.classList.add("hidden")' in block
    assert 'lockSection.classList.remove("hidden")' in block
    assert '$("offlinePin").value=""' in block
    assert 'new CustomEvent("ips-offline-v2-locked")' in block


def test_account_switch_locks_and_reloads_permission_aware_authenticated_route():
    block = block_between("function lockForAccountSwitch()", "function updateConnection(")
    assert "clearUnlockedWorkspace(" in block
    assert 'window.location.replace("/offline-work-v2")' in block
    assert "navigator.onLine" in block


def test_online_ping_account_mismatch_invokes_lock_not_warning_only():
    block = block_between("async function recoverWhenOnline()", "function start()")
    mismatch = block.index("ping.username !== currentUsername")
    lock = block.index("lockForAccountSwitch()", mismatch)
    assert mismatch < lock
    assert "Offline data remains protected." not in block


def test_sync_bootstrap_account_mismatch_locks_before_any_queue_post():
    block = block_between("async function syncQueueCore(manual=false)", "// Serialize sync across tabs")
    mismatch = block.index("serverConfig.username!==currentUsername")
    lock = block.index("lockForAccountSwitch()", mismatch)
    post = block.index('fetch("/api/offline-sync"')
    assert mismatch < lock < post


def test_pagehide_locks_unlocked_memory_and_stops_camera_without_deleting_vault():
    block = block_between("function start()", "openDatabase().then(database=>")
    assert 'window.addEventListener("pagehide"' in block
    assert "stopOfflineBarcodeScanner()" in block
    assert "clearUnlockedWorkspace(" in block
    assert "indexedDB.deleteDatabase" not in block


def test_account_lock_preserves_encrypted_queue_and_database_records():
    block = block_between("function clearUnlockedWorkspace(message)", "function updateConnection(")
    assert "vaultData=null" in block
    assert "indexedDB" not in block
    assert "queue" not in block.lower() or "pending queue remain saved" in JS


def test_offline_v2_asset_versions_bumped_for_lock_lifecycle_fix():
    assert 'offline-work-v2.js?v=20261219-same-look-v13' in HTML
    assert 'offline-work-v2-shell.js?v=20261219-same-look-v13' in HTML
