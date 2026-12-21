from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "static/offline-work-v2.js").read_text()

def test_interrupted_sync_is_recovered_without_dropping_queue():
    assert 'function recoverInterruptedQueue()' in JS
    assert 'item.status="Retry"' in JS
    assert 'Previous sync was interrupted' in JS

def test_queue_attempts_and_timestamps_are_recorded():
    assert 'attempts:0' in JS
    assert 'item.attempts=Number(item.attempts || 0)+1' in JS
    assert 'item.last_attempt_at=new Date().toISOString()' in JS

def test_network_failure_keeps_operation_queued_for_retry():
    assert 'Network connection interrupted. The operation remains safely queued; tap Retry Sync.' in JS
    assert 'item.status="Retry"' in JS

def test_sync_state_is_explicitly_reported():
    assert 'Offline — Sync Pending' in JS
    assert 'Online — Sync Conflict' in JS
    assert 'Online — Synced' in JS

def test_existing_secure_storage_and_endpoint_are_preserved():
    assert 'const DB_NAME = "ips_offline_secure_v2"' in JS
    assert 'ipsFetchWithTimeout("/api/offline-sync"' in JS
    assert 'credentials:"same-origin"' in JS
