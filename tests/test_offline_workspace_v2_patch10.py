from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text()
JS = (ROOT / "static/offline-work-v2.js").read_text()
HTML = (ROOT / "static/offline-work-v2.html").read_text()

def test_staff_activity_snapshot_uses_existing_permission_and_supervisor_scope():
    block = APP.split('def offline_feature_snapshot_api():', 1)[1].split('\n\n@app.route', 1)[0]
    assert 'has_permission("view_staff_activity")' in block
    assert "role='Valet Staff'" in block
    assert 'ORDER BY event_at DESC, id DESC LIMIT 300' in block
    assert 'payload["staff_activity"]' in block

def test_staff_activity_snapshot_exposes_only_non_sensitive_activity_fields():
    block = APP.split('if has_permission("view_staff_activity") and _feature_table_exists(con, "staff_activity"):', 1)[1].split('\n\n        if is_gm()', 1)[0]
    for field in ('username', 'staff_name', 'role', 'event_type', 'event_at', 'source'):
        assert field in block
    assert 'emirates_id_number' not in block
    assert 'driving_licence_number' not in block

def test_activity_ui_is_permission_gated_and_read_only():
    assert 'permissions.view_staff_activity' in JS
    assert 'phase10StaffActivitySection' in JS
    assert 'offlineStaffActivityRows' in HTML
    section = HTML.split('id="phase10StaffActivitySection"', 1)[1].split('</section>', 1)[0]
    assert '<form' not in section and '<button' not in section

def test_activity_snapshot_is_preserved_in_encrypted_vault_feature_snapshot():
    assert 'staff_activity: Array.isArray(data.staff_activity) ? data.staff_activity : []' in JS
    assert 'await encryptAndSave(); renderFeatureSnapshot();' in JS
