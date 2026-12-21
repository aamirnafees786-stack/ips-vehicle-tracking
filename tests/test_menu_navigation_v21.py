"""V21: offline menu navigation fix (Aamir video).

Offline valet: menu open, taps DAILY & MONTHLY REPORTS / EXPORT PDF
etc but the section never opens -- menu closes, back to the long
dashboard. Menu panel translucent with background text bleeding
through; bell fixed top-left overlapping content while scrolling;
Vehicle Records action buttons dark text on dark blue unreadable.

Root cause: V20 gave .workspace-top position:relative + z-index:0,
creating a stacking context that trapped the corner menu
(z-index:2000) under the body-level menu backdrop (z-index:1900).
Every menu tap hit the backdrop (menu closes, nothing opens) and
the backdrop dimmed the panel so it looked translucent.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SHELL = (ROOT / "static/offline-work-v2-shell.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_every_menu_target_maps_to_existing_section():
    ids = set(re.findall(r'id="([^"]+)"', HTML))
    targets = set(re.findall(r'jump\("[^"]+",\s*"([^"]+)"', JS))
    targets |= set(re.findall(r'data-jump="([^"]+)"', HTML))
    targets |= set(re.findall(r'actions\.push\(\[[^,]+,\s*"([^"]+)"', JS))
    assert targets, "no menu targets found"
    for target in sorted(targets):
        assert target in ids, f"menu target {target} has no section"
    # The items Aamir tapped in the video must be wired.
    for label, target in (
        ("DAILY &amp; MONTHLY REPORTS", "phase6ReportsSection"),
        ("EXPORT EXCEL", "phase6ReportsSection"),
        ("EXPORT PDF", "phase6ReportsSection"),
        ("VEHICLE SEARCH", "searchSection"),
        ("VEHICLE RECORDS", "offlineVehicleRecords"),
        ("IPS WORKSPACE", "offlineSummary"),
        ("PENDING SYNC", "queueSection"),
    ):
        assert f'jump("{label}", "{target}"' in JS, label
    # Attendance stays an online-only menu item (server login times).
    assert 'jump("ATTENDANCE SHEET", "offlineAttendanceCard"' in JS  # V25 opens attendance card directly


def test_menu_tap_closes_menu_and_activates_only_that_section():
    # Shell capture handler: close menu, unhide target child,
    # activate its page (page isolation), scroll to section top.
    assert 'closest?.("[data-jump]")' in SHELL
    assert "if(menu) menu.open=false;" in SHELL
    assert "child.hidden=false" not in SHELL
    assert 'activate(page.id.replace("ipsV2Page-",""),target);' in SHELL
    # V52 supersedes: focused own page starts at top, no scroll down/up
    assert 'requestAnimationFrame(()=>window.scrollTo(0,0));' in SHELL
    # Page isolation CSS: focused page shows only the target section.
    assert ".ips-v2-page[data-focus]>*:not(.ips-focus-target){display:none!important}" in HTML
    assert ".ips-v2-page{display:none" in HTML
    assert ".ips-v2-page.active{display:block}" in HTML
    # JS menu handler mirrors it (no smooth-scroll fight with activate).
    assert "node.hidden = false;" in JS
    assert 'requestAnimationFrame(() => window.scrollTo(0, 0));' in JS
    assert 'scrollIntoView({ behavior: "smooth"' not in JS


def test_menu_above_backdrop_and_panel_fully_opaque():
    # workspace-top must not trap the menu in a z-index:0 context.
    assert ".workspace-top{z-index:auto}" in HTML
    assert ".ips-corner-menu{z-index:2100}" in HTML
    assert ".ips-menu-backdrop{z-index:1900;background:rgba(16,43,70,.45)}" in HTML
    assert "background:#fff;background-color:#fff;opacity:1" in HTML
    assert "z-index:2100;background:#fff" in HTML


def test_reports_gate_matches_menu_gate():
    # Security Staff: view_staff_reports + view_all_vehicles, no
    # view_reports -- menu showed REPORTS but section stayed hidden.
    assert 'has("view_reports") || (has("view_staff_reports") && has("view_all_vehicles"))' in SHELL


def test_bell_in_header_flow_never_fixed_overlay():
    # V32 (Aamir pictures): bell top-left overlapping the header,
    # exactly like online -- absolute in main, never fixed.
    assert "#ipsOfflineBellRoot{position:fixed" not in HTML
    assert "#ipsOfflineBellRoot{position:absolute;left:16px;top:14px" in HTML
    header = HTML[HTML.index('<header id="ipsOfflineBrand">'):]
    header = header[:header.index("</header>")]
    assert 'id="ipsOfflineBellRoot"' in header
    assert HTML.count('id="ipsOfflineBellRoot"') == 1


def test_record_action_buttons_white_on_gradient_full_width():
    assert "#workspace .section button.ips-record-action," in HTML
    assert "#workspace .section button.ips-deliver-action{" in HTML
    block = HTML[HTML.index("#workspace .section button.ips-record-action,"):]
    block = block[:block.index("}", block.index("cursor:pointer"))]
    assert "width:100%" in block
    assert "color:#fff" in block
    assert "background:linear-gradient(120deg,#173e5c,#28669b)" in block
    # Edit/Payment online-only: white text, not grey-on-dark.
    assert "#workspace .section button.ips-record-online-only{color:#fff" in HTML


def test_v22_cache_version():
    assert "20261221-v53" in HTML
    assert "ips-offline-v2-shell-20261221-v53" in SW
    assert "20261219-same-look-v21" not in HTML
    assert "20261219-same-look-v21" not in SW
