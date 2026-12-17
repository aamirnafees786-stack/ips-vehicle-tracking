"""Patch 26 source-level tests for online-only workflow boundaries."""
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


def test_vehicle_edit_checks_session_and_role_permission_before_database_access():
    block = function_source("edit_vehicle")
    assert block.index('if not session.get("user")') < block.index("con = database()")
    assert 'has_permission("edit_vehicle_records")' in block
    assert 'has_permission("edit_other_staff_guest_payment_details")' in block


def test_valet_vehicle_edit_is_restricted_to_guest_and_payment_fields():
    block = function_source("edit_vehicle")
    assert '"plate_number", "plate_code", "emirate", "plate_category"' in block
    assert '"guest_name", "room_number", "guest_contact_country"' in block
    assert '"payment_amount", "payment_method", "payment_reference", "payment_status"' in block
    assert "if is_valet and not is_manager" in block
    assert "Original receiving and delivery attribution remain unchanged" in block


def test_vehicle_edit_requires_reason_lock_audit_and_conflict_response():
    block = function_source("edit_vehicle")
    assert "len(reason) < 3" in block
    assert "FOR UPDATE" in block
    assert '"vehicle_record_corrected"' in block
    assert "con.commit()" in block
    assert "return \"Record changed or archived by another user. Refresh and retry.\", 409" in block


def test_archive_restore_routes_check_permissions_before_database_and_audit():
    for name, permission, event in (
        ("restore_vehicle", "archive_vehicle_records", "vehicle_record_restored"),
        ("restore_payment", "archive_payments", "payment_record_restored"),
    ):
        block = function_source(name)
        assert block.index('if not session.get("user")') < block.index("con = database()")
        assert f'has_permission("{permission}")' in block
        assert 'session.get("role") == "Valet Staff"' in block
        assert "len(reason) < 3" in block
        assert f'"{event}"' in block


def test_staff_document_update_checks_manage_staff_before_database_and_audits():
    block = function_source("staff_documents_update")
    assert block.index("if not can_manage_staff()") < block.index("con = database()")
    assert 'datetime.strptime(value, "%Y-%m-%d")' in block
    assert '"staff_documents_update"' in block


def test_ticket_settings_require_permission_and_positive_integer_before_database():
    block = function_source("ticket_setting")
    assert block.index('if not has_permission("manage_ticket_settings")') < block.index("con = database()")
    assert 'number.isdigit()' in block
    assert 'int(number) < 1' in block


def test_unsupported_online_only_mutations_are_not_offline_queue_operations():
    sync = function_source("offline_sync_api")
    allowlist_start = sync.index("if operation_type not in (")
    allowlist_end = sync.index("):", allowlist_start)
    allowlist = sync[allowlist_start:allowlist_end]
    for unsupported in ("vehicle_edit", "restore_vehicle", "restore_payment",
                        "staff_documents_update", "ticket_setting", "passkey"):
        assert unsupported not in allowlist
    for unsupported in ("vehicle_edit", "restore_vehicle", "restore_payment",
                        "staff_documents_update", "ticket_setting"):
        assert f'addQueue("{unsupported}"' not in JS
        assert f'queuePhase5Operation("{unsupported}"' not in JS


def test_offline_workspace_discloses_online_only_actions_and_read_only_snapshots():
    assert 'id="onlineOnlyBoundariesSection"' in HTML
    for phrase in ("Vehicle record corrections", "Restore archived vehicle and payment records",
                   "Update staff Emirates ID", "Change the next ticket number",
                   "Passkeys are not an offline authentication method", "read-only"):
        assert phrase.lower() in HTML.lower()
