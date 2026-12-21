"""V41: online app open hi nahi hoti, seedha offline workplace page.

Aamir tried 3 times: first open ~9s (white blank, splash, navy
blank) then Offline PIN instead of online login, even with net ON.
Root causes: (1) SW online navigation raced network only 4s, slow
Render lost, cached PIN shell served while ONLINE; (2) login page
connection script redirected to PIN after two slow pings.
V43 supersedes the V41/V42 startup splash: interception removed
completely. SW navigations go straight to the network; the cached
PIN shell is served only when the network fetch itself fails, or
on explicit IPS Workspace tap. Login page never bounces to PIN.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")
MANIFEST = json.loads((ROOT / "static/manifest.webmanifest").read_text())


def test_version_v41_and_real_emoji():
    assert "20261222-v55" in HTML and "20261222-v55" in SW
    assert "20261221-v41" not in HTML and "20261221-v41" not in SW
    assert "🟢" in APP and "🔴" in APP


def test_manifest_start_url_is_online_root():
    assert MANIFEST["start_url"] == "/"
    assert MANIFEST["scope"] == "/"
    assert MANIFEST["background_color"] == "#102b46"


def test_sw_never_serves_pin_shell_while_online():
    # V43: no online/offline race branch at all; one direct network
    # fetch, PIN shell only in the fetch-failure catch.
    assert "if (online) {" not in SW
    assert "timedOut: true" not in SW
    nav = SW.split("V43 simple navigation")[1].split("const isV2Asset")[0]
    assert 'return await fetch(req, { cache: "no-store" });' in nav
    assert nav.index("await fetch(req") < nav.index('match("/offline-work-v2")')


def test_no_startup_splash_interception():
    # V43: splash page, polling and redirect loop all removed.
    assert "IPS_STARTUP_HTML" not in SW
    assert "ipsStartupResponse" not in SW
    assert 'fetch("/api/offline-ping"' not in SW
    assert "Server is starting" not in SW
    assert "ips_start" not in SW and "ips_start" not in APP
    assert "ips_start" not in HTML


def test_all_navigations_wait_for_network():
    # No special-case query params, no abort timers in the SW
    # navigation path: browser loading until the real page arrives.
    assert 'searchParams.get("ips_online")' not in SW
    assert "AbortController" not in SW
    assert "Promise.race" not in SW


def test_offline_device_still_gets_pin_shell():
    # Fetch failure (offline) -> cached sanitized PIN shell, then
    # legacy fallbacks. Explicit workspace navigation cache-first.
    nav = SW.split("V43 simple navigation")[1].split("const isV2Asset")[0]
    assert "} catch (_) {" in nav
    assert 'const shell = await v2Cache.match("/offline-work-v2");' in nav
    assert "caches.match(OFFLINE_PAGE" in nav
    assert 'url.pathname === "/offline-work-v2"' in SW


def test_login_page_never_bounces_to_pin():
    assert "var IPS_LOGGED_IN = " in APP
    assert "if (IPS_LOGGED_IN && !inGrace()" in APP
    assert "if (!IPS_LOGGED_IN) { setBadge(false); return; }" in APP
    # 401 = server answered = online login page, badge ONLINE.
    assert "pingOkOnce = true;\n        setBadge(true);" in APP


def test_ghost_final_layer_both_sides():
    for src in (APP, HTML):
        assert "V41 ghost final" in src
        assert ".ips-corner-menu-panel{contain:layout paint" in src
        assert "overscroll-behavior:contain" in src


def test_vehicle_observation_visible_offline_all_roles():
    js = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
    shell = (ROOT / "static/offline-work-v2-shell.js").read_text(encoding="utf-8")
    # Menu + section + form reachable for valet/security/admin even
    # with a stale cached permission snapshot missing the keys.
    assert "function ipsCanObserve(role, canFn)" in js
    for role in ('"admin"', '"GM"', '"Valet Staff"', '"Security Staff"'):
        assert role in js.split("IPS_OBSERVE_ROLES")[1].split("];")[0]
    assert 'jump("VEHICLE OBSERVATION", "vehicleObservationOfflineSection",\n    ipsCanObserve(role, can));' in js
    assert '$("vehicleObservationForm").hidden=!ipsObserve;' in js
    assert "vehicleObservationOfflineSection" in shell
    # Wrong/Unknown form reachable in the section.
    assert 'value="wrong_unknown_vehicle"' in HTML
    assert 'id="vo_observation_type"' in HTML
    # Security may record + sync observations server-side.
    sec = APP.split('"Security Staff": {')[1].split("},")[0]
    assert '"record_parking_observation": True' in sec
