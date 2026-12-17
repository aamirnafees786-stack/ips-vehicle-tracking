from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text()
JS = (ROOT / "static/offline-work-v2.js").read_text()
HTML = (ROOT / "static/offline-work-v2.html").read_text()


def test_vehicle_search_modes_match_online_vehicle_search_categories():
    assert 'option value="plate"' in HTML
    assert 'option value="barcode"' in HTML
    assert 'option value="name"' in HTML
    assert 'option value="room"' in HTML
    block = JS.split("function searchVehicles()", 1)[1].split("function normalizedSearchValue", 1)[0]
    assert 'mode === "plate"' in block
    assert 'mode === "barcode"' in block
    assert 'mode === "name"' in block
    assert 'mode === "room"' in block


def test_vehicle_search_uses_normalized_matching_and_existing_encrypted_vehicle_cache():
    block = JS.split("function searchVehicles()", 1)[1].split("function normalizedSearchValue", 1)[0]
    assert 'normalizedSearchValue(rawQuery)' in block
    assert 'const vehicles = vaultData.vehicles || []' in block
    assert 'renderVehicles(visible)' in block


def test_vehicle_search_exposes_only_operational_fields_in_result_card():
    block = JS.split("function renderVehicles(list)", 1)[1].split("function searchVehicles()", 1)[0]
    for field in ("received_time", "received_staff_name", "delivery_time", "delivery_staff_name", "parking_location"):
        assert f'vehicle.{field}' in block
    assert "vehicle.payment_reference" not in block


def test_vehicle_search_mode_change_is_live_and_keeps_existing_search_button():
    assert '$("searchButton").addEventListener("click",searchVehicles)' in JS
    assert '$("searchMode")?.addEventListener("change",searchVehicles)' in JS


def test_online_vehicle_search_permission_and_routes_are_not_modified():
    assert '@app.route("/vehicle_search", methods=["GET"])' in APP
    assert 'if not has_permission("view_all_vehicles"):' in APP
    assert 'if mode in ("name", "room", "barcode", "plate") and term:' in APP
