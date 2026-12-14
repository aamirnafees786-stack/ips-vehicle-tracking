from pathlib import Path
import ast

ROOT=Path(__file__).parent
APP=(ROOT/"app_postgres.py").read_text()
JS=(ROOT/"static/offline-work.js").read_text()
HTML=(ROOT/"static/offline-work.html").read_text()

def function_source(name):
    tree=ast.parse(APP)
    node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name==name)
    return ast.get_source_segment(APP,node)

def test_short_waiting_offline_sync_is_permission_checked_and_validated():
    route=function_source("offline_sync_api")
    assert '"short_time_waiting_create"' in route and '"short_time_waiting_depart"' in route
    assert 'has_permission("operate")' in route
    assert 'SHORT_WAITING_DURATIONS' in route
    assert 'short_time_waiting_created_offline_sync' in route
    assert 'short_time_waiting_departed_offline_sync' in route

def test_vehicle_observation_offline_sync_is_permission_checked_and_photo_validated():
    route=function_source("offline_sync_api")
    assert '"vehicle_observation_create"' in route
    assert 'has_permission("record_parking_observation")' in route
    assert 'police_reported' in route and 'photo_bytes' in route
    assert 'Vehicle Observation Staging migration is not applied.' in route
    assert 'vehicle_observation_police_report_recorded_offline_sync' in route

def test_feature_snapshot_obeys_permissions_and_never_returns_photo_bytes():
    route=function_source("offline_feature_snapshot_api")
    assert 'has_permission("operate")' in route
    assert 'has_permission("record_parking_observation")' in route
    assert 'photo_bytes,' not in route
    assert 'photo_available' in route and 'Cache-Control' in route

def test_offline_workspace_has_phase4_sections_and_encrypted_queue_handlers():
    for value in ('short_time_waiting_create','short_time_waiting_depart','vehicle_observation_create',
                  'saveShortWaitingOffline','saveVehicleObservationOffline','refreshFeatureSnapshot'):
        assert value in JS
    assert 'shortWaitingOfflineSection' in HTML and 'vehicleObservationOfflineSection' in HTML
    assert 'photo must not exceed' not in JS.lower() or '5*1024*1024' in JS

def test_bootstrap_includes_phase4_permissions():
    route=function_source('offline_bootstrap_api')
    for key in ('record_parking_observation','view_wrong_parking','view_without_ticket','resolve_parking_observation'):
        assert f'"{key}"' in route

def test_short_waiting_snapshot_includes_active_and_recent_history():
    route=function_source('offline_feature_snapshot_api')
    assert 'short_time_waiting_history' in route
    assert 'ORDER BY started_at DESC, id DESC LIMIT 200' in route

def test_parking_monitoring_offline_snapshot_uses_cached_vehicle_data_and_is_labeled():
    assert 'renderParkingMonitoringSnapshot' in JS
    assert '7+ days' in JS and '15+ days' in JS
    assert 'Cached records only' in JS
    assert 'offlineParkingMonitoring' in HTML

def test_phase4_role_controls_separate_view_and_write_access():
    assert 'shortWaitingForm' in JS and 'featurePermission("operate")' in JS
    assert 'vehicleObservationForm' in JS and 'featurePermission("record_parking_observation")' in JS

def test_manual_parking_observation_create_and_resolve_are_permission_checked():
    route=function_source('offline_sync_api')
    assert '"parking_observation_create"' in route
    assert '"parking_observation_resolve"' in route
    assert 'has_permission("resolve_parking_observation")' in route
    assert 'parking_observation_created_offline_sync' in route
    assert 'parking_observation_resolved_offline_sync' in route

def test_manual_parking_observations_are_in_permission_filtered_snapshot():
    route=function_source('offline_feature_snapshot_api')
    assert 'manual_parking_observations' in route
    assert 'view_without_ticket' in route and 'view_wrong_parking' in route
    assert 'police_filter' in route

def test_offline_parking_monitoring_can_record_and_resolve_manual_observations():
    assert 'saveManualParkingObservationOffline' in JS
    assert 'parking_observation_resolve' in JS
    assert 'parkingManualOfflineSection' in HTML
    assert 'resolve_parking_observation' in JS
