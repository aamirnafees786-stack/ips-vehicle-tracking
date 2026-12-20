from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "static" / "offline-work-v2.js").read_text()
HTML = (ROOT / "static" / "offline-work-v2.html").read_text()


def test_bootstrap_authorization_errors_keep_http_status_for_sync_gate():
    start = JS.index("async function fetchBootstrap()")
    end = JS.index("\nasync function downloadAllVehicles()", start)
    block = JS[start:end]
    assert "error.status = response.status" in block
    assert "response.status===401 || response.status===403" in block


def test_sync_401_403_blocks_automatic_retries_without_removing_queue_item():
    start = JS.index("async function syncQueueCore(manual=false)")
    end = JS.index("\n\n// Serialize sync", start)
    block = JS[start:end]
    failure = block[block.index("if(!response.ok || !result.ok)"):block.index('\n\n      if(item.operation_type==="receiving")')]
    assert "syncAuthorizationBlocked = true" in failure
    assert "await encryptAndSave();" in failure
    assert "throw new Error(item.error);" in failure
    assert "vaultData.queue.shift();" not in failure
    assert "error.status===401 || error.status===403" in block


def test_manual_sync_releases_gate_but_background_sync_does_not():
    start = JS.index("async function syncQueue(manual=false)")
    end = JS.index("\n\nasync function refreshOfflineData", start)
    block = JS[start:end]
    assert "if (manual) syncAuthorizationBlocked = false;" in block
    assert "else if (syncAuthorizationBlocked) return false;" in block
    assert 'addEventListener("click",()=>syncQueue(true))' in JS
    assert "if (syncAuthorizationBlocked) {" in JS


def test_pending_operation_identity_is_not_reset_by_authorization_gate():
    assert "item.operation_id" in JS
    assert "syncAuthorizationBlocked" in JS
    assert 'const lockName = "ips-offline-sync-v2:"' in JS


def test_patch38_asset_versions_are_bumped():
    assert 'offline-work-v2.js?v=20261219-same-look-v19' in HTML
    assert 'offline-work-v2-shell.js?v=20261219-same-look-v19' in HTML


def test_background_recovery_records_bootstrap_authorization_failure():
    start = JS.index("async function recoverWhenOnline()")
    end = JS.index("\nfunction start()", start)
    block = JS[start:end]
    assert "fetchBootstrap()" in block
    assert "error.status===401 || error.status===403" in block
    assert "syncAuthorizationBlocked = true" in block
