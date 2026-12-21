"""V29: Aamir video - header overlap, ghost text, Recently Parked
plate, back bar on dashboard, staff table cut right."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_version_v30_supersedes_v29():
    assert "20261221-v46" in HTML and "20261221-v46" in SW
    assert "20261221-v29" not in HTML and "20261221-v29" not in SW


def test_header_menu_and_bell_own_space_online():
    assert 'class="brand-text"' in APP
    assert ".brand-header .brand-text{flex:1 1 auto;min-width:0}" in APP
    assert ".brand-header{padding:14px 62px 14px 64px" in APP
    assert ".brand-header img{max-width:86px;max-height:44px}" in APP
    assert ".brand-title{font-size:15px;line-height:1.25}" in APP


def test_header_menu_own_space_and_role_full_offline():
    assert 'class="brand-text"' in HTML
    assert "#ipsOfflineBrand .brand-text{flex:1 1 auto;min-width:0}" in HTML
    assert "#ipsOfflineBrand{padding:14px 62px 14px 13px" in HTML
    assert "#ipsOfflineBrand img{max-width:86px;max-height:44px}" in HTML
    for src in (APP, HTML):
        assert ".user-welcome{flex-wrap:nowrap}" in src
        assert "text-overflow:ellipsis;white-space:nowrap" in src
        assert ".role-green{flex:none;white-space:nowrap" in src or \
            ".user-welcome .role-green{flex:none;white-space:nowrap" in src


def test_anti_ghost_flat_phone_layer():
    for src in (APP, HTML):
        assert "backdrop-filter:none!important" in src
        assert "text-shadow:none!important" in src
        assert "contain:layout paint" in src
    assert ".brand-header:after{content:none;display:none}" in APP
    assert ".stat:before,.stat:after{content:none;display:none}" in APP
    assert ".ips-stat-card:before{content:none;display:none}" in HTML
    # Back bar no longer sticky (repaint ghost while scrolling).
    assert ".ips-back-bar{position:static}" in HTML


def test_recently_parked_vehicle_is_plate_number():
    block = APP.split("<h3>Recently Parked Cars</h3>")[1].split("</section>")[0]
    assert "<th>Ticket</th><th>Vehicle</th><th>Emirate</th><th>Received</th>" in block
    assert "<th>Plate Number</th>" not in block
    assert "{{vehicle['plate_number'] or '-'}}" in block
    assert "vehicle_model" not in block and "car_type" not in block
    offline = JS.split("function renderOfflineRecentlyParked")[1].split(
        "\nfunction updateOfflineBell")[0]
    assert '["Ticket", "Vehicle", "Emirate", "Received"]' in offline
    assert "v.plate_number" in offline
    assert "vehicle_model" not in offline and "car_type" not in offline
    assert '"Plate Number"' not in offline


def test_back_bar_never_on_dashboard():
    assert "#ipsV2Page-dashboard .ips-back-bar{display:none!important}" in HTML


def test_staff_table_fits_phone():
    for src in (APP, HTML):
        assert ".ips-staff-report-table{overflow-x:hidden}" in src
        assert "table{width:100%;min-width:0;table-layout:fixed}" in src
    # V29 layer wins over the old 520px side-scroll width (later in file).
    assert HTML.rindex("#workspace .ips-staff-report-table{overflow-x:hidden}") > \
        HTML.rindex("width:520px")
    # V36: professional auth pages also use brand-header before PAGE;
    # scope the dashboard CSS check to the PAGE template itself.
    dash = APP.split('PAGE = """',1)[1].split('<header class="brand-header">')[0]
    assert dash.rindex(".ips-staff-report-table{overflow-x:hidden}") > \
        dash.rindex("width:520px")
