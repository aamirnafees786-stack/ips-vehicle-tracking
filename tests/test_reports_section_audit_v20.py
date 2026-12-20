"""V20: Reports/PDF professional parity + full offline section audit.

Aamir video: Reports page (DAILY & MONTHLY REPORTS / EXPORT PDF next
page) normal old application look -- plain text snapshot paragraph,
plain table overflowing phone width, plain blue ATTENDANCE SHEET
link, grey export buttons. "pdf ka next page bhi normal old
application wala hai, professional original jaisa hona chahiye."
Vehicle Records table also cut columns on phone; header/welcome/
clock overlap glitch while scrolling. Amendment: har new feature
open karne par koi na koi masla hota hai -- audit EVERY offline
section for old-look plain text/tables overflow/plain links/grey
buttons and apply professional IPS card/button/table-fit styling
consistently.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")

# Every offline menu section Aamir can open. Parity test lists them
# all so a new/renamed section cannot silently ship old-look.
SECTIONS = {
    "dashboard": "offlineSummary",
    "vehicle records": "offlineVehicleRecords",
    "scanner": "phase6ScannerSection",
    "plate scanner": "phase6PlateSection",
    "reports": "phase6ReportsSection",
    "receiving": "receiveSection",
    "delivery": "deliverySection",
    "payment": "paymentUpdateSection",
    "guest checkout": "guestCheckoutSection",
    "waiting": "shortWaitingOfflineSection",
    "parking monitoring": "parkingManualOfflineSection",
    "vehicle observation": "vehicleObservationOfflineSection",
    "notifications": "phase5NotificationsSection",
    "approvals": "phase5ApprovalsSection",
    "staff management": "phase5StaffManagementSection",
    "staff documents": "phase7StaffDocumentsSection",
    "staff activity": "phase10StaffActivitySection",
    "audit history": "phase11AuditHistorySection",
    "guest checkout history": "phase14GuestCheckoutHistorySection",
    "plate search": "phase15PlateScannerSection",
    "vehicle history": "phase13VehicleTimelineSection",
    "fine check": "phase12FineCheckSection",
    "mulkiya": "phase12MulkiyaSection",
    "mulkiya expiry": "phase19MulkiyaExpirySection",
    "archived": "phase9ArchiveSection",
    "online services": "onlineOnlyBoundariesSection",
    "manager management": "phase5ManagerManagementSection",
    "pending sync": "queueSection",
}


def _reports_section():
    start = HTML.index('id="phase6ReportsSection"')
    return HTML[start:HTML.index("</section>", start)]


def test_every_offline_section_exists_and_gets_professional_layer():
    for name, element_id in SECTIONS.items():
        assert f'id="{element_id}"' in HTML, name
    # One professional layer covers every section: card, green-left
    # heading, professional inputs, gradient buttons, navy tables,
    # card result rows, button-style links -- no old plain look.
    for token in (
        "#workspace .section{background:linear-gradient(145deg,#fff,#fbfdff)",
        "#workspace .section>h3{",
        "border-left:5px solid #328342",
        "#workspace .section input,#workspace .section select,",
        "#workspace .section button{min-height:46px",
        "background:linear-gradient(120deg,#173e5c,#28669b)",
        "#workspace .section th{",
        "background:linear-gradient(110deg,#102b46,#28669b)",
        "#workspace .vehicle{",
        "border-left:5px solid #28669b",
        "#workspace .section a:not(.ips-record-action){display:inline-flex",
        "#workspace .section ul{",
    ):
        assert token in HTML, token
    # No grey old-application buttons anywhere in the workspace.
    assert "#workspace button.secondary{background:linear-gradient(120deg,#28669b,#328342)}" in HTML
    assert "#526579,#6b7f93" not in HTML.split("V20 full-section")[1]


def test_reports_page_matches_online_premium_design():
    section = _reports_section()
    # Navy brand header + online title, daily/monthly cards.
    assert "ips-reports-brand" in section
    assert "Daily &amp; Monthly Vehicle Reports" in section
    assert "INTEGRATED PARKING SERVICES · UAE" in section
    assert section.count('class="ips-report-card"') == 2
    assert "<h4>Daily Report</h4>" in section
    assert "<h4>Monthly Report</h4>" in section
    # Attendance is a proper purple card button, not a plain blue link.
    assert 'class="ips-attendance-card" href="/attendance_sheet"' in section
    assert "<b>ATTENDANCE SHEET</b>" in section
    assert "<p><a data-online-only" not in section
    # Export buttons professional gradients, never grey secondary.
    assert 'class="secondary" id="exportOfflineReportButton"' not in section
    assert 'class="secondary" id="printOfflineReportButton"' not in section
    assert "#workspace #printOfflineReportButton{grid-column:1/-1" in HTML
    assert "linear-gradient(120deg,#b83232,#d9433b)" in HTML
    assert "#workspace #exportOfflineReportButton," in HTML
    assert "linear-gradient(120deg,#246b37,#328342)" in HTML
    # Online design tokens present offline.
    for token in ("#102b46", "#173e5c", "#28669b", "#328342",
                  ".ips-report-stat b{display:block;font-size:29px"):
        assert token in HTML, token
    assert "IPS REPORTS PREMIUM DESIGN V1" in APP


def test_reports_results_stat_cards_not_plain_paragraph():
    start = JS.index("function renderPhase6Reports()")
    block = JS[start:JS.index("\nfunction csvSafeCell", start)]
    # Stat cards daily + monthly, like online Received/Delivered/Pending.
    assert 'statCard("Daily Report — "+date' in block
    assert 'statCard("Monthly Report — "+month' in block
    assert '"ips-report-stats"' in block and '"ips-report-stat"' in block
    assert '["Received",received],["Delivered",delivered],["Pending",pending]' in block
    # Old plain-text snapshot paragraph is gone.
    assert 'lines.join(" | ")' not in block
    assert "Vehicles pending at end of selected date" not in block
    # Freshness note is a styled notice; monthly table in fitted card
    # wrap with data-labels + status pills, scroll hint inside card.
    assert '"ips-report-freshness"' in block
    assert '"ips-report-tablewrap"' in block
    assert "td.dataset.label=headers[index]" in block
    assert "ips-status-pill" in block
    assert "ips-report-scroll-hint" in block
    # Phone: monthly details stacked, no cut columns / page overflow.
    assert ".ips-report-tablewrap td::before{content:attr(data-label)" in HTML
    assert ".ips-report-tablewrap{overflow-x:hidden" in HTML


def test_print_pdf_page_professional_navy():
    start = JS.index("function printOfflineReport()")
    block = JS[start:JS.index("\nlet offlineBarcodeStream", start)]
    assert "linear-gradient(120deg,#102b46,#173e5c 58%,#28669b)" in block
    assert 'class=\\"stats\\"' in block and 'class=\\"stat\\"' in block
    assert "Daily Report — " in block and "Monthly Report — " in block
    assert "border-bottom:4px solid #328342" in block
    # Old plain pipe-separated totals + grey table header are gone.
    assert "Received: \"+" not in block
    assert "th{background:#e8eef4}" not in block


def test_vehicle_records_and_tables_fit_phone():
    # Desktop keeps wide online table; phone stacked labelled cards.
    assert "min-width:1120px" in HTML
    assert "min-width:1050px" not in HTML
    assert ".ips-vehicle-records-table thead{display:none}" in HTML
    assert ".ips-vehicle-records-table td::before{content:attr(data-label)" in HTML
    assert "cell.dataset.label=headers[index]" in JS
    # Recently parked + staff tables fit phone width too.
    assert ".ips-recently-parked-table table{min-width:0;table-layout:fixed}" in HTML
    assert ".ips-staff-report-table table{min-width:0;width:100%;table-layout:fixed}" in HTML


def test_header_welcome_clock_no_overlap_while_scrolling():
    # Bell no longer fixed over welcome/clock during scroll.
    assert "#ipsOfflineBellRoot{position:absolute;left:16px;top:14px" in HTML
    v20 = HTML.split("V20 full-section")[1]
    assert "#ipsOfflineBellRoot{position:fixed" not in v20
    assert ".user-welcome{position:relative;z-index:0;clear:both" in HTML
    assert ".ips-dubai-clock{position:relative;z-index:0;clear:both}" in HTML
    assert "#ipsOfflineBrand{position:relative;z-index:1;padding-left:76px}" in HTML


def test_v20_cache_version():
    assert "20261219-same-look-v20" in HTML
    assert "ips-offline-v2-shell-20261219-same-look-v20" in SW
    assert "same-look-v19" not in HTML and "same-look-v19" not in SW
    # Real emoji badge preserved, no surrogate escapes.
    assert "🔴 OFFLINE" in HTML
    assert "\\uD83D" not in HTML and "\\uD83D" not in JS
