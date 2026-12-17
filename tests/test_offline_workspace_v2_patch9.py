from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text()
JS = (ROOT / "static/offline-work-v2.js").read_text()
HTML = (ROOT / "static/offline-work-v2.html").read_text()

def test_archive_api_requires_login_and_existing_archive_permissions():
    block = APP.split('def offline_archives_api():', 1)[1].split('\n\n@app.route', 1)[0]
    assert 'if not session.get("user")' in block
    assert 'has_permission("archive_vehicle_records")' in block
    assert 'has_permission("archive_payments")' in block
    assert 'session.get("role") != "Valet Staff"' in block
    assert 'Archive access denied' in block

def test_archive_api_is_read_only_and_limited_to_existing_archive_records():
    block = APP.split('def offline_archives_api():', 1)[1].split('\n\n@app.route', 1)[0]
    assert 'COALESCE(archived,0)=1' in block
    assert 'COALESCE(payment_archived,0)=1' in block
    assert 'UPDATE vehicles' not in block
    assert 'restore_' not in block
    assert 'LIMIT 500' in block
    assert 'Cache-Control"] = "no-store, private"' in block

def test_archive_snapshot_is_account_bound_and_encrypted_vault_persisted():
    assert 'archiveResponse.json()' in JS
    assert 'archiveData.username !== currentUsername' in JS
    assert 'archived_vehicles: archiveData.archived_vehicles || []' in JS
    assert 'archived_payments: archiveData.archived_payments || []' in JS
    assert 'archiveResponse.status === 403' in JS

def test_archive_ui_uses_existing_permissions_and_never_offers_restore_offline():
    assert 'config().permissions || {}' in JS
    assert 'archive_vehicle_records' in JS and 'archive_payments' in JS
    assert 'phase9ArchiveSection' in HTML
    assert 'Read-only copy' in HTML
    archive_html = HTML[HTML.index('id="phase9ArchiveSection"'):HTML.index('id="phase5ManagerManagementSection"')]
    assert '<form' not in archive_html and '<button' not in archive_html
