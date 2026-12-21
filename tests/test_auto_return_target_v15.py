"""V15: auto-return must land and stay on the original online dashboard.

Video: Wi-Fi back -> ONLINE + 'Back online — synced. Opening online
IPS…' then PIN lock page instead of the online dashboard, twice.
Causes: service worker 2.5s navigation race serving the cached PIN
shell for '/' while Wi-Fi/server settled, and the online dashboard
connection script bouncing back to /offline-work-v2 on early ping
failures / offline event.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
JS = (ROOT / "static" / "offline-work-v2.js").read_text(encoding="utf-8")
SW = (ROOT / "static" / "service-worker.js").read_text(encoding="utf-8")
HTML = (ROOT / "static" / "offline-work-v2.html").read_text(encoding="utf-8")


def test_auto_return_uses_explicit_online_target_and_grace_flag():
    assert 'window.location.replace("/?ips_online=1")' in JS
    assert "ips_just_returned_online_v1" in JS
    # Offline flag cleared before redirect.
    assert JS.index("ipsForgetOfflinePeriod();") < JS.index(
        'window.location.replace("/?ips_online=1")'
    )


def test_service_worker_never_serves_shell_for_online_return():
    # V43: every navigation (incl. ips_online return) goes straight
    # to the network; no special case, no splash, no race. Only a
    # rejected fetch falls back to the shell (slow server != offline,
    # and a server 502 page is shown as-is, never intercepted).
    assert 'searchParams.get("ips_online")' not in SW
    assert 'return await fetch(req, { cache: "no-store" });' in SW
    assert "Promise.race" not in SW
    assert "IPS_STARTUP" not in SW


def test_dashboard_grace_period_suppresses_bounce_back():
    assert "ips_just_returned_online_v1" in APP
    assert "graceUntil" in APP and "15000" in APP
    assert "inGrace()" in APP
    assert "pingOkOnce = true" in APP
    # Both bounce paths are grace-guarded.
    assert "if (IPS_LOGGED_IN && !inGrace() && !navigator.onLine" in APP  # V44: slow server online never bounces
    assert "if (redirecting || inGrace()) return;" in APP


def test_badge_flips_online_immediately_on_online_event():
    assert "updateConnection(true);" in JS


def test_version_v15():
    assert "20261222-v55" in SW
    assert "20261222-v55" in HTML
    assert "same-look-v14" not in SW + HTML
