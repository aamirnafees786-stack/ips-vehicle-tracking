from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
REQ = (ROOT / "requirements.txt").read_text(encoding="utf-8")


def test_version_v26_everywhere():
    assert "20261221-v33" in HTML and "20261221-v33" in SW
    assert "20261221-v25" not in HTML and "20261221-v25" not in SW


def test_menu_offline_extras_grouped_at_bottom():
    online = JS.index('jump("IPS WORKSPACE"')
    group = JS.index("OFFLINE WORKSPACE</div>")
    extras = JS.index('jump("RECEIVE VEHICLE"')
    lock = JS.index("menuLockBtn")
    assert online < group < extras < lock
    assert 'jump("DASHBOARD", "offlineSummary"' not in JS
    assert ".ips-menu-group" in HTML


def test_search_no_contradictory_message():
    assert "matches.slice(0, 30)" in JS
    assert '"No matching saved vehicles."' not in JS
    assert 'visible.length + " of " + matches.length' in JS


def test_quick_links_online_card_look():
    assert "#offlineQuickLinksSection .ips-quick-links button.secondary" in HTML
    assert "linear-gradient(145deg,#fff,#f5f9fc)" in HTML


def test_reports_monthly_compact_table():
    assert ".ips-report-tablewrap table{display:table;width:760px" in HTML
    assert ".ips-report-tablewrap td::before{content:none!important" in HTML


def test_account_services_and_mark_read_compact():
    assert "These need internet. Everything else here works offline" in HTML
    assert "ips-mark-read" in JS and "button.ips-mark-read" in HTML


def test_online_fixes_and_fingerprint_kept():
    assert "reportlab" in REQ
    assert "fingerprintUnlockButton" in HTML
    assert "ENABLE FINGERPRINT UNLOCK" in JS
    assert "🟢" in APP and "🔴" in APP
