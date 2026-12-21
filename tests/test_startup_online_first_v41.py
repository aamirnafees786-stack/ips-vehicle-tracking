"""V41: online app open hi nahi hoti, seedha offline workplace page.

Aamir tried 3 times: first open ~9s (white blank, splash, navy
blank) then Offline PIN instead of online login, even with net ON.
Root causes: (1) SW online navigation raced network only 4s, slow
Render lost, cached PIN shell served while ONLINE; (2) login page
connection script redirected to PIN after two slow pings.
Fix: manifest start_url stays "/", SW network-first online with
1.2s navy startup splash (spinner) that polls and lands on the
real online page; PIN shell only when device actually offline or
explicit IPS Workspace tap. Login page never bounces to PIN.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")
MANIFEST = json.loads((ROOT / "static/manifest.webmanifest").read_text())


def test_version_v41_and_real_emoji():
    assert "20261221-v42" in HTML and "20261221-v42" in SW
    assert "20261221-v41" not in HTML and "20261221-v41" not in SW
    assert "🟢" in APP and "🔴" in APP


def test_manifest_start_url_is_online_root():
    assert MANIFEST["start_url"] == "/"
    assert MANIFEST["scope"] == "/"
    assert MANIFEST["background_color"] == "#102b46"


def test_sw_never_serves_pin_shell_while_online():
    # Online branch returns startup splash, not the cached shell.
    online_branch = SW.split("if (online) {")[1].split(
        "// Device actually offline")[0]
    assert "ipsStartupResponse()" in online_branch
    assert 'match("/offline-work-v2")' not in online_branch
    # 1.2s race to splash, no 4s white blank, no PIN fallback.
    assert "timedOut: true}), 1200)" in SW
    assert "timedOut: true}), 4000)" not in SW


def test_startup_splash_polls_then_online_page():
    assert "IPS_STARTUP_HTML" in SW
    assert 'fetch("/api/offline-ping"' in SW
    assert "r.status < 500" in SW  # 401 login page = online, go there
    assert 'window.location.replace(target)' in SW
    assert "ips_start=1" in SW
    # Spinner + navy, no white blank; offline choice is explicit.
    assert "ips-spin" in SW and "#102b46" in SW
    assert "Open Offline Workspace" in SW
    assert 'window.addEventListener("offline", goOffline)' in SW


def test_ips_start_and_online_return_wait_for_network():
    # V42: direct network, never splash again (56s loop fix).
    assert 'url.searchParams.get("ips_start") === "1"' in SW
    assert 'url.searchParams.get("ips_online") === "1"' in SW
    assert "ctl.abort(), 15000" not in SW


def test_offline_device_still_gets_pin_shell_fast():
    assert "timedOut: true}), 1000)" in SW
    assert 'const shell = await v2Cache.match("/offline-work-v2");' in SW
    # Explicit workspace navigation still cache-first.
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
