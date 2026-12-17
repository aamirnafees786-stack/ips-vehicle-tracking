from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "static/offline-work-v2.js").read_text()
APP = (ROOT / "app_postgres.py").read_text()


def test_condition_photo_helper_rechecks_permission_at_display_time():
    block = JS.split("async function showCachedConditionPhoto", 1)[1].split(
        "async function showCachedValuablesPhoto", 1
    )[0]
    assert 'permission("view_vehicle_photos")' in block
    assert "Condition photo access is not available." in block


def test_condition_photo_download_requires_valid_persisted_report_id():
    block = JS.split("async function showCachedConditionPhoto", 1)[1].split(
        "async function showCachedValuablesPhoto", 1
    )[0]
    assert "Number.isSafeInteger(reportId)" in block
    assert "reportId <= 0" in block
    assert '"/vehicle_condition_photo/"+encodeURIComponent(reportId)' in block


def test_condition_photo_download_checks_mime_and_five_megabyte_limit():
    block = JS.split("async function showCachedConditionPhoto", 1)[1].split(
        "async function showCachedValuablesPhoto", 1
    )[0]
    assert "blob.size>5*1024*1024" in block
    assert '["image/jpeg","image/png","image/webp"]' in block


def test_cached_condition_photo_data_url_is_validated_before_rendering():
    block = JS.split("async function showCachedConditionPhoto", 1)[1].split(
        "async function showCachedValuablesPhoto", 1
    )[0]
    assert "data:(image\\/(?:jpeg|png|webp));base64," in block
    assert "match[2].length>Math.ceil(5*1024*1024*4/3)+4" in block
    assert block.index("if(!match") < block.index('img.src=report.photo_data_url')


def test_online_condition_photo_route_still_enforces_existing_permission():
    route = APP.split('@app.route("/vehicle_condition_photo/<int:report_id>"', 1)[1].split(
        '@app.route("/vehicle_condition_print', 1
    )[0]
    assert 'has_permission("view_vehicle_photos")' in route
    assert "vehicle_condition_reports" in route
