"""V42 urgent: startup splash loop 56s, never login (net ON).

Video: app icon -> logo -> white blank -> Loading splash spinner
stuck 56s, splash disappears/reappears, never login.
Root cause: splash ping answered 401 (no DB) -> browser sent to
/?ips_start=1 -> real page slow/502 -> SW served splash AGAIN ->
ping answered again -> loop. Fix: splash max 5s then force
/?ips_start=1, SW passes ips_start straight to network (never
splash again), sessionStorage attempt count (second splash goes
direct), 401 goes once, static error page with no polling.
Simulated in Playwright (slow/401/502): login reached, one
ips_start navigation only, bounded time, no loop.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_version_v42_and_real_emoji():
    assert "20261221-v42" in HTML and "20261221-v42" in SW
    assert "20261221-v41" not in HTML and "20261221-v41" not in SW
    assert "🟢" in APP and "🔴" in APP


def test_splash_max_5s_then_force_start():
    assert "setTimeout(go, 5000)" in SW
    assert "Date.now() - started >= 5000" in SW
    assert '"ips_start=1"' in SW
    # Old unbounded behaviour gone: no 10s slow-only wait.
    assert "Date.now() - started > 10000" not in SW


def test_attempt_count_second_splash_direct_network():
    assert 'sessionStorage.getItem(\n      "ips_start_attempts_v42")' in SW
    assert 'sessionStorage.setItem("ips_start_attempts_v42"' in SW
    assert "if (attempts >= 2) { setTimeout(go, 300); return; }" in SW
    # Real online page and offline shell reset the count.
    assert 'sessionStorage.removeItem("ips_start_attempts_v42")' in APP
    assert 'sessionStorage.removeItem("ips_start_attempts_v42")' in HTML


def test_ips_start_bypasses_splash_in_sw():
    branch = SW.split('url.searchParams.get("ips_start") === "1"')[1]
    branch = branch.split("// V41 network-first online")[0]
    assert 'return await fetch(req, { cache: "no-store" });' in branch
    assert "ipsStartupResponse()" not in branch
    assert "AbortController" not in branch  # no 15s abort -> splash
    assert "ipsStartupErrorResponse()" in branch


def test_poll_401_goes_once_not_loop():
    assert "if (r.status < 500) go();" in SW
    assert "var done = false;" in SW
    assert "function go(){ if(!done)" in SW
    # Ping itself bounded so a hanging ping cannot hold splash.
    assert "ctl.abort(); }, 2500)" in SW


def test_error_page_static_no_polling():
    err = SW.split("IPS_STARTUP_ERROR_HTML")[1].split(
        "function ipsStartupErrorResponse")[0]
    assert "fetch(" not in err
    assert "setTimeout" not in err
    assert 'href="/?ips_start=1"' in err
    assert 'href="/offline-work-v2"' in err
