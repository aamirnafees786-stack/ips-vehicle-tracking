"""V12: auto-return online even when pending sync fails; faster switch;
VEHICLE SEARCH in offline menu; observation sync constraint auto-migration."""
from pathlib import Path
import re

ROOT = Path(__file__).parent.parent
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_version_v12():
    assert "20261221-v41" in HTML
    assert "ips-offline-v2-shell-20261221-v41" in SW


def test_auto_return_even_if_sync_fails():
    # Queue branch: failed sync + offline period -> schedule return to '/'
    block = JS[JS.index("Cap the sync attempt at 5s"):]
    block = block[:block.index("ipsClearPendingNotice();")]
    assert "Promise.race" in block and "5000" in block
    assert "if (ipsWasOffline)" in block
    assert "scheduleAutoReturnOnline" in block
    assert "Pending sync:" in block
    # scheduleAutoReturnOnline really navigates to original online dashboard
    assert 'window.location.replace("/?ips_online=1")' in JS


def test_pending_notice_badge_banner_tap():
    assert "ips_pending_sync_notice_v1" in JS
    assert "ips_pending_sync_notice_v1" in APP
    assert "ipsPendingSyncBanner" in APP
    assert "Pending work could not sync:" in APP
    assert "/offline-work-v2?pending=1" in APP
    assert 'get("pending")==="1"' in JS and "openPendingSync()" in JS


def test_faster_switch():
    assert "window.setInterval(recoverWhenOnline, 1000);" in JS
    assert "}, 150);" in JS  # V25 faster redirect after confirm


def test_vehicle_search_menu_admin_and_order():
    menu = JS[JS.index("buildOfflineCornerMenu"):]
    search = menu.index('jump("VEHICLE SEARCH"')
    records = menu.index('jump("VEHICLE RECORDS"')
    assert search < records
    assert '["admin", "GM"].includes(role)' in menu[search:records]
    # menu scrolled to end: last items exist after VEHICLE SEARCH
    for label in ["PENDING SYNC", "DOWNLOAD / REFRESH DATA",
                  "SYNC PENDING OPERATIONS", "BACK TO ONLINE IPS", "LOCK"]:
        assert menu.index(label) > search


def test_operation_constraint_auto_migration():
    assert "DROP CONSTRAINT IF EXISTS offline_sync_operations_operation_type_check" in APP
    assert "ADD CONSTRAINT offline_sync_operations_operation_type_check" in APP
    # setup allowlist matches sync API allowlist
    setup = APP[APP.index("Auto-migrate the operation-type CHECK"):]
    setup_ops = re.findall(r"'([a-z_]+)'", setup[:setup.index('""")')])
    api = re.search(r'if operation_type not in \((.*?)\):\s*\n\s*return jsonify', APP, re.S)
    api_ops = re.findall(r'"([a-z_]+)"', api.group(1))
    assert setup_ops == api_ops
    assert "vehicle_observation_create" in setup_ops


def test_observation_insert_payload_valid():
    # Valid observation: plate required, extension insert columns/values align
    assert 'return save_conflict("Vehicle plate number is required.")' in APP
    assert "police_reported, police_report_reference" in APP
    assert "not is_wrong_unknown" in APP  # V39: police flag is a parameter
