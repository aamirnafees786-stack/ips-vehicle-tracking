"""All-phases same-look tests: Phase 2/3 sections, online-only states."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SHELL = (ROOT / "static/offline-work-v2-shell.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_phase2_sections_use_online_names():
    for heading in ("Payment Status", "Guest Check-Out", "Short-Time Waiting",
                    "Parking Monitoring", "Vehicle Observation"):
        assert f"<h3>{heading}</h3>" in HTML or f"<h3" in HTML and heading in HTML
    for label in ("Save Payment", "Save Guest Check-Out", "Save Waiting Entry",
                  "Save Vehicle Observation"):
        assert label in HTML
    # Valuables + condition live inside Receive/Deliver, like online.
    assert "valuables" in HTML.lower() and "condition" in HTML.lower()


def test_phase3_sections_use_online_names():
    for heading in ("Barcode / QR Scanner", "Smart Number Plate Scanner",
                    "Reports", "Notifications", "Approvals",
                    "Staff Management", "Manager Management", "Pending Sync",
                    "Staff Documents", "Staff Activity", "Audit History",
                    "Guest Check-Out History", "Vehicle History",
                    "Vehicle Fine Check", "Mulkiya Documents",
                    "Mulkiya Expiry Monitor"):
        assert heading in HTML, heading
    assert "Export Daily Vehicle Report CSV" in HTML
    assert "Print / Save Report as PDF" in HTML


def test_no_numbered_or_offline_suffixed_headings_remain():
    for stale in ("— Offline</h3>", "Offline Snapshot</h3>", "Offline Reports",
                  "Save Payment Update Locally", "Queue Offline"):
        assert stale not in HTML, stale
        assert stale not in JS, stale


def test_every_feature_section_is_placed_in_a_shell_page():
    for section_id in ("phase6ScannerSection", "phase6PlateSection",
                       "phase6ReportsSection", "phase15PlateScannerSection",
                       "phase13VehicleTimelineSection", "phase12FineCheckSection",
                       "phase12MulkiyaSection", "phase19MulkiyaExpirySection",
                       "phase9ArchiveSection", "paymentUpdateSection",
                       "shortWaitingOfflineSection", "parkingManualOfflineSection",
                       "vehicleObservationOfflineSection",
                       "phase14GuestCheckoutHistorySection",
                       "phase5NotificationsSection", "phase5ApprovalsSection",
                       "phase5StaffManagementSection", "phase7StaffDocumentsSection",
                       "phase10StaffActivitySection", "phase11AuditHistorySection",
                       "phase5ManagerManagementSection",
                       "onlineOnlyBoundariesSection"):
        assert section_id in SHELL, section_id
        assert f'id="{section_id}"' in HTML, section_id
    assert "pageBySectionId" in SHELL


def test_corner_menu_covers_all_phases_and_switches_page():
    for label in ("PAYMENT STATUS", "GUEST CHECK-OUT", "SHORT-TIME WAITING",
                  "VEHICLE OBSERVATION", "NOTIFICATIONS", "APPROVALS",
                  "STAFF MANAGEMENT", "MANAGER MANAGEMENT",
                  "ACCOUNT &amp; ONLINE SERVICES", "PENDING SYNC"):
        assert label in JS, label
    assert "data-jump" in SHELL and "ipsV2Page-" in SHELL
    assert "window.IPSOfflineShell" in SHELL


def test_online_only_services_visible_but_marked_and_disabled_offline():
    assert 'id="onlineOnlyState"' in HTML
    assert "Available when online" in HTML
    for route in ("/security/passkeys", "/account_approvals", "/admin_accounts",
                  "/archived_vehicles", "/archived_payments", "/plate_scanner"):
        assert f'data-online-only href="{route}"' in HTML, route
    assert "updateOnlineOnly" in SHELL
    assert 'aria-disabled' in SHELL
    assert "available when online" in SHELL.lower()


def test_all_phases_cache_and_asset_versions_bumped_together():
    assert "ips-offline-v2-shell-20261219-same-look-v10" in SW
    assert "offline-work-v2.js?v=20261219-same-look-v10" in HTML
    assert "offline-work-v2-shell.js?v=20261219-same-look-v10" in HTML
    assert "v=20261219-same-look-v10" in SW
