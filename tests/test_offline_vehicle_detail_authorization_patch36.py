from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "static" / "offline-work-v2.js").read_text()
HTML = (ROOT / "static" / "offline-work-v2.html").read_text()
APP = (ROOT / "app_postgres.py").read_text()


def test_vehicle_detail_401_is_reported_as_expired_online_session():
    start = JS.index("async function downloadAllVehicles()")
    end = JS.index("\nfunction config()", start)
    block = JS[start:end]
    assert 'detailResponse.status === 401' in block
    assert 'Online login expired. Log in again.' in block


def test_vehicle_detail_403_invalidates_stale_server_vehicle_snapshot():
    start = JS.index("async function downloadAllVehicles()")
    end = JS.index("\nfunction config()", start)
    block = JS[start:end]
    assert 'detailResponse.status === 403' in block
    assert 'return {vehicles:[], accessRevoked};' in block
    assert 'Do not retain stale server vehicle rows' in block


def test_refresh_replaces_server_rows_but_keeps_local_records_and_queue():
    start = JS.index("async function refreshOfflineData(")
    end = JS.index("\n// Keep one decrypted vault writer", start)
    block = JS[start:end]
    assert 'const downloaded=downloadResult.vehicles;' in block
    assert 'String(v.id).startsWith("local-")' in block
    assert 'vaultData.vehicles=[...local,...downloaded];' in block
    assert 'Pending offline operations remain saved.' in block
    assert 'vaultData.queue' in block


def test_detail_endpoint_uses_json_authorization_statuses():
    start = APP.index('def offline_vehicle_details_api():')
    end = APP.index('\n@app.route("/api/guest-valuables/', start)
    block = APP[start:end]
    assert 'return jsonify({"ok": False, "message": "Login required"}), 401' in block
    assert 'return jsonify({"ok": False, "message": "Vehicle detail access denied"}), 403' in block


def test_vehicle_asset_versions_bumped_for_patch36():
    assert 'offline-work-v2.js?v=20261219-same-look-v14' in HTML
    assert 'offline-work-v2-shell.js?v=20261219-same-look-v14' in HTML
