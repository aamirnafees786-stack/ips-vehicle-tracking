from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_permission_filtered_snapshot_has_explicit_empty_defaults():
    source = (ROOT / "app_postgres.py").read_text()
    start = source.index('def offline_feature_snapshot_api():')
    end = source.index('@app.route("/api/offline-archives"', start)
    handler = source[start:end]
    for key in (
        "vehicle_fine_checks", "mulkiya_documents",
        "mulkiya_expiry_records", "staff_document_expiry",
        "staff_document_alerts",
    ):
        assert f'"{key}": []' in handler
    assert '"mulkiya_document_download_allowed": False' in handler


def test_client_does_not_fall_back_to_old_permission_filtered_rows():
    source = (ROOT / "static/offline-work-v2.js").read_text()
    start = source.index("async function refreshFeatureSnapshot()")
    end = source.index("async function syncQueueCore(manual=false)", start)
    refresh = source[start:end]
    for key in (
        "short_time_waiting_history", "notifications", "account_approvals",
        "second_vehicle_approvals", "parked_rooms", "staff_management",
        "manager_management", "staff_document_expiry", "staff_document_alerts",
        "staff_activity", "audit_logs", "vehicle_fine_checks",
        "mulkiya_documents", "mulkiya_expiry_records", "vehicle_event_timeline",
        "guest_checkout_history", "plate_scanner_vehicles",
    ):
        assert f"data.{key} || old.{key}" not in refresh
        assert f"Array.isArray(data.{key}) ? data.{key} : []" in refresh


def test_local_pending_work_is_still_preserved_during_snapshot_refresh():
    source = (ROOT / "static/offline-work-v2.js").read_text()
    start = source.index("async function refreshFeatureSnapshot()")
    end = source.index("async function syncQueueCore(manual=false)", start)
    refresh = source[start:end]
    assert 'String(r.id).startsWith("local-") || r.status==="departed_pending_sync"' in refresh
    assert 'const pendingObservations = old.pending_vehicle_observations || [];' in refresh
    assert 'pending_vehicle_observations: pendingObservations' in refresh
    assert 'status==="resolved_pending_sync"' in refresh


def test_permission_revocation_does_not_clear_operation_queue():
    source = (ROOT / "static/offline-work-v2.js").read_text()
    start = source.index("async function refreshFeatureSnapshot()")
    end = source.index("async function syncQueueCore(manual=false)", start)
    refresh = source[start:end]
    assert "vaultData.queue" not in refresh
    assert "operation_id" not in refresh


def test_snapshot_asset_cache_version_bumped():
    source = (ROOT / "static/offline-work-v2.html").read_text()
    assert "offline-work-v2.js?v=20261219-same-look-v20" in source
    assert "offline-work-v2-shell.js?v=20261219-same-look-v20" in source
