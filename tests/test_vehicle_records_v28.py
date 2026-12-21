"""V28: Aamir exact Vehicle Records columns (online + offline).

Ticket => Vehicle (only plate number, other details dropdown) =>
Received => Received By => Delivery => Vehicle Collected By =>
Actual Delivered By => Status => Payment Status => Action (dropdown).
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")

COLUMNS = ["Ticket", "Vehicle", "Received", "Received By", "Delivery",
           "Vehicle Collected By", "Actual Delivered By", "Status",
           "Payment Status", "Action"]


def test_version_v28():
    assert "20261221-v40" in HTML and "20261221-v40" in SW
    assert "20261221-v27" not in HTML and "20261221-v27" not in SW


def test_exact_columns_online():
    head = APP.split('<h3 id="ips-vehicle-records">')[1].split("</thead>")[0]
    order = [head.index(f"<th>{c}</th>") for c in COLUMNS]
    assert order == sorted(order)
    assert head.count("<th>") == 10
    assert "<th>Plate Number</th>" not in head
    assert "<th>Details</th>" not in head


def test_exact_columns_offline():
    headers = JS.split("const headers = [")[1].split("];")[0]
    order = [headers.index(f'"{c}"') for c in COLUMNS]
    assert order == sorted(order)
    assert '"Plate Number"' not in headers and '"Details"' not in headers


def test_vehicle_cell_plate_only_details_dropdown_online():
    block = APP.split('<h3 id="ips-vehicle-records">')[1].split("</section>")[0]
    # Vehicle cell: plate number only, as the details dropdown toggle.
    assert "ipsToggleRecordRow(this,'ips-record-detail-row')" in block
    assert "{{v['plate_number']}} &#9662;" in block
    # Car/colour/plate code live only in the expand row.
    main_row = block.split('class="ips-record-detail-row"')[0]
    assert "car_type" not in main_row and "plate_code" not in main_row
    assert "<b>Vehicle:</b> {{v['car_type']}}" in block
    assert "<b>Plate Code:</b>" in block
    assert 'colspan="10"' in block


def test_vehicle_cell_plate_only_details_dropdown_offline():
    block = JS.split("function renderOfflineVehicleRecords")[1].split(
        "\nfunction renderCachedVehicleCondition")[0]
    assert 'makeToggle(plateLabel, detailRow, "ips-details-toggle")' in block
    assert '["Vehicle",' in block and '["Plate Code", dash(v.plate_code)]' in block
    # No separate plate/code text cell in the main row.
    assert '[v.plate_number, v.plate_code].filter(Boolean).join(" ")' not in block


def test_action_dropdown_online_and_offline():
    block = APP.split('<h3 id="ips-vehicle-records">')[1].split("</section>")[0]
    assert "ipsToggleRecordRow(this,'ips-record-action-row')" in block
    assert ">Action &#9662;</button>" in block
    assert 'class="ips-record-action-row" hidden' in block
    # Deliver lives in the action expand row, not the main row.
    assert block.index('class="ips-record-action-row"') < block.index("Deliver Vehicle")
    offline = JS.split("function renderOfflineVehicleRecords")[1].split(
        "\nfunction renderCachedVehicleCondition")[0]
    assert 'makeToggle("Action", actionRow, "ips-action-toggle")' in offline
    assert 'actionRow.className = "ips-record-action-row"' in offline
    assert "actionRow.hidden = true" in offline
    assert "tbody.append(actionRow)" in offline
    for src in (APP, HTML):
        assert ".ips-action-toggle" in src
        assert "ips-record-action-row" in src


def test_compact_one_row_right_scroll_sticky_ticket():
    for src in (APP, HTML):
        flat = src.replace("#workspace ", "")
        assert "table.ips-records-one-row{width:1290px" in flat
        assert "height:42px" in src and "white-space:nowrap" in src
        assert "position:sticky" in src
        assert "overflow-x:auto" in src
