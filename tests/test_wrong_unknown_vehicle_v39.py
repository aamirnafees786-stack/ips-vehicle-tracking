"""V39: stuck-Syncing recovery + Wrong / Unknown Vehicle Parked.

Aamir's screenshot: buttons/badge visible, but a receiving item (plate
76707, a non-guest vehicle left in the hotel parking) was stuck showing
"Pending sync: 1 ... receiving (plate 76707): Syncing" forever. Root
cause: the sync fetch had no timeout, and the persisted "Syncing" status
was stored in the online pending notice with no expiry.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_version_v39():
    assert "20261221-v49" in HTML and "20261221-v49" in SW
    assert "20261221-v38" not in HTML and "20261221-v38" not in SW


def test_sync_fetch_has_timeout_and_exact_reason():
    assert "IPS_SYNC_TIMEOUT_MS=15000" in JS
    assert "async function ipsFetchWithTimeout" in JS
    assert 'timeoutError.code="sync_timeout"' in JS
    assert "Sync timed out after " in JS
    assert "tap Retry Sync" in JS
    # Bootstrap, ping and the sync POST all go through the timeout.
    assert 'ipsFetchWithTimeout("/api/offline-bootstrap"' in JS
    assert 'ipsFetchWithTimeout("/api/offline-sync"' in JS
    assert JS.count('ipsFetchWithTimeout("/api/offline-ping"') >= 2
    core = JS[JS.index("async function syncQueueCore"):JS.index("async function syncQueue(")]
    assert 'networkError.code==="sync_timeout"' in core


def test_stale_syncing_recovers_to_retry_never_stuck():
    assert "function ipsRecoverStaleSyncing()" in JS
    assert "IPS_SYNC_STALE_MS=20000" in JS
    assert "Previous sync timed out or was interrupted. Tap Retry Sync" in JS
    # Same operation ID kept: server idempotency prevents duplicates.
    recover = JS[JS.index("function ipsRecoverStaleSyncing"):JS.index("function syncItemReason")]
    assert "operation_id" not in recover
    assert 'item.status="Retry"' in recover
    # Recovery runs wherever the queue is shown / retried / deleted / synced.
    for fn in ("function showQueue()", "async function retryConflictedOperation",
               "async function deletePendingOperation", "async function syncQueueCore"):
        body = JS[JS.index(fn):JS.index(fn) + 220]
        assert "ipsRecoverStaleSyncing()" in body, fn
    # The bare word "Syncing" is never the final reason shown.
    assert 'reason==="Syncing"' in JS
    # Online banner: an old ": Syncing" notice becomes an exact reason.
    assert "previous sync timed out or was interrupted" in APP
    assert "Date.now() - notice.at > 20000" in APP


def test_wrong_unknown_type_migrated():
    assert "'wrong_unknown_vehicle'" in APP
    assert "parking_observations_observation_type_check" in APP
    assert "CHECK (observation_type IN ('without_ticket', 'wrong_parking', 'wrong_unknown_vehicle'))" in APP
    for col in ("car_brand TEXT", "car_color TEXT", "found_at TIMESTAMPTZ"):
        assert f"ADD COLUMN IF NOT EXISTS {col}" in APP


def test_wrong_unknown_online_form_no_ticket_no_guest():
    assert "Wrong / Unknown Vehicle Parked (Non-Guest)" in APP
    assert "No ticket and no guest details are required" in APP
    assert "name='observation_kind' value='wrong_unknown_vehicle'" in APP
    assert "SAVE WRONG / UNKNOWN VEHICLE" in APP
    for field in ("name='car_brand'", "name='car_color'", "name='found_at'",
                  "name='parking_location'", "name='observation_photo'"):
        assert field in APP
    # Emirate is a dropdown, not free text, on the observation page.
    assert "<select name='emirate'" in APP
    assert "Select Emirate" in APP
    # Server: ticket/guest/room/police ref are forced empty for this type.
    assert 'is_wrong_unknown = request.form.get("observation_kind", "") == "wrong_unknown_vehicle"' in APP
    assert 'ticket_number = "" if is_wrong_unknown' in APP
    assert 'obs_type = "wrong_unknown_vehicle" if is_wrong_unknown else "wrong_parking"' in APP
    assert 'police_flag = "FALSE" if is_wrong_unknown else "TRUE"' in APP
    # Listed with type/status and resolvable when removed.
    assert "OR observation_type='wrong_unknown_vehicle'" in APP
    assert "Resolve — Vehicle Removed" in APP
    assert "Wrong / Unknown Vehicle</b>" in APP


def test_wrong_unknown_offline_form_and_sync():
    assert 'id="vo_observation_type"' in HTML
    assert 'value="wrong_unknown_vehicle">Wrong / Unknown Vehicle Parked (Non-Guest)' in HTML
    for field in ('id="vo_car_brand"', 'id="vo_car_color"', 'id="vo_found_at"',
                  'id="vo_emirate"', 'id="vo_photo"', 'id="vo_parking_location"'):
        assert field in HTML
    assert "function ipsToggleObservationType()" in JS
    assert 'observation_type:isWrongUnknown ? "wrong_unknown_vehicle" : "wrong_parking"' in JS
    assert "car_brand:carBrand, car_color:carColor" in JS
    assert 'ticket_number:voTicket' in JS
    assert 'const voTicket = isWrongUnknown ? ""' in JS
    # Manual Parking Monitoring also offers the type, online + offline.
    assert 'value="wrong_unknown_vehicle">Wrong / Unknown Vehicle Parked (Non-Guest)' in HTML
    assert '"wrong_unknown_vehicle"].includes(type)' in JS
    assert '("without_ticket", "wrong_parking", "wrong_unknown_vehicle")' in APP
    # Sync handler: no ticket validation, not police-reported.
    assert 'is_wrong_unknown = str(data.get("observation_type", "")).strip() == "wrong_unknown_vehicle"' in APP
    assert "not is_wrong_unknown" in APP
    # Snapshot carries it back with type/status; offline resolve queues.
    assert 'manual_types.append("wrong_unknown_vehicle")' in APP
    assert "WRONG / UNKNOWN VEHICLE (NON-GUEST)" in JS
    assert "Resolve — Vehicle Removed" in JS
    assert '"parking_observation_resolve"' in JS


def test_receiving_suggests_observation_without_ticket_or_guest():
    assert "No ticket and no guest details. If this is not a hotel guest vehicle" in JS
    assert "add it in Vehicle Observation as Wrong / Unknown Vehicle instead" in JS
    # Cancel opens the observation form prefilled; OK still receives.
    assert '$("vo_observation_type").value="wrong_unknown_vehicle"' in JS
    assert '$("vo_plate_number").value=plate' in JS
    assert "receiveAnyway" in JS


SHELL = (ROOT / "static/offline-work-v2-shell.js").read_text(encoding="utf-8")


def test_circular_spinner_on_every_tap_online_and_offline():
    # Aamir: jo bhi feature/option select karo, circular daira ghoome.
    for source in (APP, HTML):
        assert "@keyframes ips-spin{to{transform:rotate(360deg)}}" in source
        assert ".ips-spinner{" in source
        assert "border-radius:50%" in source
        assert "animation:ips-spin .7s linear infinite!important" in source
        assert "#ipsProcessingOverlay" in source
        assert "ips-spinner-large" in source
    # Button spinner inserted on tap, removed after; overlay for page loads.
    assert "function ipsAddSpinner(el)" in APP
    assert "ipsShowProcessing" in APP and "ipsShowProcessing" in SHELL
    assert "navigates || submits" in APP
    assert 'spinner.className="ips-spinner"' in SHELL
    # Injected subpages (attendance/reports/scanner) get it too, guarded.
    assert 'id="ips-spinner-css"' in APP
    assert "window.__ipsSpinnerInstalled" in APP
    # Splash shows the circular spinner while loading.
    assert APP.count("ips-spinner ips-spinner-large") >= 2
    assert "ips-spinner ips-spinner-large" in HTML


def test_spinner_ghost_safe_static_tap_colour_kept():
    # Only the small spinner rotates; tap colour stays static light
    # blue/green, no shimmer/gradient movement on the button itself.
    assert "contain:strict" in APP and "contain:strict" in HTML
    assert "background:#cfe9f7!important" in APP
    assert "background:#c9ecd4!important" in APP
    assert "background:#cfe9f7!important" in HTML
    assert "ips-tap-shimmer" not in APP and "shimmer" not in SHELL.split("V39 tap processing")[1]
