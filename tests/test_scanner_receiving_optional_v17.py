"""V17: scanner opens Vehicle Receiving; required fields up, optional down.

Aamir: (1) offline barcode/QR scan ke baad Vehicle Receiving form nahi
aata tha -- scan ke baad form khule, ticket bhara hua. (2) Receiving ke
zaroori fields upar. (3) Baaki sab optional section mein, fill karo ya
na karo zaroori nahi -- optional empty save/sync block na kare.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static" / "offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static" / "offline-work-v2.js").read_text(encoding="utf-8")
SW = (ROOT / "static" / "service-worker.js").read_text(encoding="utf-8")

REQUIRED_IDS = [
    "received_ticket_type", "ticket_number", "plate_number", "plate_code",
    "emirate", "emirate_arabic", "plate_category", "car_type", "color",
    "shift", "guest_type", "received_staff_id", "valuables_declaration",
    "receive_condition_label", "offlineReceiveDamageColor",
]
OPTIONAL_IDS = [
    "guest_name", "room_number", "guest_contact_country",
    "guest_contact_country_code", "guest_contact_number", "vehicle_model",
    "mulkiya_number", "mulkiya_expiry_date", "key_status", "vehicle_issue",
    "vehicle_issue_details", "parking_location", "payment_amount",
    "payment_method", "payment_reference", "payment_status",
    "receive_condition_remarks", "receive_condition_photo", "remarks",
]


def _receiving_section():
    start = HTML.index('id="ips-vehicle-receiving"')
    end = HTML.index('id="receiveButton"', start)
    return HTML[start:end]


def test_required_fields_first_optional_section_after():
    sec = _receiving_section()
    assert "Required Details" in sec
    assert 'id="receiveOptionalDetails"' in sec
    assert "Optional Details" in sec
    optional_at = sec.index('id="receiveOptionalDetails"')
    for field_id in REQUIRED_IDS:
        assert sec.index(f'id="{field_id}"') < optional_at, field_id
    for field_id in OPTIONAL_IDS:
        assert sec.index(f'id="{field_id}"') > optional_at, field_id
    # Required controls are marked required; optional ones are not.
    for field_id in ["ticket_number", "plate_number", "emirate", "car_type"]:
        tag_at = sec.index(f'id="{field_id}"')
        assert "required" in sec[tag_at:tag_at + 80], field_id


def test_optional_empty_never_blocks_save_or_sync():
    # Room Guest without room number saves offline and syncs.
    assert "Room number is required for a Room Guest" not in JS
    assert "Room number is required for a Room Guest" not in APP
    # Server sync defaults optional empties/None instead of 'None' strings.
    assert 'room_number = str(data.get("room_number") or "").strip()' in APP
    assert 'payment_status = str(data.get("payment_status") or "unpaid")' in APP
    assert 'str(data.get("shift") or "Morning")' in APP
    # Existing minimum validation stays: ticket (with ticket), plate,
    # emirate, car brand; valuables declaration required when permitted.
    assert 'showMessage("Plate number, Emirate, and Car Brand are required.")' in JS
    assert 'showMessage("Please enter the ticket number.")' in JS
    assert "Guest Valuables declaration is optional" in JS


def test_scanner_opens_receiving_with_ticket_prefilled():
    assert "function openReceivingFromScan" in JS
    assert '$("ticket_number").value=value' in JS
    assert '$("received_ticket_type").value="with_ticket"' in JS
    assert '$("plate_number").value=plateMatch.plate_number' in JS
    assert "plate.focus()" in JS
    assert "IPSOfflineShell.activateFor(target)" in JS
    # Camera scan success opens receiving, not snapshot search.
    assert 'openReceivingFromScan($("offlineBarcodeValue").value)' in JS
    assert "showScannerChoices" in JS
    # Manual / USB scanner value can open receiving too; search kept.
    assert 'id="receiveOfflineBarcodeButton"' in HTML
    assert "ADD NEW VEHICLE" in HTML
    assert 'id="searchOfflineBarcodeButton"' in HTML
    # V19: scan shows choices first, never auto-jumps to search results.
    assert "function showScannerChoices" in JS
    assert 'searchCachedValue(value); return; }' not in JS


def test_v17_cache_version():
    assert "20261221-final-v24" in HTML
    assert "20261221-final-v24" in SW
    assert "20261219-same-look-v18" not in HTML
    assert "20261219-same-look-v18" not in SW
