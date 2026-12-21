"""V42 startup splash loop -- superseded by V43 removal.

V41/V42 intercepted slow navigations with a navy Loading splash
that polled and redirected; on Aamir's phone it looped 23-56s and
never reached login, even after clear/uninstall. V43 removes the
interception completely: SW navigations go straight to the
network, no splash page, no polling, no redirect loop. These
tests now pin the removal so the splash cannot creep back.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_version_v42_and_real_emoji():
    assert "20261221-v52" in HTML and "20261221-v52" in SW
    assert "20261221-v42" not in HTML and "20261221-v42" not in SW
    assert "🟢" in APP and "🔴" in APP


def test_no_splash_page_or_deadline():
    assert "IPS_STARTUP_HTML" not in SW
    assert "ipsStartupResponse" not in SW
    assert "setTimeout(go, 5000)" not in SW
    assert "Server is starting" not in SW


def test_no_attempt_count_or_session_storage_loop_guard():
    assert "ips_start_attempts" not in SW
    assert "ips_start_attempts" not in APP
    assert "ips_start_attempts" not in HTML
    assert "sessionStorage" not in SW


def test_navigation_direct_network_no_bypass_param():
    nav = SW.split("V43 simple navigation")[1].split("const isV2Asset")[0]
    assert 'return await fetch(req, { cache: "no-store" });' in nav
    assert "ips_start" not in SW
    assert "AbortController" not in SW
    assert "Promise.race" not in SW


def test_no_polling_in_service_worker():
    assert 'fetch("/api/offline-ping"' not in SW
    assert "window.location.replace" not in SW
    assert "setTimeout" not in SW


def test_offline_fallback_only_on_fetch_failure():
    nav = SW.split("V43 simple navigation")[1].split("const isV2Asset")[0]
    assert nav.index("await fetch(req") < nav.index("} catch (_) {")
    assert nav.index("} catch (_) {") < nav.index('match("/offline-work-v2")')
    assert "caches.match(OFFLINE_PAGE" in nav
