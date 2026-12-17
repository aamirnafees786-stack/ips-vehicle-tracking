from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text()
JS = (ROOT / "static/offline-work-v2.js").read_text()
HTML = (ROOT / "static/offline-work-v2.html").read_text()

def test_mulkiya_expiry_snapshot_uses_existing_vehicle_record_permission():
    block = APP.split('def offline_feature_snapshot_api():', 1)[1].split('\n\n@app.route', 1)[0]
    section = block.split('# Read-only Mulkiya expiry monitor.', 1)[1].split('# Guest check-out history', 1)[0]
    assert 'has_permission("view_vehicle_records") or is_gm()' in section
    assert 'FROM vehicles' in section and 'mulkiya_expiry_date' in section
    assert 'LIMIT 300' in section and 'document_bytes' not in section

def test_mulkiya_expiry_snapshot_excludes_archived_and_empty_dates():
    block = APP.split('# Read-only Mulkiya expiry monitor.', 1)[1].split('# Guest check-out history', 1)[0]
    assert 'COALESCE(archived,0)=0' in block
    assert 'mulkiya_expiry_date IS NOT NULL' in block
    assert "CAST(mulkiya_expiry_date AS TEXT) <> ''" in block

def test_expiry_panel_is_read_only_and_permission_gated():
    assert 'phase19MulkiyaExpirySection' in HTML and 'offlineMulkiyaExpiryRows' in HTML
    section = HTML.split('id="phase19MulkiyaExpirySection"', 1)[1].split('</section>', 1)[0]
    assert '<form' not in section and '<button' not in section
    assert 'canViewMulkiyaExpiry' in JS and 'view_vehicle_records' in JS

def test_expiry_status_is_calculated_safely_from_iso_date_and_text_content():
    block = JS.split('const expiryPanel = $("phase19MulkiyaExpirySection");', 1)[1].split('const archivePermissions', 1)[0]
    assert 'textContent' in block and 'Date.UTC' in block
    assert 'Expires today' in block and 'Expired ' in block
    assert 'innerHTML' not in block

def test_expiry_snapshot_is_saved_in_existing_encrypted_feature_snapshot():
    assert 'mulkiya_expiry_records: Array.isArray(data.mulkiya_expiry_records) ? data.mulkiya_expiry_records : []' in JS
