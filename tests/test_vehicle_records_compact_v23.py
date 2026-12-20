from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "static/offline-work-v2.html").read_text()
JS = (ROOT / "static/offline-work-v2.js").read_text()
SW = (ROOT / "static/service-worker.js").read_text()

V23 = HTML.split("V23 Vehicle Records compact table")[1]


def test_phone_records_compact_table_right_scroll_not_stacked():
    # Horizontally scrollable card, wide online table inside.
    assert "#workspace .ips-vehicle-records-table{overflow-x:auto" in V23
    assert "width:1120px;min-width:1120px" in V23
    assert "-webkit-overflow-scrolling:touch" in V23
    assert "overscroll-behavior-x:contain" in V23
    # Real table rows/cells again, header visible, no stacked labels.
    assert "#workspace .ips-vehicle-records-table thead{display:table-header-group}" in V23
    assert "#workspace .ips-vehicle-records-table tr{display:table-row" in V23
    assert "#workspace .ips-vehicle-records-table td::before{content:none" in V23
    # Compact row height so the dashboard is online-like length again.
    assert "padding:8px 9px;font-size:12px;line-height:1.45" in V23


def test_ticket_column_sticky_and_scroll_hint():
    assert "#workspace .ips-vehicle-records-table td:first-child{position:sticky" in V23
    assert "left:0;z-index:2" in V23
    assert 'class="ips-records-scroll-hint">← scroll →</p>' in HTML
    assert HTML.count("ips-records-scroll-hint") >= 3  # CSS + 2 hints
    assert ".ips-records-scroll-hint{display:none}" in HTML
    assert ".ips-records-scroll-hint{display:block" in V23


def test_action_buttons_compact_white_text():
    assert "#workspace .section button.ips-record-action," in V23
    assert "min-height:34px" in V23
    assert "font-size:12px;color:#fff" in V23
    # Online-only actions still disabled/marked, never faked.
    assert 'onlineOnlyButton("Edit / Payment")' in JS


def test_recently_parked_same_compact_right_scroll():
    assert "#workspace .ips-recently-parked-table{overflow-x:auto" in V23
    assert "width:560px;min-width:560px" in V23
    assert "#workspace .ips-recently-parked-table td:first-child{position:sticky" in V23


def test_desktop_unchanged_and_v23_cache():
    # Desktop wide online table rules still present outside phone query.
    assert ".ips-vehicle-records-table{overflow-x:auto" in HTML
    assert ".ips-vehicle-records-table table{width:100%;min-width:1120px" in HTML
    assert "20261219-same-look-v23" in HTML
    assert "ips-offline-v2-shell-20261219-same-look-v23" in SW
    assert "same-look-v22" not in HTML and "same-look-v22" not in SW
    assert "🟢 ONLINE" in JS and "🔴 OFFLINE" in JS
    assert "\\uD83D" not in HTML and "\\uD83D" not in JS
