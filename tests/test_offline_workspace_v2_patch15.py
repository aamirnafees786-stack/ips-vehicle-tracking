from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text()
JS = (ROOT / "static/offline-work-v2.js").read_text()
HTML = (ROOT / "static/offline-work-v2.html").read_text()


def test_plate_scanner_snapshot_requires_both_existing_permissions():
    block = APP.split('def offline_feature_snapshot_api():', 1)[1].split('\n\n@app.route', 1)[0]
    section = block.split('# Offline plate lookup mirrors', 1)[1].split('# Vehicle event timeline mirrors', 1)[0]
    assert 'has_permission("use_photo_plate_scanner")' in section
    assert 'has_permission("view_all_vehicles")' in section
    assert 'FROM vehicles ORDER BY id DESC LIMIT 500' in section


def test_plate_scanner_snapshot_contains_only_display_fields():
    block = APP.split('# Offline plate lookup mirrors', 1)[1].split('# Vehicle event timeline mirrors', 1)[0]
    for field in ('ticket_number', 'plate_number', 'plate_code', 'emirate', 'car_type',
                  'vehicle_model', 'guest_name', 'room_number', 'received_time', 'delivery_time'):
        assert field in block
    assert 'SELECT *' not in block


def test_offline_plate_search_panel_is_permission_gated_and_read_only():
    assert 'phase15PlateScannerSection' in HTML
    section = HTML.split('id="phase15PlateScannerSection"', 1)[1].split('</section>', 1)[0]
    assert 'offlinePlateSearchInput' in section and 'offlinePlateScannerRows' in section
    assert '<form' not in section and '<button' not in section
    assert 'platePermissions.use_photo_plate_scanner && platePermissions.view_all_vehicles' in JS


def test_plate_scanner_snapshot_is_saved_in_encrypted_feature_snapshot():
    assert 'plate_scanner_vehicles: Array.isArray(data.plate_scanner_vehicles) ? data.plate_scanner_vehicles : []' in JS


def test_plate_search_uses_safe_text_rendering_and_limits_results():
    block = JS.split('const platePanel = $("phase15PlateScannerSection")', 1)[1].split('const timelinePanel', 1)[0]
    assert 'textContent' in block and 'innerHTML' not in block
    assert 'rows.slice(0, 50)' in block
    assert 'normalizedSearchValue' in block
