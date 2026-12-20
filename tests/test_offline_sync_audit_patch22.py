"""Patch 22 source-level audit tests for offline-sync operations and authorization."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")


def endpoint():
    start = APP.index('@app.route("/api/offline-sync", methods=["POST"])')
    end = APP.index('@app.route("/api/offline-feature-snapshot", methods=["GET"])', start)
    return APP[start:end]


def allowlist(block):
    match = re.search(r'if operation_type not in \((.*?)\):\s*\n\s*return jsonify', block, re.S)
    assert match, "offline-sync operation allowlist missing"
    return re.findall(r'"([a-z_]+)"', match.group(1))


def test_every_allowlisted_operation_has_an_explicit_handler_branch():
    block = endpoint()
    operations = allowlist(block)
    assert len(operations) == 17
    for op in operations:
        branch = re.compile(
            r'(?:if|elif) operation_type == "' + re.escape(op) + r'"'
            r'|(?:if|elif) operation_type in \([^\n]*"' + re.escape(op) + r'"',
        )
        assert branch.search(block), f"Allowlisted operation has no explicit handler: {op}"


def test_each_mutating_operation_is_authorized_before_database_connection():
    block = endpoint()
    gate_end = block.index("con = database()")
    gates = block[:gate_end]
    expected = {
        'receiving': 'has_permission("operate")',
        'delivery': 'has_permission("operate")',
        'guest_checkout': 'has_permission("guest_checkout")',
        'payment_update': 'has_permission("edit_payments")',
        'short_time_waiting_create': 'has_permission("operate")',
        'short_time_waiting_depart': 'has_permission("operate")',
        'vehicle_observation_create': 'has_permission("record_parking_observation")',
        'parking_observation_create': 'has_permission("record_parking_observation")',
        'parking_observation_resolve': 'has_permission("resolve_parking_observation")',
        'account_registration_approve': 'is_gm()',
        'account_registration_reject': 'is_gm()',
        'second_vehicle_approval_create': 'has_permission("approve_second_vehicle")',
        'second_vehicle_approval_revoke': 'has_permission("revoke_second_vehicle")',
        'staff_management_action': 'can_manage_staff()',
        'manager_management_action': 'is_gm() or session.get("role") == "IPS Area Manager"',
    }
    for operation, guard in expected.items():
        assert operation in gates and guard in gates, f"Missing early authorization for {operation}"


def test_notification_reads_are_scoped_to_current_role_and_username():
    block = endpoint()
    one = block.split('elif operation_type == "notification_read":', 1)[1].split('elif operation_type == "notification_read_all":', 1)[0]
    all_rows = block.split('elif operation_type == "notification_read_all":', 1)[1].split('# ---------------- GM ACCOUNT APPROVALS', 1)[0]
    assert "target_roles @> ?::jsonb" in one
    assert 'json.dumps([session.get("role", "")])' in one
    assert "VALUES (?, ?) ON CONFLICT (notification_id, username) DO NOTHING" in one
    assert "target_roles @> ?::jsonb" in all_rows
    assert 'SELECT n.id, ? FROM app_notifications n' in all_rows
    assert 'ON CONFLICT (notification_id, username) DO NOTHING' in all_rows


def test_all_account_and_staff_management_paths_require_fresh_password():
    block = endpoint()
    for op in ('account_registration_approve', 'account_registration_reject'):
        assert op in block
    assert 'str(data.get("_manager_password", ""))' in block
    assert 'check_password_hash(admin["password"], supplied_password)' in block
    staff = block.split('elif operation_type == "staff_management_action":', 1)[1].split('# ---------------- MANAGER ACCOUNT MANAGEMENT', 1)[0]
    manager = block.split('elif operation_type == "manager_management_action":', 1)[1]
    assert 'check_password_hash(manager_auth["password"], supplied_password)' in manager
    assert 'str(data.get("_new_password", ""))' in staff
    assert 'str(data.get("_new_password", ""))' in manager


def test_reauthentication_passwords_are_not_in_idempotency_fingerprint():
    block = endpoint()
    assert 'if k not in ("_manager_password", "_new_password")' in block
    assert 'json.dumps(fingerprint_data, sort_keys=True' in block


def test_mutating_observation_and_short_waiting_paths_write_audit_records():
    block = endpoint()
    for marker in (
        'write_audit_log(con, "short_time_waiting_created_offline_sync"',
        'write_audit_log(con, "short_time_waiting_departed_offline_sync"',
        'write_audit_log(con, "vehicle_observation_police_report_recorded_offline_sync"',
        'write_audit_log(con, "parking_observation_created_offline_sync"',
        'write_audit_log(con, "parking_observation_resolved_offline_sync"',
    ):
        assert marker in block, f"Missing audit write: {marker}"


def test_conflict_and_failure_paths_do_not_acknowledge_as_completed():
    block = endpoint()
    assert '"status": "conflict"' in block
    assert 'return jsonify(result), 409' in block
    assert 'con.rollback()' in block
    assert '"message": reason}), 500' in block  # v11: exact reason, not generic
    assert "Sync failed. Operation can be retried." not in block
    assert "SET status='completed', result=?::jsonb, completed_at=NOW()" in block
    assert block.rindex("con.commit()") > block.index("SET status='completed', result=?::jsonb")


def test_business_action_and_idempotency_record_are_committed_together():
    block = endpoint()
    assert "INSERT INTO offline_sync_operations" in block
    assert "ON CONFLICT (operation_id) DO NOTHING" in block
    assert "WHERE operation_id=?\n                FOR UPDATE" in block
    assert "old[\"username\"] != username" in block
    assert "old[\"operation_type\"] != operation_type or old[\"payload_hash\"] != payload_hash" in block
    assert "con.commit()" in block and "con.rollback()" in block


def test_offline_sync_rejects_anonymous_or_malformed_requests_before_database_open():
    block = endpoint()
    db_at = block.index("con = database()")
    assert 'if not session.get("user")' in block[:db_at]
    assert 'uuid.UUID(operation_id)' in block[:db_at]
    assert 'if not isinstance(data, dict)' in block[:db_at]
    assert '"Invalid operation type"' in block[:db_at]


def test_all_17_server_operations_are_reachable_from_offline_client_queue():
    js = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
    phase5 = js.split("async function queuePhase5Operation", 1)[1].split("function renderPhase5Snapshot", 1)[0]
    for op in allowlist(endpoint()):
        direct = f'addQueue("{op}"'
        generic = f'queuePhase5Operation("{op}"'
        assert direct in js or generic in js, f"No offline client enqueue path found for {op}"
    assert 'addQueue(operationType, data)' in phase5
