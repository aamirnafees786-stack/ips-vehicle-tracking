from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "static" / "offline-work-v2.js").read_text()
HTML = (ROOT / "static" / "offline-work-v2.html").read_text()


def test_bootstrap_distinguishes_expired_login_from_forbidden_access():
    start = JS.index("async function fetchBootstrap()")
    end = JS.index("\nasync function downloadAllVehicles()", start)
    block = JS[start:end]
    assert 'response.status===401' in block
    assert 'Online login expired. Log in again.' in block
    assert 'response.status===403' in block
    assert 'Online access denied. Check your IPS account permissions.' in block


def test_feature_snapshot_403_clears_server_rows_instead_of_retaining_stale_data():
    start = JS.index("async function refreshFeatureSnapshot()")
    end = JS.index("\nasync function syncQueueCore(manual=false)", start)
    block = JS[start:end]
    assert 'response.status === 403' in block
    assert '{ok:true, username:currentUsername}' in block
    assert 'const old = vaultData.feature_snapshot || {};' in block
    assert 'pending_vehicle_observations: pendingObservations' in block
    assert 'archived_vehicles: archiveData.archived_vehicles || []' in block


def test_sync_401_and_403_preserve_operation_id_and_queue_item():
    start = JS.index("async function syncQueueCore(manual=false)")
    end = JS.index("\n\n// Serialize sync", start)
    block = JS[start:end]
    assert 'response.status===401 ? "Waiting for online login"' in block
    assert 'response.status===403 ? "Permission denied"' in block
    assert 'item.operation_id' in block
    assert 'vaultData.queue=vaultData.queue.filter(row=>row.operation_id!==item.operation_id);' in block
    failure = block[block.index('if(!response.ok || !result.ok)'):block.index('\n\n      if(item.operation_type==="receiving")')]
    assert 'await encryptAndSave();' in failure
    assert 'throw new Error(item.error);' in failure
    assert 'vaultData.queue.shift();' not in failure


def test_permission_denied_is_visible_in_queue_item_status():
    assert 'String(item.status || "Waiting")' in JS
    assert '"Reason it could not sync: "' in JS
    assert 'Permission denied' in JS


def test_offline_assets_are_versioned_for_patch37():
    assert 'offline-work-v2.js?v=20261219-same-look-v13' in HTML
    assert 'offline-work-v2-shell.js?v=20261219-same-look-v13' in HTML
