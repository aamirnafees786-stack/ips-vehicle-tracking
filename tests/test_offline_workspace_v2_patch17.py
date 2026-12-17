from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "static/offline-work-v2.js").read_text()
APP = (ROOT / "app_postgres.py").read_text()


def test_cached_condition_reports_render_damage_diagram_in_vehicle_history():
    block = JS.split("function renderCachedVehicleHistory", 1)[1].split("function reportVehiclesForDate", 1)[0]
    assert "renderConditionDamageDiagram(report,host)" in block
    assert "report.damage_marks" in block


def test_condition_diagram_uses_safe_svg_dom_apis_not_html_injection():
    block = JS.split("function renderConditionDamageDiagram", 1)[1].split("function renderCachedVehicleHistory", 1)[0]
    assert 'document.createElementNS(svgNS,"svg")' in block
    assert 'document.createElementNS(svgNS,"circle")' in block
    assert "innerHTML" not in block
    assert "textContent" not in block or "innerHTML" not in block


def test_condition_diagram_bounds_damage_marks_and_limits_count():
    block = JS.split("function renderConditionDamageDiagram", 1)[1].split("function renderCachedVehicleHistory", 1)[0]
    assert "slice(0,100)" in block
    assert "Number.isFinite(x)" in block and "Number.isFinite(y)" in block
    assert "x<0||x>600||y<0||y>300" in block


def test_condition_diagram_uses_only_known_mark_colours():
    block = JS.split("function renderConditionDamageDiagram", 1)[1].split("function renderCachedVehicleHistory", 1)[0]
    assert 'red:"#d21f3c",blue:"#28669b",green:"#1d9b63"' in block
    assert '||"#d21f3c"' in block


def test_existing_online_condition_report_route_and_permissions_remain_unchanged():
    assert '@app.route("/vehicle_condition/<int:vehicle_id>", methods=["GET", "POST"])' in APP
    route = APP.split('@app.route("/vehicle_condition/<int:vehicle_id>", methods=["GET", "POST"])', 1)[1].split('@app.route("/vehicle_condition_photo', 1)[0]
    assert 'has_permission("view_condition_reports")' in route
    assert 'vehicle_condition_reports' in route
