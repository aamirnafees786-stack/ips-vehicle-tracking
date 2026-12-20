from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "static/offline-work-v2.html").read_text()
JS = (ROOT / "static/offline-work-v2.js").read_text()
SHELL = (ROOT / "static/offline-work-v2-shell.js").read_text()
APP = (ROOT / "app_postgres.py").read_text()
SW = (ROOT / "static/service-worker.js").read_text()

RECORD_ROLES = '["admin", "GM", "IPS Area Manager", "Security Staff", "Valet Staff"]'


def _records_block():
    start = JS.index("function renderOfflineVehicleRecords")
    end = JS.index("\nfunction renderCachedVehicleCondition", start)
    return JS[start:end]


def test_vehicle_records_section_at_dashboard_bottom():
    # Section exists with the online heading/id and table host.
    assert 'id="offlineVehicleRecords"' in HTML
    assert '<h3 id="ips-vehicle-records">Vehicle Records</h3>' in HTML
    assert 'id="offlineVehicleRecordRows"' in HTML
    # v8: staff report before search markup; records last on dashboard.
    assert HTML.index('id="offlineStaffReport"') < HTML.index('id="searchSection"')
    assert HTML.index('id="searchResults"') < HTML.index('id="offlineVehicleRecords"')
    assert HTML.index('id="offlineVehicleRecords"') < HTML.index('id="phase6ScannerSection"')
    # Shell moves it onto the dashboard after the search block and the
    # sweep never relocates it to another page.
    assert 'move($("offlineVehicleRecords"),"dashboard")' in SHELL
    assert SHELL.index("pages.vehicles.append(searchBlock)") < \
        SHELL.index('move($("offlineVehicleRecords"),"dashboard")')
    assert 'section.id==="offlineVehicleRecords"' in SHELL


def test_vehicle_records_same_columns_fields_and_pills_as_online():
    block = _records_block()
    for header in ['"Ticket"', '"Vehicle"', '"Received"', '"Received By"',
                   '"Delivery"', '"Vehicle Collected By"',
                   '"Actual Delivered By"', '"Status"', '"Payment Status"',
                   '"Action"']:
        assert header in block
    # Vehicle cell lines mirror the online dashboard cell.
    for field in ["plate_number", "plate_code", "emirate", "car_type",
                  "vehicle_model", "color", "guest_name", "room_number",
                  "guest_contact_country", "guest_contact_number",
                  "key_status", "vehicle_issue", "mulkiya_number",
                  "mulkiya_expiry_date", "parking_location",
                  "received_focal_id", "delivery_staff_name",
                  "delivery_operator_staff_name", "guest_status"]:
        assert field in block
    assert '"WITHOUT TICKET"' in block
    assert "VEHICLE PENDING - GUEST CHECKED OUT" in block
    assert "ips-status-delivered" in block and "ips-status-pending" in block
    assert '"Delivered"' in block and '"Pending"' in block
    # Delivery-type verification block, masked identity only.
    assert "Missing / Forgot Ticket" in block
    assert "delivery_identity_masked" in block
    assert "delivery_identity_number" not in block
    # Online table look: blue header, wide table scrolls like online.
    assert ".ips-vehicle-records-table th{" in HTML
    assert "background:linear-gradient(110deg,#102b46,#28669b)" in HTML
    assert ".ips-vehicle-records-table{overflow-x:auto" in HTML
    assert "min-width:1120px" in HTML
    # v20: phone shows stacked labelled cards, columns never cut.
    assert "min-width:1050px" not in HTML
    assert ".ips-vehicle-records-table td::before{content:attr(data-label)" in HTML
    assert "cell.dataset.label=headers[index]" in JS
    assert ".ips-status-delivered{" in HTML and ".ips-status-pending{" in HTML


def test_vehicle_records_role_and_payment_gating_like_online():
    block = _records_block()
    # Same role list as the online section gate.
    assert f"IPS_VEHICLE_RECORD_ROLES = {RECORD_ROLES}" in JS
    assert "section.hidden = !allowed" in block
    assert 'setHidden("offlineVehicleRecords",' in SHELL
    assert '["admin","GM","IPS Area Manager","Security Staff","Valet Staff"]' in SHELL
    # Payment Status column only for valet staff with edit_payments.
    assert 'role === "Valet Staff" && permission("edit_payments")' in block
    # Admin guest status line only for admin/GM, like online.
    assert 'role === "admin" || role === "GM"' in block


def test_vehicle_records_actions_offline_safe():
    block = _records_block()
    # Deliver jumps to the existing offline delivery flow, operate only.
    assert 'permission("operate")' in block
    assert '$("delivery_vehicle_id").value = v.id' in block
    assert "loadGuestValuablesDelivery(v.id)" in block
    assert "IPSOfflineShell.activateFor" in block
    # History / condition use the cached offline renderers.
    assert 'permission("view_all_vehicles")' in block
    assert "renderCachedVehicleHistory(v, hostEl)" in block
    assert 'permission("view_condition_reports")' in block
    assert "renderCachedVehicleCondition(v, hostEl)" in block
    assert "function renderCachedVehicleCondition" in JS
    # Delivered rows show parked hours like online.
    assert '" hours"' in block
    # Edit/archive are online-only: disabled and marked, never faked.
    assert 'onlineOnlyButton("Edit / Payment")' in block
    assert 'onlineOnlyButton("Archive Vehicle")' in block
    assert 'onlineOnlyButton("Archive Payment")' in block
    assert "button.disabled = true" in block
    assert '" online"' in block
    assert 'permission("archive_vehicle_records") && role !== "Valet Staff"' in block


def test_vehicle_records_empty_state_refresh_and_search():
    block = _records_block()
    assert "No vehicle records saved on this device yet." in block
    assert "No matching vehicle records in the saved offline snapshot." in block
    # Rendered on every dashboard render (unlock + refresh via
    # showVaultStatus) and filtered by Vehicle Search like online q.
    assert "renderOfflineVehicleRecords();" in JS
    assert "renderOfflineVehicleRecords(rawQuery ? matches : null);" in JS
    # Menu item jumps to the records section, not search.
    assert 'jump("VEHICLE RECORDS", "offlineVehicleRecords",' in JS
    assert 'jump("VEHICLE RECORDS", "searchSection"' not in JS


def test_offline_snapshot_carries_vehicle_record_fields_masked():
    start = APP.index('@app.route("/api/offline-vehicles"')
    section = APP[start:APP.index('@app.route("/api/offline-vehicle-details"', start)]
    for field in ["vehicle_model", "guest_contact_country",
                  "guest_contact_country_code", "guest_contact_number",
                  "key_status", "vehicle_issue", "mulkiya_number",
                  "mulkiya_expiry_date", "received_focal_id",
                  "delivery_identity_type", "guest_status"]:
        assert field in section
    # Full delivery identity number never leaves the server; masked only.
    assert 'vehicle.pop("delivery_identity_number", "")' in section
    assert '"delivery_identity_masked"' in section
    assert '"****" + identity_number[-4:]' in section


def test_v7_version_kept_and_safeguards_preserved():
    assert "20261219-same-look-v20" in HTML and "20261219-same-look-v20" in SW
    assert "same-look-v7" not in HTML and "same-look-v7" not in SW
    assert "ips-offline-v2-request-lock" in JS  # patch41
    assert "resetOfflineStorage" in JS  # PIN reset
    assert "enableFingerprintUnlock" in JS  # fingerprint
    assert "🟢 ONLINE" in JS and "🔴 OFFLINE" in JS
