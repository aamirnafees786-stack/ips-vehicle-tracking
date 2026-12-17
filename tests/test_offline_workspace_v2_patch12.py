from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text()
JS = (ROOT / "static/offline-work-v2.js").read_text()
HTML = (ROOT / "static/offline-work-v2.html").read_text()


def test_fine_check_snapshot_uses_existing_permission_and_read_only_fields():
    block = APP.split('def offline_feature_snapshot_api():', 1)[1].split('\\n\\n@app.route', 1)[0]
    section = block.split('# Read-only vehicle fine-check history.', 1)[1].split('# Mulkiya snapshot', 1)[0]
    assert 'has_permission("police_fine_check")' in section
    assert 'FROM vehicle_fine_checks f' in section
    assert 'JOIN vehicles v' in section
    assert 'LIMIT 200' in section
    assert 'document_bytes' not in section


def test_mulkiya_snapshot_is_metadata_only_and_matches_listing_permission():
    block = APP.split('def offline_feature_snapshot_api():', 1)[1].split('\\n\\n@app.route', 1)[0]
    section = block.split('# Mulkiya snapshot contains metadata only', 1)[1].split('# Staff login/logout', 1)[0]
    assert 'has_permission("view_vehicle_records") or is_gm()' in section
    assert 'vehicle_mulkiya_documents' in section
    assert 'document_bytes' not in section
    assert 'mulkiya_document_download_allowed' in section
    assert 'has_permission("view_vehicle_photos") or is_gm()' in section


def test_patch12_panels_are_read_only_and_permission_gated():
    assert 'phase12FineCheckSection' in HTML and 'offlineFineCheckRows' in HTML
    assert 'phase12MulkiyaSection' in HTML and 'offlineMulkiyaRows' in HTML
    for section_id in ('phase12FineCheckSection', 'phase12MulkiyaSection'):
        section = HTML.split(f'id="{section_id}"', 1)[1].split('</section>', 1)[0]
        assert '<form' not in section and '<button' not in section
    assert 'canViewFineChecks' in JS and 'police_fine_check' in JS
    assert 'canViewMulkiya' in JS and 'view_vehicle_records' in JS


def test_patch12_data_is_saved_in_existing_encrypted_snapshot():
    assert 'vehicle_fine_checks: Array.isArray(data.vehicle_fine_checks) ? data.vehicle_fine_checks : []' in JS
    assert 'mulkiya_documents: Array.isArray(data.mulkiya_documents) ? data.mulkiya_documents : []' in JS
    assert 'mulkiya_document_download_allowed: !!data.mulkiya_document_download_allowed' in JS


def test_patch12_rendering_uses_text_content_for_untrusted_database_values():
    fine_block = JS.split('const finePanel = $("phase12FineCheckSection");', 1)[1].split('const archivePermissions', 1)[0]
    assert 'textContent' in fine_block
    assert 'innerHTML' not in fine_block
