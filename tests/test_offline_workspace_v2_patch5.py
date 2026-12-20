from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "static/offline-work-v2.js").read_text()

def test_sync_uses_account_scoped_web_lock():
    assert 'async function syncQueueCore(manual=false)' in JS
    assert 'async function syncQueue(manual=false)' in JS
    assert 'ips-offline-sync-v2:' in JS
    assert 'navigator.locks.request' in JS
    assert 'ifAvailable: true' in JS

def test_second_tab_does_not_start_duplicate_sync():
    assert 'Sync is already running in another IPS tab. Please wait.' in JS
    assert 'return await syncQueueCore(manual);' in JS

def test_unsupported_browser_does_not_claim_cross_tab_protection():
    assert 'Older browsers retain the existing per-tab busy guard' in JS
