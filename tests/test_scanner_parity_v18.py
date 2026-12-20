"""V18: offline scanner page = online /scan professional premium look.

Aamir: offline barcode scanner option/page original jaisa nahi tha,
colour/font colour matching nahi, simple old application look de raha
tha -- professional hona chahiye. The offline barcode + smart plate
scanner sections now reuse the online scanner design tokens (navy
#102b46/#173e5c, blue #28669b, green #328342, red #d9433b, Arial,
gradient buttons, rounded cards, soft 3D shadows, dashed camera
frame) and the online labels. No function change: same element IDs,
same JS handlers, scan still opens Vehicle Receiving (v17).
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static" / "offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static" / "offline-work-v2.js").read_text(encoding="utf-8")
SW = (ROOT / "static" / "service-worker.js").read_text(encoding="utf-8")


def _section(section_id, next_id):
    start = HTML.index(f'id="{section_id}"')
    end = HTML.index(f'id="{next_id}"', start)
    return HTML[start:end]


def test_online_scanner_design_tokens_present_offline():
    # The tokens really are the online /scan premium design...
    for token in ("IPS CENTRAL SCANNER PREMIUM DESIGN V1",
                  "linear-gradient(120deg,#102b46,#173e5c 58%,#28669b)",
                  "linear-gradient(120deg,#246b37,#328342)",
                  "linear-gradient(120deg,#b83232,#d9433b)",
                  "border:2px dashed #a9bfd0",
                  "box-shadow:0 16px 42px rgba(16,43,70,.10)"):
        assert token in APP, token
    # ...and the offline scanner sections reuse them.
    for token in ("V18 scanner parity",
                  "linear-gradient(120deg,#102b46,#173e5c 58%,#28669b)",
                  "linear-gradient(120deg,#246b37,#328342)",
                  "linear-gradient(120deg,#b83232,#d9433b)",
                  "linear-gradient(120deg,#173e5c,#28669b)",
                  "border:2px dashed #a9bfd0",
                  "box-shadow:0 16px 42px rgba(16,43,70,.10)",
                  "border-bottom:4px solid #328342",
                  "border-left:5px solid #328342",
                  "border-radius:19px",
                  "text-transform:uppercase"):
        assert token in HTML, token


def test_offline_barcode_scanner_matches_online_labels_and_order():
    sec = _section("phase6ScannerSection", "phase6PlateSection")
    for label in ("Central Barcode Scanner",
                  "INTEGRATED PARKING SERVICES · UAE",
                  "Scan the ticket using a USB/Bluetooth scanner or enter "
                  "the number manually.",
                  "Scan Ticket or enter Number Plate",
                  "Mobile Camera Scanner",
                  "START CAMERA SCANNER",
                  "STOP CAMERA",
                  "Open Vehicle Receiving",
                  "Search Vehicles"):
        assert label in sec, label
    # Online order: manual entry + choices first, camera scanner below.
    assert sec.index('id="offlineBarcodeValue"') < sec.index(
        'id="receiveOfflineBarcodeButton"')
    assert sec.index('id="receiveOfflineBarcodeButton"') < sec.index(
        "Mobile Camera Scanner")
    assert sec.index('id="startOfflineBarcodeButton"') < sec.index(
        'id="offlineBarcodeReader"')
    # Camera preview sits in the dashed online-style reader frame.
    assert 'class="ips-scanner-reader" id="offlineBarcodeReader"' in sec
    assert sec.index('id="offlineBarcodeReader"') < sec.index(
        'id="offlineBarcodeVideo"')


def test_offline_plate_scanner_matches_online_labels():
    sec = _section("phase6PlateSection", "phase6ReportsSection")
    for label in ("SMART NUMBER PLATE SCANNER",
                  "Camera OCR • Gallery Upload • Manual Search",
                  "Verify Plate &amp; Search",
                  "Example: A, B, 1",
                  "Example: 12345",
                  "SEARCH COMPLETE VEHICLE HISTORY",
                  # Offline honesty note stays: OCR itself needs online.
                  "Automatic photo OCR requires the online Smart Number "
                  "Plate Scanner"):
        assert label in sec, label
    # Online field order: plate code before plate number.
    assert sec.index('id="offlinePlateCode"') < sec.index(
        'id="offlinePlateNumber"')


def test_scanner_function_unchanged_and_v18_cache():
    # Same IDs/handlers as before: scan still opens Vehicle Receiving.
    for element_id in ("offlineBarcodeVideo", "offlineBarcodeValue",
                       "startOfflineBarcodeButton", "stopOfflineBarcodeButton",
                       "receiveOfflineBarcodeButton",
                       "searchOfflineBarcodeButton", "offlineBarcodeStatus",
                       "offlinePlateNumber", "offlinePlateCode",
                       "searchOfflinePlateButton"):
        assert f'id="{element_id}"' in HTML, element_id
    assert "function openReceivingFromScan" in JS
    assert 'openReceivingFromScan($("offlineBarcodeValue").value)' in JS
    assert "20261219-same-look-v18" in HTML
    assert "20261219-same-look-v18" in SW
    assert "same-look-v17" not in HTML
    assert "same-look-v17" not in SW
