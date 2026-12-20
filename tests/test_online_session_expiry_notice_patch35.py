from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "static" / "offline-work-v2.js").read_text()
HTML = (ROOT / "static" / "offline-work-v2.html").read_text()
APP = (ROOT / "app_postgres.py").read_text()


def test_online_session_expiry_is_reported_to_unlocked_offline_user():
    assert 'if (pingResponse.status === 401)' in JS
    assert 'Your online IPS session has expired.' in JS
    assert 'Offline PIN access remains available' in JS
    assert 'log in online again before syncing pending operations.' in JS


def test_session_expiry_notice_does_not_clear_vault_or_pending_queue():
    start = JS.index('async function recoverWhenOnline()')
    end = JS.index('\nfunction start()', start)
    block = JS[start:end]
    assert 'if (pingResponse.status === 401)' in block
    assert 'return;' in block
    assert 'clearUnlockedWorkspace(' not in block
    assert 'vaultData.queue' not in block.split('if (pingResponse.status === 401)', 1)[1].split('if (!pingResponse.ok)', 1)[0]


def test_notice_is_deduplicated_until_session_is_valid_again():
    assert 'let onlineSessionExpired = false;' in JS
    block = JS[JS.index('async function recoverWhenOnline()'):JS.index('\nfunction start()')]
    assert 'if (!onlineSessionExpired)' in block
    assert 'onlineSessionExpired = true;' in block
    assert 'onlineSessionExpired = false;' in block


def test_session_expiry_middleware_and_ping_expose_401_boundary():
    assert 'def enforce_eight_hour_session_limit()' in APP
    ping = APP[APP.index('def offline_ping_api()'):APP.index('def offline_bootstrap_api()')]
    assert 'response.status_code = 401' in ping
    assert 'Cache-Control' in ping


def test_offline_assets_are_versioned_for_patch35():
    assert 'offline-work-v2.js?v=20261219-same-look-v13' in HTML
    assert 'offline-work-v2-shell.js?v=20261219-same-look-v13' in HTML
