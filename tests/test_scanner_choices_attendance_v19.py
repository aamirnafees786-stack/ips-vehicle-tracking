"""V19: scanner choices + Attendance Sheet.

Scanner: Aamir offline valet scan ke baad VEHICLE SEARCH results aa jata
tha, stuck ho jata tha. Ye options delivery ke liye hain, next vehicle
add karne par nahi. Scan ke baad online /scan jaisi choices: ADD NEW
VEHICLE / DELIVERY VEHICLE / SEARCH VEHICLE, default focus ADD NEW,
kabhi auto search-results nahi, back button hamesha.

Attendance: paper Attendance Sheet (purple, IN/OUT/OT/Sign per staff per
date, Overtime, Pending off, Operations Manager Signature) app mein,
Reports/PDF area mein, monthly + print/PDF. Login = IN, logout = OUT
automatic. Edit with audit note. Shifts 1st 08-20, 2nd 12-00, 3rd 20-08.
Reliever cover entry focal ID ke saath.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static" / "offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static" / "offline-work-v2.js").read_text(encoding="utf-8")
SW = (ROOT / "static" / "service-worker.js").read_text(encoding="utf-8")


def test_scan_shows_choices_never_auto_search():
    assert "function showScannerChoices" in JS
    assert 'id="scanChoiceCard"' in HTML
    for label in ("ADD NEW VEHICLE", "DELIVERY VEHICLE", "SEARCH VEHICLE"):
        assert label in HTML, label
    # Camera + Enter show choices, not receiving/search directly.
    assert 'showScannerChoices($("offlineBarcodeValue").value)' in JS
    # Enter key shows choices (manual ADD NEW button stays direct).
    assert 'if(e.key==="Enter") { e.preventDefault(); showScannerChoices' in JS
    # Default focus ADD NEW.
    assert '$("scanAddNewButton")' in JS and "b.focus()" in JS
    # Existing ticket: note + delivery option, add-new still available.
    assert "Ye ticket pehle se saved hai" in JS
    assert "function openDeliveryFromScan" in JS
    # Never stuck: back button from search/results.
    assert 'id="backToScannerButton"' in HTML
    assert "Back to Scanner / Dashboard" in HTML


def test_attendance_tables_and_auto_login_logout():
    assert "CREATE TABLE IF NOT EXISTS staff_attendance (" in APP
    assert "CREATE TABLE IF NOT EXISTS staff_attendance_shifts" in APP
    assert "uq_staff_attendance_staff_date_shift" in APP
    assert "def record_attendance_event" in APP
    # Hooked into login/logout lifecycle, same transaction.
    assert "record_attendance_event(con, username, role, event_type)" in APP
    assert "'auto-login'" in APP and "'auto-logout'" in APP
    # Shifts exactly as Aamir specified.
    assert '"1": ("1st Shift", 8, 20)' in APP
    assert '"2": ("2nd Shift", 12, 24)' in APP
    assert '"3": ("3rd Shift", 20, 32)' in APP
    assert "def attendance_ot_minutes" in APP
    assert "def attendance_work_date" in APP


def test_attendance_sheet_page_edit_shift_reliever():
    assert '@app.route("/attendance_sheet")' in APP
    assert '@app.route("/attendance_sheet/edit", methods=["POST"])' in APP
    assert '@app.route("/attendance_sheet/shift", methods=["POST"])' in APP
    assert '@app.route("/attendance_sheet/reliever", methods=["POST"])' in APP
    # Photo layout: purple header, IN/OUT/OT/Sign, totals, signature.
    assert "background:#4b1d7a" in APP
    assert "<th>IN</th><th>OUT</th><th>OT</th><th>Sign</th>" in APP
    assert "Operations Manager Signature" in APP
    assert "Pending off" in APP and "Overtime" in APP
    assert "PRINT / SAVE PDF" in APP and "size:landscape" in APP
    # Edit requires audit note + audit log; reliever shows focal ID.
    assert "Audit note" in APP
    assert '"attendance_edit"' in APP
    assert '"attendance_reliever_cover"' in APP
    assert '"R-" + str(e["focal_id"]' in APP
    assert "RELIEVER" in APP
    # Menu in Reports/PDF area + offline online-only note.
    assert '<a href="/attendance_sheet">ATTENDANCE SHEET</a>' in APP
    assert 'jump("ATTENDANCE SHEET", "phase6ReportsSection", staffReport)' in JS
    assert 'href="/attendance_sheet"' in HTML


def test_v19_cache_and_badges():
    assert "20261221-final-v24" in HTML
    assert "20261221-final-v24" in SW
    assert "same-look-v18" not in HTML
    assert "same-look-v18" not in SW
    assert "🟢" in APP and "🔴" in APP
