from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text()
JS = (ROOT / "static/offline-work-v2.js").read_text()
HTML = (ROOT / "static/offline-work-v2.html").read_text()

def test_vehicle_timeline_matches_existing_vehicle_history_permission():
    block = APP.split('def offline_feature_snapshot_api():', 1)[1].split('\n\n@app.route', 1)[0]
    section = block.split('# Vehicle event timeline mirrors', 1)[1].split('# Staff login/logout', 1)[0]
    assert 'has_permission("view_all_vehicles")' in section
    assert 'FROM vehicle_events e' in section and 'JOIN vehicles v' in section
    assert 'ORDER BY e.id DESC LIMIT 500' in section

def test_timeline_does_not_cache_raw_details_or_photos():
    block = APP.split('# Vehicle event timeline mirrors', 1)[1].split('# Staff login/logout', 1)[0]
    assert '"summary": summary' in block
    assert '"photo_bytes"' not in block and '"photo_url"' not in block
    assert 'details' not in block.split('payload["vehicle_event_timeline"].append({',1)[1]

def test_timeline_panel_is_read_only_and_permission_gated():
    assert 'phase13VehicleTimelineSection' in HTML and 'offlineVehicleTimelineRows' in HTML
    section = HTML.split('id="phase13VehicleTimelineSection"',1)[1].split('</section>',1)[0]
    assert '<form' not in section and '<button' not in section
    assert 'canViewVehicleTimeline' in JS and 'view_all_vehicles' in JS

def test_timeline_is_persisted_in_existing_encrypted_snapshot():
    assert 'vehicle_event_timeline: Array.isArray(data.vehicle_event_timeline) ? data.vehicle_event_timeline : []' in JS

def test_timeline_rendering_uses_text_content():
    block = JS.split('const canViewVehicleTimeline',1)[1].split('const finePanel',1)[0]
    assert 'textContent' in block and 'innerHTML' not in block
