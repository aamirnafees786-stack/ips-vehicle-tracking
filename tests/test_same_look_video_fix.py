"""Video-review fix: offline workspace must look like the online app.

Only the ONLINE/OFFLINE badge changes. No old shell header, tab bar,
shared Download/Sync block, duplicate titles or snapshot text on top.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SHELL = (ROOT / "static/offline-work-v2-shell.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_no_old_shell_header_nav_or_shared_block():
    for stale in ("ipsV2Header", "ipsV2Nav", "ipsV2Status",
                  "ipsV2Role", "ipsV2Connection"):
        assert stale not in SHELL, stale
    # Page switching still works via corner menu / shell API.
    assert "window.IPSOfflineShell={activate,activateFor,lockMenuScroll,unlockMenuScroll}" in SHELL
    assert "data-jump" in SHELL and "ipsV2Page-" in SHELL
    assert 'id="menuRefreshBtn"' in HTML and 'id="menuSyncBtn"' in HTML


def test_workspace_top_comes_before_pages_and_message_is_compact():
    assert 'top.after(host)' in SHELL
    assert 'top.after(message)' in SHELL
    assert "workspace.prepend(host)" not in SHELL
    assert 'class="status ips-message-compact" hidden' in HTML
    assert "target.hidden = false" in JS  # feedback still becomes visible


def test_lock_screen_has_single_badge_and_no_duplicate_title():
    assert "IPS Secure Offline Workspace" not in HTML
    assert HTML.count('id="ipsConnectionBadge"') == 1
    assert 'id="connection" class="status" hidden' in HTML
    assert "#connection,#refreshButton,#syncButton" in HTML
    assert 'id="refreshButton" class="secondary" hidden' in HTML
    assert 'id="syncButton" hidden' in HTML


def test_dashboard_matches_online_cards_and_headings():
    assert "<span>Total Received Cars</span>" in HTML
    assert "<span>Total Received</span>" not in HTML
    assert ".ips-stat-cards{grid-template-columns:1fr 1fr}" in HTML
    assert 'class="ips-stat-card ips-pending-card" hidden' in HTML
    assert 'id="offlinePending"' in HTML  # ID kept, card hidden
    assert "<h4>Staff-wise Vehicle Report</h4>" in HTML
    assert "Saved Snapshot" not in HTML
    assert "Parking Monitoring Snapshot" not in HTML
    summary = HTML.split('id="offlineSummary"', 1)[1].split("</section>", 1)[0]
    assert "<h3>Dashboard</h3>" not in summary
    assert 'id="offlineScope" hidden' in HTML
    assert 'id="vehicleCount" class="account-line" hidden' in HTML
    assert 'id="lastUpdate" class="account-line" hidden' in HTML


def test_parking_monitoring_lives_in_operations_not_dashboard():
    assert 'offlineParkingMonitoring:"operations"' in SHELL
    assert "<h3>Long Parking Monitoring</h3>" in HTML
    assert 'jump("PARKING MONITORING", "parkingManualOfflineSection"' in JS


def test_clock_matches_online_format():
    assert 'new Intl.DateTimeFormat("en-AE"' in JS
    assert "hour12: true" in JS
    assert "hour12: false" not in JS
    assert 'weekday: "long"' in JS and 'month: "long"' in JS


def test_secure_lock_and_badge_behavior_preserved():
    assert 'window.dispatchEvent(new CustomEvent("ips-offline-v2-request-lock"))' in JS
    assert 'window.addEventListener("ips-offline-v2-request-lock"' in JS
    assert "clearUnlockedWorkspace" in JS
    assert "🟢 ONLINE" in JS and "🔴 OFFLINE" in JS


def test_cache_and_asset_versions_bumped_together():
    assert "ips-offline-v2-shell-20261219-same-look-v23" in SW
    assert "offline-work-v2.js?v=20261219-same-look-v23" in HTML
    assert "offline-work-v2-shell.js?v=20261219-same-look-v23" in HTML
    assert "v=20261219-same-look-v23" in SW
    assert "20261219-all-phases" not in HTML
    assert "20261219-all-phases" not in SW
