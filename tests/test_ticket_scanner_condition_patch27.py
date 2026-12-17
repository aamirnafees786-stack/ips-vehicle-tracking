"""Patch 27 regression tests for ticket printing, scanners and condition reports."""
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


def test_online_ticket_print_requires_session_and_existing_vehicle_view_permission():
    block = function_source("print_vehicle_ticket")
    assert block.index('if not session.get("user")') < block.index("con = database()")
    assert block.index('if not has_permission("view_vehicle_records")') < block.index("con = database()")
    assert 'FROM vehicle_condition_reports WHERE vehicle_id=?' in block
    assert "return render_template_string(page" in block


def test_offline_cached_ticket_print_rechecks_permission_and_warns_snapshot_is_stale():
    start = JS.index("function printCachedVehicleTicket(vehicle)")
    end = JS.index("function renderVehicles(list)", start)
    block = JS[start:end]
    assert '!permission("view_vehicle_records")' in block
    assert "Offline copy from the last saved snapshot" in block
    assert "Verify current server status when online" in block
    assert "window.open" in block


def test_offline_ticket_print_button_is_hidden_without_vehicle_view_permission():
    start = JS.index("function renderVehicles(list)")
    end = JS.index("function ", start + 10)
    block = JS[start:end]
    assert 'if (permission("view_vehicle_records"))' in block
    assert 'printButton.textContent="Print Cached Ticket"' in block


def test_barcode_scanner_page_and_lookup_require_both_scanner_permissions():
    for name in ("scan", "scan_lookup"):
        block = function_source(name)
        assert 'if not session.get("user")' in block
        assert 'has_permission("use_barcode_scanner") and has_permission("use_qr_scanner")' in block
        assert 'return "Access denied. Barcode / QR scanner permission required.", 403' in block


def test_barcode_lookup_requires_vehicle_view_scope_before_returning_vehicle():
    block = function_source("scan_lookup")
    assert 'if not has_permission("view_all_vehicles")' in block
    assert 'return "Access denied. You cannot view this vehicle.", 403' in block


def test_online_plate_scanner_requires_photo_scanner_permission_and_scopes_results():
    block = function_source("plate_scanner")
    assert 'if not has_permission("use_photo_plate_scanner")' in block
    assert 'if not has_permission("view_all_vehicles")' in block
    assert 'scope_sql = " AND 1=0"' in block


def test_offline_plate_snapshot_requires_both_existing_permissions():
    block = function_source("offline_feature_snapshot_api")
    gate = 'if has_permission("use_photo_plate_scanner") and has_permission("view_all_vehicles"):'
    assert gate in block
    section = block[block.index(gate):]
    assert 'payload["plate_scanner_vehicles"]' in section
    assert 'SELECT id, ticket_number, plate_number, plate_code, emirate,' in section
    assert "LIMIT 500" in section


def test_offline_camera_scanner_checks_both_permissions_and_stops_camera_on_pagehide():
    start = JS.index("async function startOfflineBarcodeScanner()")
    end = JS.index("function stopOfflineBarcodeScanner()", start)
    block = JS[start:end]
    assert '!permission("use_barcode_scanner") || !permission("use_qr_scanner")' in block
    assert '"BarcodeDetector" in window' in block
    assert 'navigator.mediaDevices.getUserMedia' in block
    pagehide = JS[JS.index('window.addEventListener("pagehide"'):JS.index('window.addEventListener("focus"')]
    assert 'stopOfflineBarcodeScanner()' in pagehide
    assert 'clearUnlockedWorkspace(' in pagehide


def test_offline_plate_scanner_discloses_live_ocr_and_search_are_online_only():
    assert "Camera-based plate recognition and live server search require an online connection." in HTML
    assert "Automatic photo OCR requires the online Smart Number Plate Scanner" in HTML
    assert "offline mode does not guess plate text" in HTML


def test_condition_report_post_uses_defined_stage_for_default_mark_colour():
    block = function_source("vehicle_condition")
    assert 'stage = request.form.get("report_stage", "").strip()' in block
    assert '"red" if stage == "receiving" else "blue"' in block
    assert "report_stage == \"receiving\"" not in block
    loaded_report_stage = [n for n in ast.walk(ast.parse(block))
                           if isinstance(n, ast.Name) and n.id == "report_stage" and isinstance(n.ctx, ast.Load)]
    assert not loaded_report_stage


def test_condition_report_post_keeps_stage_specific_permissions_validation_and_audit():
    block = function_source("vehicle_condition")
    assert 'if stage not in ("receiving", "delivery")' in block
    assert '"receive_vehicle" if stage == "receiving" else "deliver_vehicle"' in block
    assert "len(reason) < 3" in block
    assert "0 <= x <= 600 and 0 <= y <= 300" in block
    assert "5 * 1024 * 1024" in block
    assert '"vehicle_condition_report_created"' in block
    assert "con.commit()" in block


def test_condition_report_photo_access_remains_separately_authorized():
    block = function_source("vehicle_condition_photo")
    assert 'has_permission("view_vehicle_photos")' in block
    assert 'Cache-Control": "private, no-store"' in block
    assert 'X-Content-Type-Options' in block


def test_condition_reports_remain_embedded_in_existing_receiving_delivery_sync_operations():
    sync = function_source("offline_sync_api")
    assert '"receiving"' in sync and '"delivery"' in sync
    assert 'data.get("condition_report")' in sync
    assert 'persist_condition_report(con, vehicle["id"], "receiving"' in sync
    assert 'persist_condition_report(con, vehicle_id, "delivery"' in sync
    for unsupported in ("condition_report_create", "condition_photo_upload", "ticket_print"):
        assert unsupported not in sync
        assert f'addQueue("{unsupported}"' not in JS


def test_patch27_does_not_expand_permissions_or_add_sync_operations():
    assert "ROLE_PERMISSION_DEFAULTS" not in function_source("vehicle_condition")
    sync = function_source("offline_sync_api")
    allowlist_start = sync.index("if operation_type not in (")
    allowlist_end = sync.index("):", allowlist_start)
    allowlist = sync[allowlist_start:allowlist_end]
    for unsupported in ("ticket_print", "plate_ocr", "condition_report_create", "condition_photo_upload"):
        assert unsupported not in allowlist
