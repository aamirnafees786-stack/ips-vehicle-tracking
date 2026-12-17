from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text()
JS = (ROOT / "static/offline-work-v2.js").read_text()
HTML = (ROOT / "static/offline-work-v2.html").read_text()


def test_checkout_snapshot_uses_existing_history_scope():
    block = APP.split('def offline_feature_snapshot_api():', 1)[1].split('\n\n@app.route', 1)[0]
    section = block.split('# Guest check-out history mirrors', 1)[1].split('# Vehicle event timeline mirrors', 1)[0]
    assert '_feature_table_exists(con, "hotel_guest_checkouts")' in section
    assert 'FROM hotel_guest_checkouts h' in section
    assert 'LEFT JOIN vehicles v ON v.guest_checkout_id = h.id' in section
    assert 'if session.get("role") == "staff"' in section
    assert 'WHERE h.checkout_by = ?' in section
    assert 'ORDER BY h.id DESC LIMIT 500' in section


def test_checkout_snapshot_contains_online_history_summary_fields():
    block = APP.split('# Guest check-out history mirrors', 1)[1].split('# Vehicle event timeline mirrors', 1)[0]
    for field in ('guest_name', 'room_number', 'checkout_time', 'checkout_staff_name',
                  'checkout_by', 'remarks', 'vehicle_count', 'pending_count'):
        assert field in block


def test_checkout_history_panel_is_read_only():
    assert 'phase14GuestCheckoutHistorySection' in HTML
    section = HTML.split('id="phase14GuestCheckoutHistorySection"', 1)[1].split('</section>', 1)[0]
    assert '<form' not in section and '<button' not in section
    assert 'offlineGuestCheckoutHistoryRows' in section


def test_checkout_history_is_persisted_in_encrypted_feature_snapshot():
    assert 'guest_checkout_history: Array.isArray(data.guest_checkout_history) ? data.guest_checkout_history : []' in JS


def test_checkout_history_rendering_uses_text_content():
    block = JS.split('const checkoutHistoryPanel', 1)[1].split('const canViewVehicleTimeline', 1)[0]
    assert 'textContent' in block and 'innerHTML' not in block
