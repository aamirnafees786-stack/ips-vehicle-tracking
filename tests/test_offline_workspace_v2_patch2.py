from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text()
SHELL = (ROOT / "static/offline-work-v2-shell.js").read_text()

def test_permission_catalog_uses_existing_authoritative_checker():
    assert "_offline_permission_names.update(_role_permissions.keys())" in APP
    assert "_permission_name: has_permission(_permission_name)" in APP
    assert 'payload["permission_catalog"] = sorted(_offline_permission_names)' in APP

def test_permission_matrix_not_redefined_by_patch():
    assert "ROLE_PERMISSION_DEFAULTS = {" not in APP[APP.find("# Publish the complete authoritative permission vocabulary"):APP.find("# Publish the complete authoritative permission vocabulary") + 1500]

def test_v2_shell_gates_sensitive_sections():
    for token in ["view_staff_reports", "use_barcode_scanner", "use_photo_plate_scanner", "view_reports", "manage_staff", "manage_managers", "edit_payments", "guest_checkout"]:
        assert token in SHELL

def test_v2_shell_uses_permission_catalog_flags_not_local_role_guessing():
    assert "const has = name => !!(window.IPSOfflineV2 && window.IPSOfflineV2.can(name));" in SHELL
    assert "pageAccess" in SHELL

def test_original_offline_workspace_route_is_preserved():
    assert '@app.route("/offline-work", methods=["GET"])' in APP
