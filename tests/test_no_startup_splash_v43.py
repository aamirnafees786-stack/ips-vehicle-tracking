"""V43 urgent simple: remove startup splash interception completely.

Chrome video: Loading / "Server is starting" splash loops 23s,
never login, even after clear/uninstall. The V41/V42 interception
itself is the problem. V43: SW navigations network-first directly
(browser loading until the real server page arrives), no splash
page, no polling, no redirect loop. Cached offline PIN shell only
when the network fetch fails (offline) or explicit IPS Workspace.
In-page splash (max 2s) and circular tap spinner are kept.
Playwright slow-server check: login reached, exactly 1 navigation.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")
MANIFEST = json.loads((ROOT / "static/manifest.webmanifest").read_text())


def test_version_v43_and_real_emoji():
    assert "20261221-v50" in HTML and "20261221-v50" in SW
    assert "20261221-v42" not in HTML and "20261221-v42" not in SW
    assert 'const V2_CACHE_NAME = "ips-offline-v2-shell-20261221-v50"' in SW
    assert "🟢" in APP and "🔴" in APP


def test_no_startup_splash_anywhere():
    for src in (SW, APP, HTML):
        assert "IPS_STARTUP" not in src
        assert "ipsStartup" not in src
        assert "Server is starting" not in src
        assert "ips_start" not in src
    # No polling / timers / redirects inside the service worker.
    assert 'fetch("/api/offline-ping"' not in SW
    assert "setTimeout" not in SW
    assert "Promise.race" not in SW
    assert "AbortController" not in SW
    assert "window.location" not in SW


def test_navigation_network_first_directly():
    nav = SW.split("V43 simple navigation")[1].split("const isV2Asset")[0]
    # One direct network fetch, returned as-is (login, dashboard or
    # the server's own error page -- never an intercepted splash).
    assert nav.count("await fetch(req") == 1
    assert 'return await fetch(req, { cache: "no-store" });' in nav
    assert "502" not in nav and "503,504" not in nav.replace(" ", "")


def test_offline_shell_only_when_fetch_fails():
    nav = SW.split("V43 simple navigation")[1].split("const isV2Asset")[0]
    assert nav.index("await fetch(req") < nav.index("} catch (_) {")
    assert nav.index("} catch (_) {") < nav.index('match("/offline-work-v2")')
    assert "caches.match(OFFLINE_PAGE" in nav
    # Explicit IPS Workspace navigation stays cache-first PIN shell.
    assert 'url.pathname === "/offline-work-v2"' in SW
    assert "Cache-first: the sanitized shell paints instantly" in SW


def test_in_page_splash_max_2s_and_spinner_tap_kept():
    # Online in-page splash hard-hides within 2s.
    assert "setTimeout(function(){hide(true);},2000)" in APP
    assert 'id="ipsSplash"' in APP
    # Offline in-page splash hides at 900ms, hard 2s, removed.
    assert "setTimeout(h,900);setTimeout(h,2000);" in HTML
    # Circular daira tap spinner + Processing overlay kept.
    assert ".ips-spinner{" in APP
    assert "ips-tap-processing" in APP
    assert "ipsProcessingOverlay" in APP


def test_manifest_start_url_online_root():
    assert MANIFEST["start_url"] == "/"
    assert MANIFEST["scope"] == "/"
    assert MANIFEST["background_color"] == "#102b46"
    assert MANIFEST["theme_color"] == "#102b46"


def test_login_page_needs_no_database():
    # Logged-out home renders before any database() call in the
    # dashboard data block (ping-fast/page-slow mismatch removed).
    home = APP.split('def home():')[1]
    assert "the login page needs no database" in home
    assert home.index("the login page needs no database") < home.index(
        'staff = con.execute(')


def test_setup_ddl_does_not_block_startup():
    # ~116 DDL round-trips at import blocked worker bind -> Render
    # 502 on cold start. Now a daemon thread; serving starts first.
    assert "def _run_setup_in_background():" in APP
    assert 'name="ips-setup", daemon=True' in APP
    tail = APP.split("def _run_setup_in_background():")[1]
    assert "\n    setup()\n" not in tail.split("if __name__")[0].replace(
        "        setup()\n", "")


def test_ping_and_csrf_skip_db_login_check():
    assert '"offline_ping_api", "api_csrf_token"' in APP
