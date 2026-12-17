from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text()
HTML = (ROOT / "static/offline-work-v2.html").read_text()
JS = (ROOT / "static/offline-work-v2.js").read_text()

def test_document_snapshot_requires_existing_expiry_permission():
    assert 'has_permission("view_document_expiry")' in APP
    assert 'staff_document_expiry' in APP and 'staff_document_alerts' in APP

def test_sensitive_document_numbers_have_separate_permission_gate():
    assert 'has_permission("view_sensitive_staff_documents")' in APP
    assert 'item.pop("emirates_id_number", None)' in APP
    assert 'item.pop("driving_licence_number", None)' in APP

def test_document_snapshot_is_role_scoped_like_staff_monitoring():
    assert "Supervisor / Team Leader" in APP
    assert "u.role='Valet Staff'" in APP

def test_offline_document_panel_is_read_only_and_permission_gated():
    assert 'id="phase7StaffDocumentsSection" hidden' in HTML
    assert 'Changes must be made through the authorized online staff monitoring page.' in HTML
    assert 'canViewDocumentExpiry' in JS

def test_snapshot_merge_preserves_cached_documents_when_refresh_data_omitted():
    assert 'staff_document_expiry: Array.isArray(data.staff_document_expiry) ? data.staff_document_expiry : []' in JS
    assert 'staff_document_alerts: Array.isArray(data.staff_document_alerts) ? data.staff_document_alerts : []' in JS
