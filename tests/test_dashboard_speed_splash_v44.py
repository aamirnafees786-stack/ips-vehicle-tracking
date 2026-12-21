"""V44: Back to Dashboard splash loop + dashboard slow.
Root: heartbeat only on dashboard -> >10s on Approvals made
ips_last_seen stale -> auth guard gap>10000 logout/splash cycle.
Dashboard rendered ALL vehicles, staff_report 3 subqueries/staff,
verify DB every request, next-ticket loop queries.
"""
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
APP=(ROOT/"app_postgres.py").read_text(encoding="utf-8")
HTML=(ROOT/"static/offline-work-v2.html").read_text(encoding="utf-8")
SW=(ROOT/"static/service-worker.js").read_text(encoding="utf-8")

def test_version_v44_emoji():
    assert "20261221-v50" in HTML and "20261221-v50" in SW
    assert "20261221-v43" not in HTML and "20261221-v43" not in SW
    assert "🟢" in APP and "🔴" in APP

def test_internal_navigation_never_auth_blocked():
    head=APP[APP.index('id="ips-auth-head-guard"'):APP.index("</head>",APP.index('id="ips-auth-head-guard"'))]
    assert "internalNav" in head and "document.referrer" in head
    assert "if (gap > 10000)" not in head
    assert "if (wasClosed && !tabSession)" in head
    assert "if (!tabSession) { goLogin(); return; }" in head  # reopen still login
    assert "if (remember) return;" in head

def test_heartbeat_every_authenticated_page():
    assert "heartbeat on EVERY authenticated page" in APP
    assert 'localStorage.setItem("ips_last_seen_v1", String(Date.now()))' in APP
    assert "setInterval(stampSeen, 5000)" in APP

def test_slow_server_online_never_bounces_offline():
    assert "if (IPS_LOGGED_IN && !inGrace() && !navigator.onLine && failures >= 1" in APP
    assert "(failures >= 2 || (failures >= 1 && !navigator.onLine))" not in APP

def test_dashboard_vehicles_limited_stats_all():
    assert '" ORDER BY id DESC LIMIT 200"' in APP
    assert "LIMIT 200" in APP
    # stats still count all rows
    assert "SELECT COUNT(*) AS total" in APP

def test_staff_report_single_aggregate():
    assert "GROUP BY received_staff_id" in APP
    assert "GROUP BY delivery_operator_staff_id" in APP
    assert "(SELECT COUNT(*) FROM vehicles v" not in APP

def test_verify_cached_60s_and_next_ticket_one_query():
    assert 'session.get("_verified_at"' in APP and "< 60" in APP
    assert "MAX(CAST(ticket_number AS BIGINT))" in APP
    assert "to_regclass('public.short_time_waiting')" not in APP

def test_processing_overlay_max_8s_and_splash_2s():
    assert APP.count("},8000);}")>=2 or "8000" in APP
    assert "setTimeout(function(){hide(true);},2000)" in APP
    assert "ips-v44-contain" in APP
