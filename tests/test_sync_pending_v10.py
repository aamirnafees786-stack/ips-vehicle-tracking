from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text()
HTML = (ROOT / "static/offline-work-v2.html").read_text()
JS = (ROOT / "static/offline-work-v2.js").read_text()
SW = (ROOT / "static/service-worker.js").read_text()


def test_observation_extension_columns_auto_migrated():
    # setup() auto-adds the police/photo extension columns like every other
    # ADD COLUMN IF NOT EXISTS migration, so staging can never be missing them.
    for col in ("police_reported BOOLEAN", "police_report_reference TEXT",
                "vehicle_id BIGINT", "photo_bytes BYTEA", "photo_mime TEXT",
                "photo_filename TEXT"):
        assert f"ALTER TABLE parking_observations ADD COLUMN IF NOT EXISTS {col}" in APP


def test_sync_never_conflicts_forever_on_missing_migration():
    # Graceful degradation: base-row insert instead of permanent conflict,
    # police reference preserved in notes.
    assert "Vehicle Observation Staging migration is not applied" not in APP
    assert "has_extension" in APP
    assert "[Dubai Police reference: " in APP
    assert '"extension_columns": has_extension' in APP


def test_client_validation_matches_server():
    assert 'showMessage("Vehicle plate number is required.")' in JS
    # Ticket/plate mismatch warned before queueing; empty ticket syncs.
    assert "do not match a saved IPS vehicle on this phone" in JS
    assert "empty ticket always syncs" in JS
    # V17: room number is optional and never blocks receiving.
    assert "Room number is required for a Room Guest vehicle." not in JS
    assert JS.count("Enter a valid payment amount.") >= 2
    assert "Select a valid payment status." in JS


def test_conflict_shows_reason_and_actions():
    assert '"Reason it could not sync: "' in JS
    assert "item.last_error" in JS
    assert '"Edit Plate / Ticket"' in JS
    assert '"Delete Pending Item"' in JS
    assert '"Retry Sync"' in JS
    assert "async function editPendingObservation" in JS
    assert "async function deletePendingOperation" in JS
    # Edit assigns a new operation ID (server stored old conflict fingerprint).
    edit = JS[JS.index("async function editPendingObservation"):JS.index("async function deletePendingOperation")]
    assert "item.operation_id=uid()" in edit
    assert "pending_vehicle_observations" in edit
    # Delete removes queue item + pending local record.
    delete = JS[JS.index("async function deletePendingOperation"):JS.index("function addQueue")]
    assert "vaultData.queue=(vaultData.queue || []).filter" in delete
    assert "pending_vehicle_observations" in delete
    # Retry actually syncs now (it previously only prepared a new ID).
    retry = JS[JS.index("async function retryConflictedOperation"):JS.index("async function editPendingObservation")]
    assert "await syncQueue(true)" in retry


def test_conflict_does_not_block_or_loop_queue():
    core = JS[JS.index("async function syncQueueCore"):JS.index("async function syncQueue(")]
    assert 'item.status==="Conflict" || (item.status==="Permission denied" && !manual)' in core
    assert "for(const item of [...vaultData.queue])" in core
    assert "if(response.status===409) { conflicted.push(item); continue; }" in core
    assert "vaultData.queue.shift()" not in core
    # Recover: exact reason shown, no false auto-retry promise for conflicts.
    assert "onlyConflicts" in JS
    assert "open Pending Sync to fix, retry or delete it." in JS
    assert "will retry automatically" not in JS


def test_instant_paint_splash_and_cache_first_shell():
    assert 'id="ipsSplash"' in HTML
    assert "Loading…" in HTML
    assert "#ipsSplash{position:fixed" in HTML
    assert '$("ipsSplash")' in JS
    # Cache-first navigation for the shell, background refresh, no blank page.
    assert "Cache-first: the sanitized shell paints instantly" in SW
    assert "event.waitUntil(refresh)" in SW
    assert "Prefer the authenticated server route whenever it is reachable" not in SW
    # V43: other navigations go straight to the network, no timeout
    # race; shell only when the fetch itself fails (offline).
    assert "Promise.race" not in SW
    assert 'return await fetch(req, { cache: "no-store" });' in SW


def test_v10_version_and_real_emoji():
    assert "20261221-v49" in HTML
    assert "ips-offline-v2-shell-20261221-v49" in SW
    assert "same-look-v9" not in HTML and "same-look-v9" not in SW
    assert "🟢 ONLINE" in APP and "🔴 OFFLINE" in APP
    assert "\\uD83D" not in APP
