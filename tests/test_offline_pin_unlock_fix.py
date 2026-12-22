"""PIN unlock fix: prefilled server username, no password-manager PIN
autofill confusion, and an online Forgot PIN reset path.

The vault is keyed by the server username and encrypted with the PIN
chosen when it was created, so a typed nickname (Amir vs Admin) or a
browser-filled IPS password must not look like a broken PIN.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def _block(start, end):
    return JS[JS.index(start):JS.index(end, JS.index(start))]


def test_username_prefilled_from_server_and_readonly_online():
    block = _block("async function prefillLockUsername()",
                   "function clearUnlockedWorkspace")
    assert "await fetchBootstrap()" in block
    assert "applyLockUsername(serverConfig.username, true)" in block
    assert "field.readOnly = !!readonly" in JS
    assert "ips-username-readonly" in JS and "ips-username-readonly" in HTML
    # Prefill runs on load and again when internet returns while locked.
    assert "prefillLockUsername();" in JS


def test_last_username_remembered_for_offline_prefill_username_only():
    assert 'LAST_USERNAME_KEY = "ips_offline_last_username"' in JS
    assert "localStorage.setItem(LAST_USERNAME_KEY, username)" in JS
    assert "localStorage.getItem(LAST_USERNAME_KEY)" in JS
    # Remembered name is prefilled offline but stays editable without a
    # confirmed server session (entered-username fallback preserved).
    block = _block("async function prefillLockUsername()",
                   "function clearUnlockedWorkspace")
    assert "applyLockUsername(remembered, false)" in block
    assert "enteredUsername" in JS
    # Locking no longer blanks the username.
    clear = _block("function clearUnlockedWorkspace",
                   'window.addEventListener("ips-offline-v2-request-lock"')
    assert '$("username").value=""' not in clear
    assert "rememberedUsername()" in clear


def test_pin_field_not_treated_as_saved_password():
    assert 'id="offlinePin" name="ips-offline-pin-v57"' in HTML  # v57 renamed, no password suggestion
    # v40: stronger — PIN is not type=password at all, autocomplete off,
    # so Chrome shows no saved-password suggestion on the keyboard.
    assert 'id="offlinePin" name="ips-offline-pin-v57" type="text"' in HTML
    assert 'autocomplete="off"' in HTML
    assert 'data-lpignore="true"' in HTML and "data-1p-ignore" in HTML
    assert 'inputmode="text"' in HTML  # PIN may be alphanumeric, min 6
    assert 'inputmode="numeric"' not in HTML


def test_pin_hint_says_not_ips_password():
    assert 'id="offlinePinHint"' in HTML
    assert "Your PIN is your offline password for this phone only" in HTML


def test_forgot_pin_button_and_delete_vault_single_record():
    assert 'id="resetOfflineStorageButton"' in HTML
    assert "Forgot PIN? Reset offline storage" in HTML
    block = _block("function deleteVault(username)", "function toBase64")
    assert 'db.transaction(STORE,"readwrite")' in block
    assert ".delete(username)" in block
    assert ".clear()" not in block  # never wipe other users' records


def test_reset_requires_online_session_and_confirm_warning():
    block = _block("async function resetOfflineStorage()",
                   "async function recoverWhenOnline()")
    assert "if (pinResetBusy) return;" in block  # double-click guard
    assert "pin.length < 6" in block
    assert "Forgot PIN reset needs internet. Log in online first" in block
    assert "await fetchBootstrap()" in block
    assert "Please log in online first, then tap Forgot PIN?" in block
    assert "window.confirm(" in block
    assert "deletes the encrypted offline data and any pending " in block
    assert "unsynced operations saved on this phone" in block
    assert "await deleteVault(username);" in block
    assert "await unlockOrCreate();" in block  # fresh storage + download
    assert '$("resetOfflineStorageButton")?.addEventListener("click",resetOfflineStorage)' in JS


def test_incorrect_pin_message_is_clear():
    assert '"Incorrect PIN for " + (currentUsername' in JS
    assert "PIN created for this account on this phone" in JS
    assert "it is not your IPS password" in JS
    assert "Forgot PIN? Reset " in JS
    assert "Incorrect PIN or unable to read the encrypted data." not in JS


def test_secure_lock_same_look_and_version_v5():
    assert 'window.dispatchEvent(new CustomEvent("ips-offline-v2-request-lock"))' in JS
    assert 'window.addEventListener("ips-offline-v2-request-lock"' in JS
    assert "#ipsV2Header,#ipsV2Nav,#ipsV2Status" in HTML  # legacy force-hidden
    assert "ips-offline-v2-shell-20261222-v58" in SW
    assert "offline-work-v2.js?v=20261222-v58" in HTML
    assert "offline-work-v2-shell.js?v=20261222-v58" in HTML
    assert "v=20261222-v58" in SW
    assert "20261219-same-look-v2\"" not in HTML
    assert "20261219-same-look-v2\"" not in SW
