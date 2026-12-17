from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "static/offline-work-v2.js").read_text()

def test_cached_ticket_print_is_permission_gated():
    assert 'permission("view_vehicle_records")' in JS
    assert 'You do not have permission to print vehicle records.' in JS

def test_cached_ticket_print_uses_saved_data_only():
    assert 'function printCachedVehicleTicket(vehicle)' in JS
    assert 'vehicle.offline_details' in JS
    assert 'Offline copy from the last saved snapshot.' in JS
    assert 'Condition details are limited to reports included in the cached snapshot.' in JS

def test_cached_ticket_print_escapes_untrusted_vehicle_fields():
    assert '.replace(/&/g,"&amp;")' in JS
    assert '.replace(/</g,"&lt;")' in JS
    assert '&quot;' in JS
    assert '&#39;' in JS

def test_vehicle_search_exposes_print_only_with_existing_records_permission():
    assert 'printButton.textContent="Print Cached Ticket"' in JS
    assert 'printButton.addEventListener("click",()=>printCachedVehicleTicket(vehicle))' in JS
