from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "static" / "offline-work-v2.js").read_text()
HTML = (ROOT / "static" / "offline-work-v2.html").read_text()


def test_vehicle_list_403_discards_stale_server_snapshot():
    start = JS.index("async function downloadAllVehicles()")
    end = JS.index("\nfunction config()", start)
    block = JS[start:end]
    assert "if(response.status===403)" in block
    assert "accessRevoked=true;" in block
    assert "return {vehicles:[], accessRevoked};" in block
    assert "Drop stale server rows" in block


def test_vehicle_list_and_detail_401_preserve_status_for_auth_gate():
    start = JS.index("async function downloadAllVehicles()")
    end = JS.index("\nfunction config()", start)
    block = JS[start:end]
    assert "error.status = response.status;" in block
    assert "error.status = detailResponse.status;" in block


def test_feature_and_archive_401_preserve_status_for_auth_gate():
    start = JS.index("async function refreshFeatureSnapshot()")
    end = JS.index("\nasync function syncQueueCore(manual=false)", start)
    block = JS[start:end]
    assert "error.status = response.status;" in block
    assert "error.status = archiveResponse.status" in block


def test_refresh_auth_failure_blocks_automatic_queue_retries():
    start = JS.index("async function refreshOfflineData(")
    end = JS.index("\n// Keep one decrypted vault writer", start)
    block = JS[start:end]
    assert "error.status===401 || error.status===403" in block
    assert "syncAuthorizationBlocked = true" in block
    assert 'String(v.id).startsWith("local-")' in block
    assert "vaultData.queue" in block


def test_patch39_asset_cache_version_is_bumped():
    assert 'offline-work-v2.js?v=20261219-same-look-v15' in HTML
    assert 'offline-work-v2-shell.js?v=20261219-same-look-v15' in HTML
