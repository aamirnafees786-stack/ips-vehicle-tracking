"""Phase 7 regression coverage for offline roles, sync safety and conflicts."""
from pathlib import Path
import ast

ROOT = Path(__file__).parent
APP = (ROOT / "app_postgres.py").read_text()
JS = (ROOT / "static/offline-work.js").read_text()
HTML = (ROOT / "static/offline-work.html").read_text()
SW = (ROOT / "static/service-worker.js").read_text()


def function_source(name):
    tree = ast.parse(APP)
    node = next(
        n for n in tree.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name
    )
    return ast.get_source_segment(APP, node)


def test_offline_sync_requires_authenticated_session_and_uuid_operation_id():
    route = function_source("offline_sync_api")
    assert 'if not session.get("user")' in route
    assert 'str(uuid.UUID(operation_id))' in route
    assert '"Valid operation_id required"' in route


def test_offline_sync_rejects_unknown_operations_and_non_object_payloads():
    route = function_source("offline_sync_api")
    assert '"Invalid operation type"' in route
    assert '"Operation data must be an object"' in route
    for operation in (
        "receiving", "delivery", "guest_checkout", "payment_update",
        "short_time_waiting_create", "short_time_waiting_depart",
        "vehicle_observation_create", "parking_observation_create",
        "parking_observation_resolve", "notification_read", "notification_read_all",
        "account_registration_approve", "account_registration_reject",
        "second_vehicle_approval_create", "second_vehicle_approval_revoke",
        "staff_management_action", "manager_management_action",
    ):
        assert f'"{operation}"' in route


def test_each_offline_write_family_has_server_side_permission_revalidation():
    route = function_source("offline_sync_api")
    for check in (
        'has_permission("operate")', 'has_permission("guest_checkout")',
        'has_permission("edit_payments")', 'has_permission("record_parking_observation")',
        'has_permission("resolve_parking_observation")', 'not is_gm()',
        'has_permission("approve_second_vehicle")',
        'has_permission("revoke_second_vehicle")', 'not can_manage_staff()',
    ):
        assert check in route


def test_manager_offline_actions_keep_gm_or_area_manager_scope():
    route = function_source("offline_sync_api")
    assert 'is_gm() or session.get("role") == "IPS Area Manager"' in route


def test_sync_is_bound_to_current_username_and_operation_id_owner():
    route = function_source("offline_sync_api")
    assert 'username = session.get("user")' in route
    assert 'old["username"] != username' in route
    assert '"Operation ID unavailable"' in route


def test_sync_fingerprint_excludes_only_reauthentication_secrets():
    route = function_source("offline_sync_api")
    assert 'if k not in ("_manager_password", "_new_password")' in route
    assert 'json.dumps(fingerprint_data, sort_keys=True' in route
    assert 'hashlib.sha256(' in route


def test_reused_operation_id_with_changed_payload_is_rejected():
    route = function_source("offline_sync_api")
    assert 'old["operation_type"] != operation_type or old["payload_hash"] != payload_hash' in route
    assert '"Operation ID reused with different data"' in route


def test_completed_operation_returns_saved_idempotent_result():
    route = function_source("offline_sync_api")
    assert 'SELECT username, operation_type, payload_hash, status, result' in route
    assert 'return jsonify(result), 409 if old["status"] == "conflict" else 200' in route


def test_conflict_is_persisted_and_returned_as_http_409():
    route = function_source("offline_sync_api")
    assert "SET status='conflict', result=?::jsonb, completed_at=NOW()" in route
    assert 'return jsonify(result), 409' in route


def test_sync_completion_is_committed_before_success_response():
    route = function_source("offline_sync_api")
    assert "SET status='completed', result=?::jsonb, completed_at=NOW()" in route
    assert "con.commit()\n        return jsonify(result), 200" in route


def test_offline_client_checks_login_account_before_sync():
    assert 'const serverConfig=await fetchBootstrap()' in JS
    assert 'serverConfig.username!==currentUsername' in JS
    assert 'A different account is logged in' in JS


def test_offline_client_keeps_passwords_out_of_persisted_queue_data():
    assert 'syncData._manager_password = managerPassword' in JS
    assert 'syncData._new_password = newPassword' in JS
    assert 'item.data._manager_password' not in JS
    assert 'item.data._new_password' not in JS


def test_conflict_ui_displays_server_error_using_text_content():
    queue_fn = JS[JS.index("function showQueue()"):JS.index("async function retryConflictedOperation")]
    assert 'item.error' in queue_fn
    assert 'error.textContent=' in queue_fn
    assert 'item.status === "Conflict"' in queue_fn


def test_conflict_retry_requires_user_confirmation_and_new_operation_id():
    retry_fn = JS[JS.index("async function retryConflictedOperation"):JS.index("function renderVehicles")]
    assert 'window.confirm(' in retry_fn
    assert 'item.previous_operation_ids' in retry_fn
    assert 'item.operation_id=uid()' in retry_fn
    assert 'item.status="Waiting"' in retry_fn
    assert 'delete item.error' in retry_fn


def test_conflict_retry_preserves_original_payload_for_operator_review():
    retry_fn = JS[JS.index("async function retryConflictedOperation"):JS.index("function renderVehicles")]
    assert 'item.data=' not in retry_fn
    assert 'item.operation_id' in retry_fn
    assert 'same saved details' in retry_fn


def test_conflicted_operations_are_not_silently_retried_automatically():
    sync_fn = JS[JS.index("async function syncQueue()"):JS.index("async function refreshOfflineData")]
    assert 'response.status===409 ? "Conflict"' in sync_fn
    assert 'throw new Error(item.error)' in sync_fn
    assert 'retryConflictedOperation(' not in sync_fn


def test_queue_renders_conflict_retry_control_only_for_conflict_state():
    queue_fn = JS[JS.index("function showQueue()"):JS.index("async function retryConflictedOperation")]
    assert 'if(item.status === "Conflict")' in queue_fn
    assert 'Retry with New Operation ID' in queue_fn
    assert 'retry.addEventListener("click"' in queue_fn


def test_phase7_static_asset_versions_force_updated_offline_workspace():
    assert 'ips-pwa-v8-offline-phase7' in SW
    assert 'offline-work.js?v=20261214-ips-offline-phase7' in HTML


def test_previous_offline_phase_regression_suites_remain_present():
    expected = (
        "test_offline_pwa_foundation.py",
        "test_offline_phase2_dashboard.py",
        "test_offline_phase3_payments_conditions_valuables.py",
        "test_offline_phase4_waiting_observation.py",
        "test_offline_phase5_notifications_approvals_staff.py",
        "test_offline_phase6_scanner_reports_history.py",
    )
    for name in expected:
        assert (ROOT / name).is_file()
