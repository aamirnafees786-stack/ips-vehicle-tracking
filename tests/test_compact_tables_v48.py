"""V48: Long Parking & Vehicle Observation tables like Vehicle Records.

Aamir video: tables below the Long Parking & Vehicle Observation page
were squeezed letter-by-letter (Age/Ticket/Plate/Room unreadable) -
Verified Receiving, Wrong Parking, Manual Without Ticket, Alert
History, Saved Observations. Fix: compact one row, nowrap headings,
horizontal side scroll, sticky first column, plate dropdown details
row, Resolve full word - online and offline.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_version_v48_emoji():
    assert "20261221-v53" in HTML and "20261221-v53" in SW
    assert "🟢 ONLINE" in APP and "🔴 OFFLINE" in APP


def test_v48_compact_layer_online():
    assert 'id="ips-v48-compact"' in APP
    assert "table.ips-compact-table" in APP
    assert "white-space:nowrap!important" in APP
    assert "overflow-x:auto" in APP
    assert "position:sticky;left:0" in APP  # sticky first column
    assert "ips-detail-toggle" in APP and "ips-detail-row" in APP
    assert "ips-v48-detail-toggle" in APP
    # passkey page keeps previous look, no compact layer there
    layer = APP.split("ips-v48-compact")[0].rsplit("if (", 1)[-1]
    assert "/security/passkeys" in layer


def test_online_parking_tables_compact():
    for title in ("Long Parking — 7 / 15 Days",
                  "Verified Receiving — Without Ticket",
                  "Wrong Parking / Wrong-Unknown Vehicle Observations",
                  "Manual Without Ticket Observations",
                  "Alert History",
                  "Saved Vehicle Observations"):
        assert title in APP
    # every one of the six tables is compact with a scroll hint
    assert APP.count("ips-compact-table") >= 6
    assert APP.count("ips-scroll-hint") >= 6
    assert APP.count("ips-detail-toggle") >= 6
    # wide fixed widths so columns never squeeze letter-by-letter
    for width in ("width:1080px;min-width:1080px", "width:840px;min-width:840px",
                  "width:1050px;min-width:1050px", "width:760px;min-width:760px",
                  "width:1220px;min-width:1220px"):
        assert width in APP
    # headings stay whole words
    for heading in ("<th>Age</th>", "<th>Ticket</th>", "<th>Plate</th>",
                    "<th>Room / Guest</th>", "<th>Receiving Staff</th>",
                    "<th>Alert</th>", "<th>Action</th>"):
        assert heading in APP


def test_online_resolve_full_word_and_forms_unchanged():
    assert ">Resolve</button>" in APP
    assert "Resolve — Vehicle Removed" in APP
    assert "ips-resolve-btn" in APP
    # resolve form action/fields unchanged
    assert "/resolve_parking_observation/{{o['id']}}" in APP
    assert "/resolve_parking_observation/{{r['id']}}" in APP
    assert "name=resolution_note" in APP
    assert "name='resolution_note'" in APP


def test_offline_compact_tables():
    assert "table.ips-compact-table" in HTML
    assert "position:sticky;left:0" in HTML
    assert HTML.count("ips-scroll-hint") >= 3
    assert "function ipsCompactTable" in JS
    assert "function ipsPlateToggle" in JS
    assert "function ipsResolveWrap" in JS
    # long parking, manual observations, vehicle observations
    assert JS.count("ipsCompactTable([") >= 3
    assert '"Age","Ticket","Plate","Room / Guest"' in JS
    assert '"Plate","Room / Guest / Contact","Location / Notes"' in JS
    assert '"Observed","Type / Status","Vehicle","Location / Notes"' in JS
    assert '"Resolve — Vehicle Removed"' in JS
    assert '"Resolve"' in JS
    # resolve queue behaviour unchanged
    assert 'addQueue("parking_observation_resolve"' in JS


def test_no_squeezed_card_joins_left():
    # old offline card text-joins for these lists are gone
    assert '"Ticket: "+(v.ticket_number' not in JS
