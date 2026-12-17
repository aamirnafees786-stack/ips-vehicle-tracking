from pathlib import Path
import ast

ROOT = Path(__file__).parent
APP = (ROOT / "app_postgres.py").read_text()
JS = (ROOT / "static/offline-work.js").read_text()
HTML = (ROOT / "static/offline-work.html").read_text()
SW = (ROOT / "static/service-worker.js").read_text()


def function_source(name):
    tree = ast.parse(APP)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    return ast.get_source_segment(APP, node)


def test_phase5_operations_are_whitelisted_and_permission_gated():
    route = function_source("offline_sync_api")
    for operation in (
        "notification_read", "notification_read_all",
        "account_registration_approve", "account_registration_reject",
        "second_vehicle_approval_create", "second_vehicle_approval_revoke",
        "staff_management_action",
    ):
        assert f'"{operation}"' in route
    assert 'not is_gm()' in route
    assert 'has_permission("approve_second_vehicle")' in route
    assert 'has_permission("revoke_second_vehicle")' in route
    assert 'not can_manage_staff()' in route


def test_offline_notification_reads_revalidate_role_visibility():
    route = function_source("offline_sync_api")
    assert "app_notifications" in route
    assert "target_roles @> ?::jsonb" in route
    assert "app_notification_reads" in route
    assert "notification_read_all" in route


def test_account_approval_sync_is_gm_only_reauthenticates_and_revalidates():
    route = function_source("offline_sync_api")
    assert "role IN ('admin','GM')" in route
    assert "_manager_password" in route
    assert "account_registrations" in route
    assert "PUBLIC_REGISTRATION_ROLES" in route
    assert "role_limit" in route
    assert "already reviewed" in route


def test_second_vehicle_approval_sync_rechecks_server_constraints():
    route = function_source("offline_sync_api")
    assert "LOCK TABLE vehicles IN SHARE ROW EXCLUSIVE MODE" in route
    assert "if count != 1" in route
    assert "status='approved'" in route
    assert "Only an unused approval can be revoked." in route


def test_staff_management_sync_reauthenticates_and_covers_existing_staff_actions():
    route = function_source("offline_sync_api")
    for action in ("add_staff", "edit_staff", "update_staff_role",
                   "update_staff_username", "toggle_staff", "remove_staff",
                   "restore_staff", "reset_staff_password"):
        assert f'"{action}"' in route
    assert "_manager_password" in route and "_new_password" in route
    assert "generate_password_hash(new_password)" in route
    assert "staff_management_action" in route


def test_sync_passwords_are_excluded_from_persisted_operation_fingerprint():
    route = function_source("offline_sync_api")
    assert 'if k not in ("_manager_password", "_new_password")' in route
    assert 'syncData._manager_password = managerPassword' in JS
    assert 'syncData._new_password = newPassword' in JS
    assert "item.data._manager_password" not in JS
    assert "item.data._new_password" not in JS


def test_phase5_snapshot_is_permission_filtered_and_excludes_password_hash():
    route = function_source("offline_feature_snapshot_api")
    assert 'payload["notifications"]' in route
    assert 'payload["account_approvals"]' in route
    assert "if is_gm()" in route
    assert 'payload["staff_management"]' in route
    assert "if can_manage_staff()" in route
    assert "password_hash" not in route
    assert "Cache-Control" in route


def test_phase5_offline_workspace_contains_notifications_approvals_and_staff_sections():
    for value in ("phase5NotificationsSection", "phase5ApprovalsSection",
                  "phase5StaffManagementSection", "queueStaffActionButton",
                  "queueSecondVehicleApprovalButton", "markAllNotificationsReadButton"):
        assert value in HTML
    for value in ("renderPhase5Snapshot", "notification_read",
                  "account_registration_approve", "second_vehicle_approval_create",
                  "staff_management_action", "Waiting for manager password"):
        assert value in JS


def test_phase5_permissions_are_in_offline_bootstrap():
    route = function_source("offline_bootstrap_api")
    for key in ("approve_second_vehicle", "revoke_second_vehicle", "manage_staff", "manage_managers", "is_gm"):
        assert f'"{key}"' in route


def test_phase5_static_assets_have_new_cache_version():
    assert "ips-pwa-v8-offline-phase7" in SW
    assert "offline-work.js?v=20261214-ips-offline-phase5" in HTML


def test_manager_management_offline_actions_keep_existing_role_scope_and_password_reauth():
    route = function_source("offline_sync_api")
    assert '"manager_management_action"' in route
    assert 'session.get("role") == "IPS Area Manager"' in route
    for action in ("add_manager", "reset_manager_password", "toggle_manager",
                   "toggle_manager_staff", "toggle_manager_permission"):
        assert f'"{action}"' in route
    assert "MANAGER_ROLES" in route
    assert "_manager_password" in route and "_new_password" in route


def test_manager_snapshot_and_workspace_are_role_gated():
    route = function_source("offline_feature_snapshot_api")
    bootstrap = function_source("offline_bootstrap_api")
    assert 'payload["manager_management"]' in route
    assert '"manage_managers"' in bootstrap
    assert "phase5ManagerManagementSection" in HTML
    assert "manager_management_action" in JS
