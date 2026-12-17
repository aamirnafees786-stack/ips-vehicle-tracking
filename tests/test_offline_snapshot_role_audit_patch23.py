"""Patch 23 source-level regression tests for offline snapshot role parity."""
from pathlib import Path
import ast

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text()


def function_source(name):
    tree = ast.parse(APP)
    node = next(
        n for n in tree.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name
    )
    return ast.get_source_segment(APP, node)


SNAPSHOT = function_source("offline_feature_snapshot_api")
ARCHIVES = function_source("offline_archives_api")


def test_feature_snapshot_requires_login_before_database_open():
    assert SNAPSHOT.index('if not session.get("user")') < SNAPSHOT.index("con = database()")


def test_short_waiting_snapshot_uses_existing_operational_view_gate_and_explicit_fields():
    assert 'can_wait = has_permission("operate") or has_permission("view_all_vehicles")' in SNAPSHOT
    block = SNAPSHOT[SNAPSHOT.index('if can_wait'):SNAPSHOT.index('can_observe =')]
    assert "SELECT id, plate_number" in block
    assert "SELECT *" not in block


def test_manual_observation_snapshot_uses_existing_view_permissions_and_type_filter():
    assert 'has_permission("view_wrong_parking")' in SNAPSHOT
    assert 'has_permission("view_without_ticket")' in SNAPSHOT
    assert 'has_permission("record_parking_observation")' in SNAPSHOT
    assert 'observation_type IN ({marks})' in SNAPSHOT
    assert "status='active'" in SNAPSHOT


def test_notifications_are_scoped_to_current_role_and_username_read_marker():
    block = SNAPSHOT[SNAPSHOT.index("# Notifications are cached"):SNAPSHOT.index("# Audit history")]
    assert "n.target_roles @> ?::jsonb" in block
    assert "r.username=?" in block
    assert 'json.dumps([session.get("role", "")])' in block


def test_audit_history_is_limited_to_gm_and_area_manager():
    block = SNAPSHOT[SNAPSHOT.index("# Audit history"):SNAPSHOT.index("# Read-only vehicle fine-check")]
    assert 'if is_gm() or session.get("role") == "IPS Area Manager"' in block
    assert "LIMIT 200" in block


def test_fine_check_and_mulkiya_metadata_keep_separate_existing_permission_gates():
    assert 'if has_permission("police_fine_check")' in SNAPSHOT
    mulkiya = SNAPSHOT[SNAPSHOT.index("# Mulkiya snapshot"):SNAPSHOT.index("# Read-only Mulkiya expiry")]
    assert 'has_permission("view_vehicle_records") or is_gm()' in mulkiya
    assert 'has_permission("view_vehicle_photos") or is_gm()' in mulkiya
    assert "document_bytes" not in mulkiya
    assert "SELECT *" not in mulkiya


def test_scanner_snapshot_requires_both_scanner_and_all_vehicle_permissions():
    block = SNAPSHOT[SNAPSHOT.index("# Offline plate lookup"):SNAPSHOT.index("# Vehicle event timeline")]
    assert 'has_permission("use_photo_plate_scanner") and has_permission("view_all_vehicles")' in block
    assert "SELECT id, ticket_number" in block
    assert "SELECT *" not in block


def test_vehicle_history_snapshot_requires_existing_history_permission_and_omits_raw_details():
    block = SNAPSHOT[SNAPSHOT.index("# Vehicle event timeline"):SNAPSHOT.index("# Staff login/logout history")]
    assert 'if has_permission("view_all_vehicles")' in block
    assert '"summary": summary' in block
    assert '"details":' not in block
    assert "photo_bytes" not in block


def test_staff_activity_and_staff_document_expiry_preserve_supervisor_valet_scope():
    activity = SNAPSHOT[SNAPSHOT.index("# Staff login/logout history"):SNAPSHOT.index("# Staff document expiry snapshot")]
    assert 'has_permission("view_staff_activity")' in activity
    assert "role='Valet Staff'" in activity

    documents = SNAPSHOT[SNAPSHOT.index("# Staff document expiry snapshot"):SNAPSHOT.index("if can_manage_staff()")]
    assert 'has_permission("view_document_expiry")' in documents
    assert 'has_permission("view_sensitive_staff_documents")' in documents
    assert 'item.pop("emirates_id_number", None)' in documents
    assert 'item.pop("driving_licence_number", None)' in documents
    assert 'item.pop("mobile", None)' in documents
    assert "role='Valet Staff'" in documents


def test_staff_management_and_manager_management_have_distinct_role_gates():
    assert 'if can_manage_staff() and _feature_table_exists(con, "staff")' in SNAPSHOT
    assert 'if (is_gm() or session.get("role") == "IPS Area Manager")' in SNAPSHOT


def test_archive_snapshot_denies_valet_and_filters_each_archive_by_existing_permission():
    assert 'if not session.get("user")' in ARCHIVES
    assert 'has_permission("archive_vehicle_records") and session.get("role") != "Valet Staff"' in ARCHIVES
    assert 'has_permission("archive_payments") and session.get("role") != "Valet Staff"' in ARCHIVES
    assert 'if can_vehicles:' in ARCHIVES
    assert 'if can_payments:' in ARCHIVES
    assert '"archive_vehicle_records": can_vehicles' in ARCHIVES
    assert '"archive_payments": can_payments' in ARCHIVES
    assert "Cache-Control" in ARCHIVES
