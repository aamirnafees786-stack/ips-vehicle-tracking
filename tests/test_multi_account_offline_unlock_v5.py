"""Multi-account offline unlock v5.

Accounts: 1 Admin, 1 Area Manager, 1 Team Leader/Supervisor,
2 Security Staff, 4 Valet Staff. Whoever is logged into the online app
gets their username automatically on the offline page, then unlocks with
their own PIN (offline password) or fingerprint. Shared devices list the
accounts saved on the phone; online, selection is locked to the
signed-in account. Forgot PIN -> online reset. Auto-sync on reconnect
stays for every account (valet staff mainly need it).
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def _block(start, end):
    return JS[JS.index(start):JS.index(end, JS.index(start))]


def test_all_roles_can_bootstrap_offline_no_role_block():
    # Bootstrap only requires a signed-in session; no role is excluded, so
    # Admin/GM, Area Manager, Team Leader, Security and Valet can all set
    # up offline. The workspace page likewise has no role gate.
    bootstrap = APP[APP.index('@app.route("/api/offline-bootstrap"'):]
    bootstrap = bootstrap[:bootstrap.index("@app.route", 10)]
    assert 'if not session.get("user"):' in bootstrap
    assert '"username": session.get("user")' in bootstrap
    for role in ("IPS Area Manager", "Supervisor / Team Leader",
                 "Security Staff", "Valet Staff"):
        assert role in APP  # roles exist in the permission catalog
    page = APP[APP.index('@app.route("/offline-work-v2"'):]
    page = page[:page.index("@app.route", 10)]
    assert 'if not session.get("user"):' in page
    assert "session.get(\"role\")" not in page


def test_account_switcher_lists_device_vaults():
    assert 'id="offlineAccountSwitcher"' in HTML
    assert 'id="offlineAccountSelect"' in HTML
    assert ">Account</label>" in HTML  # V25 single clean label
    block = _block("function listVaultUsernames()", "function toBase64")
    assert ".getAllKeys()" in block  # IndexedDB keys = device accounts
    refresh = _block("async function refreshLockAccountState()",
                     "async function prfOutputFromAssertion")
    assert "await listVaultUsernames()" in refresh
    assert "offlineAccountSelect" in refresh
    # Selecting an account syncs the username field and clears the PIN.
    assert '$("offlineAccountSelect")?.addEventListener("change"' in JS
    assert "applyLockUsername(chosen, false)" in JS


def test_online_selection_locked_to_signed_in_account():
    refresh = _block("async function refreshLockAccountState()",
                     "async function prfOutputFromAssertion")
    assert "select.disabled = !!lockSessionUsername" in refresh
    assert "lockSessionUsername = serverConfig.username" in JS
    # Change handler refuses to move away from the signed-in account.
    assert "event.target.value = lockSessionUsername" in JS
    # Going offline releases the session lock for shared-device selection.
    assert "lockSessionUsername = null" in JS
    # Reset and fingerprint unlock also use only the server username online.
    reset = _block("async function resetOfflineStorage()",
                   "function scheduleAutoReturnOnline")
    assert "const username = serverConfig.username;" in reset
    fingerprint = _block("async function unlockWithFingerprint()",
                         "async function resetOfflineStorage()")
    assert "serverConfig ? serverConfig.username" in fingerprint


def test_first_time_vs_returning_pin_message():
    refresh = _block("async function refreshLockAccountState()",
                     "async function prfOutputFromAssertion")
    assert "First time on this phone: create your offline PIN for " in refresh
    assert "data downloads automatically, then " in refresh  # V57 wording
    # V25: returning-user PIN instruction is the single field label,
    # not a repeated setup message (duplicate labels in final video).
    assert '"Enter your PIN for " + selected + "."' not in refresh
    assert '>Offline PIN</label>' in HTML
    assert "Create PIN & Download Data" in refresh
    assert 'id="offlineSetupMessage"' in HTML
    # First-time creation downloads data automatically after unlock.
    finish = _block("async function finishUnlock",
                    "async function unlockWithFingerprint()")
    assert "await refreshOfflineData(true)" in finish
    assert "First time setup complete for " in finish
    # PIN is the offline password; IPS password never stored/checked offline.
    assert "Your PIN is your offline password" in HTML
    assert "offline password for this phone only" in HTML


def test_fingerprint_enable_prf_wrap_metadata_only():
    assert 'id="menuFingerprintBtn"' in HTML
    assert "ENABLE FINGERPRINT UNLOCK" in HTML
    block = _block("async function enableFingerprintUnlock()",
                   "async function updateFingerprintMenuButton()")
    assert "navigator.credentials.create" in block
    assert 'authenticatorAttachment: "platform"' in block
    assert 'userVerification: "required"' in block
    assert "extensions: {prf: {eval: {first: prfSalt}}}" in block
    assert 'exportKey("raw", currentKey)' in block
    for field in ("credentialId:", "prfSalt:", "wrapIv:", "wrappedKey:"):
        assert field in block
    assert "currentFingerprint = {" in block
    assert "await encryptAndSave();" in block
    # Vault key is extractable only so it can be wrapped after PIN unlock.
    assert '{name:"AES-GCM",length:256},true,["encrypt","decrypt"]' in JS


def test_fingerprint_button_unlock_and_pin_fallback():
    assert 'id="fingerprintUnlockButton"' in HTML
    assert "Use fingerprint" in HTML
    refresh = _block("async function refreshLockAccountState()",
                     "async function prfOutputFromAssertion")
    assert "record.fingerprint" in refresh
    assert "fingerprintSupported()" in refresh
    assert "fingerprintButton.hidden" in refresh
    block = _block("async function unlockWithFingerprint()",
                   "async function resetOfflineStorage()")
    assert "prfOutputFromAssertion(" in block
    assert "decryptVaultWithKey(record, key)" in block
    assert "await finishUnlock(serverConfig, false)" in block  # same path as PIN
    assert "Enter your PIN instead" in block  # fallback on any failure
    assert '$("fingerprintUnlockButton")?.addEventListener("click",unlockWithFingerprint)' in JS
    # PIN unlock path is unchanged and always available.
    assert "await decryptVault(record,pin)" in JS
    assert 'id="unlockButton"' in HTML


def test_old_vaults_without_fingerprint_and_reset_clears_it():
    # encryptAndSave preserves metadata when present, omits it otherwise,
    # so pre-v5 records keep working unchanged.
    save = _block("async function encryptAndSave()",
                  "async function decryptVaultWithKey")
    assert "if (currentFingerprint) record.fingerprint = currentFingerprint;" in save
    assert "currentFingerprint=record.fingerprint || null;" in JS
    # PIN reset deletes the whole record (vault + fingerprint) for that
    # account only, and says so.
    reset = _block("async function resetOfflineStorage()",
                   "function scheduleAutoReturnOnline")
    assert "currentFingerprint = null;" in reset
    assert "await deleteVault(username);" in reset
    assert "Fingerprint unlock for this account will also be removed." in reset
    assert ".clear()" not in JS  # never wipe other accounts


def test_forgot_password_then_pin_reset_guidance():
    reset = _block("async function resetOfflineStorage()",
                   "function scheduleAutoReturnOnline")
    assert "Forgot Password on the online login page first" in reset
    assert "then reset your PIN here" in reset
    assert "Forgot PIN? Reset offline storage" in HTML


def test_auto_sync_and_pending_badge_stay_for_all_accounts():
    # Automatic sync on reconnect is not removed for non-valet roles.
    recover = _block("async function recoverWhenOnline()", "\nfunction start()")
    assert "syncQueue()" in recover
    assert "window.setInterval(recoverWhenOnline, 1000);" in JS
    assert "Pending sync: " in JS  # per-account queue count in badge
    assert "vaultData.queue" in JS


def test_v5_version_and_patch41_preserved():
    assert "ips-offline-v2-shell-20261222-v57" in SW
    assert "offline-work-v2.js?v=20261222-v57" in HTML
    assert "offline-work-v2-shell.js?v=20261222-v57" in HTML
    assert "same-look-v4" not in HTML and "same-look-v4" not in SW
    assert 'window.dispatchEvent(new CustomEvent("ips-offline-v2-request-lock"))' in JS
    assert 'window.addEventListener("ips-offline-v2-request-lock"' in JS
    assert "🟢 ONLINE" in APP and "🔴 OFFLINE" in APP
