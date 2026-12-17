from pathlib import Path
import re

ROOT = Path(__file__).parent
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_offline_bootstrap_exposes_existing_scanner_and_report_permissions():
    block = APP[APP.index('def offline_bootstrap_api'):APP.index('@app.route("/api/offline-vehicles"')]
    for key in ("use_barcode_scanner", "use_qr_scanner", "use_photo_plate_scanner", "view_reports"):
        assert f'"{key}": has_permission("{key}")' in block


def test_offline_vehicle_details_returns_vehicle_event_timeline():
    block = APP[APP.index('def offline_vehicle_details_api'):APP.index('@app.route("/api/guest-valuables/')]
    assert "FROM vehicle_events" in block
    assert "vehicle_events" in block
    assert "event_type, event_time, staff_name, details, created_by" in block
    assert 'details[str(item["vehicle_id"])]["vehicle_events"].append(item)' in block


def test_vehicle_event_history_remains_permission_scoped():
    block = APP[APP.index('def offline_vehicle_details_api'):APP.index('@app.route("/api/guest-valuables/')]
    assert 'if not has_permission("view_all_vehicles")' in block


def test_offline_workspace_has_barcode_camera_and_manual_fallback():
    assert 'id="phase6ScannerSection"' in HTML
    assert 'id="offlineBarcodeVideo"' in HTML
    assert 'id="offlineBarcodeValue"' in HTML
    assert 'id="startOfflineBarcodeButton"' in HTML
    assert "USB / Bluetooth scanner" in HTML


def test_offline_workspace_has_plate_search_without_claiming_offline_ocr():
    assert 'id="phase6PlateSection"' in HTML
    assert 'id="offlinePlateNumber"' in HTML
    assert "offline mode does not guess plate text" in HTML


def test_offline_reports_are_permission_gated_and_export_csv():
    assert 'id="phase6ReportsSection" hidden' in HTML
    assert 'id="exportOfflineReportButton"' in HTML
    assert 'permission("view_reports")' in JS
    assert "text/csv;charset=utf-8" in JS


def test_vehicle_history_uses_only_cached_vehicle_and_event_data():
    assert "function renderCachedVehicleHistory(vehicle,host)" in JS
    assert "details.vehicle_events" in JS
    assert "View Cached Vehicle History" in JS


def test_barcode_camera_uses_native_detector_and_stops_stream():
    assert 'new BarcodeDetector({formats})' in JS
    assert "getUserMedia" in JS
    assert "function stopOfflineBarcodeScanner()" in JS
    assert "track.stop()" in JS


def test_plate_search_and_reports_event_handlers_are_connected():
    for identifier in ("searchOfflineBarcodeButton", "searchOfflinePlateButton",
                       "runOfflineReportButton", "exportOfflineReportButton"):
        assert f'$("{identifier}")?.addEventListener' in JS


def test_offline_workspace_phase6_sections_are_permission_gated():
    assert 'featurePermission("use_barcode_scanner") && featurePermission("use_qr_scanner")' in JS
    assert 'featurePermission("use_photo_plate_scanner")' in JS
    assert 'featurePermission("view_reports")' in JS


def test_service_worker_cache_version_bumped_for_phase6_assets():
    assert 'ips-pwa-v8-offline-phase7' in SW
    assert '"/static/offline-work.js"' in SW
    assert '"/static/offline-work.html"' in SW


def test_offline_camera_stops_when_leaving_workspace():
    assert 'window.addEventListener("pagehide",stopOfflineBarcodeScanner)' in JS
