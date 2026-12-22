from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text()
JS = (ROOT / "static" / "offline-work-v2.js").read_text()
SW = (ROOT / "static" / "service-worker.js").read_text()
HTML = (ROOT / "static" / "offline-work-v2.html").read_text()


def test_authenticated_dashboard_redirects_to_v2_not_legacy_workspace():
    assert 'window.location.replace("/offline-work-v2")' in APP
    assert '<a href="/offline-work-v2?ips_manual=1">IPS WORKSPACE</a>' in APP  # V56 manual open
    handoff = APP.split("# Automatically open the cached", 1)[1].split("csrf_token =", 1)[0]
    assert 'window.location.replace("/offline-work-v2")' in handoff
    assert 'request.path not in ("/offline-work", "/offline-work-v2"' in APP


def test_service_worker_caches_only_static_shell_and_v2_navigation():
    assert 'CACHE_IPS_OFFLINE_V2' in APP
    assert '"/offline-work-v2"' in SW
    assert 'safeShell' in SW
    assert 'csrf-token' in SW
    assert ('request.method !== "GET"' in SW or 'req.method !== "GET"' in SW)
    assert 'url.pathname === "/static/offline-work-v2.js"' in SW
    assert 'url.pathname === "/static/offline-work-v2-shell.js"' in SW
    assert '"/static/offline-work-v2.html"' not in SW.split("const V2_SHELL_URLS", 1)[1].split("];", 1)[0]
    assert '"/api/"' not in SW


def test_locked_vault_auto_returns_only_after_real_offline_period():
    start = JS.index("async function recoverWhenOnline()")
    end = JS.index("\nfunction start()", start)
    block = JS[start:end]
    assert 'if (!currentKey || !vaultData)' in block
    assert 'ping.csrf_token' in block
    # Opened online while locked: stay for PIN unlock/reset/download.
    assert 'Unlock your encrypted offline workspace to sync pending operations' in block
    # Was offline, internet back: automatic return, no manual refresh.
    assert 'scheduleAutoReturnOnline("Back online. Opening online IPS…")' in block
    assert 'window.location.replace("/?ips_online=1")' in JS


def test_online_unlock_waits_for_queue_sync_before_recovery_redirect():
    assert 'const synced = await syncQueue();' in JS
    assert 'if (synced && !(vaultData.queue || []).length) await recoverWhenOnline();' in JS


def test_offline_assets_share_one_patch40_version():
    assert 'offline-work-v2.js?v=20261222-v57' in HTML
    assert 'offline-work-v2-shell.js?v=20261222-v57' in HTML
    assert '20261222-v57' in SW
