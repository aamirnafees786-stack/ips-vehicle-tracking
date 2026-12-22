"""V57: offline first-time setup confusion (Aamir video 2026-12-22).

Login Amir (fingerprint) -> dashboard -> Wi-Fi off -> OFFLINE PIN
page showed username Admin with "Log in online first as Admin",
Chrome saved-password popup changed the account, PIN + confirm +
Unlock taps looked silent offline, Wi-Fi on auto-returned.

Root causes:
1. Signed-in account was only confirmed by a server bootstrap call,
   impossible offline, so the PIN page prefilled the last remembered
   account (Admin) instead of the signed-in account (Amir).
2. lockMessage sat at the very bottom of the page; Unlock changed
   text far off-screen, so taps looked like nothing happened.
3. username autocomplete="username" paired with the PIN box and
   triggered Chrome's saved-password popup.
4. Offline first-time (no vault yet) never clearly said setup is
   online-first: create PIN + download data, then offline works.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")


def test_version_v57_emoji():
    assert "20261222-v58" in HTML and "20261222-v58" in SW
    assert "20261222-v56" not in HTML and "20261222-v56" not in SW
    assert "🟢 ONLINE" in APP and "🔴 OFFLINE" in APP
    assert "\\ud83d" not in APP and "\\ud83d" not in JS


def test_online_pages_stamp_signed_in_username():
    script = APP.split('id="ips-dashboard-connection"', 1)[1]
    assert 'localStorage.setItem("ips_signed_in_username_v1", IPS_CURRENT_USERNAME)' in script
    assert 'localStorage.setItem("ips_offline_last_username", IPS_CURRENT_USERNAME)' in script
    # logged-out state vetoes the stamp (no BFCache guard breakage)
    assert 'localStorage.getItem("ips_logged_out_v1") !== "1"' in script
    # logout clears signed-in identity
    assert 'localStorage.removeItem("ips_signed_in_username_v1")' in APP


def test_pin_page_prefills_signed_in_not_remembered():
    assert "function signedInUsername()" in JS
    assert 'localStorage.getItem("ips_logged_out_v1") === "1"' in JS
    prefill = JS.split("async function prefillLockUsername()", 1)[1].split(
        "\n}\n", 1)[0]
    assert "signedInUsername()" in prefill
    assert prefill.index("signedInUsername()") < prefill.index(
        "rememberedUsername()")
    refresh = JS.split("async function refreshLockAccountState()", 1)[1]
    refresh = refresh.split("\n}\n", 1)[0]
    # signed-in account is an option and the selected account offline
    assert "options.unshift(signedIn)" in refresh
    assert "lockSessionUsername || signedIn" in refresh


def test_offline_first_time_clear_instruction():
    refresh = JS.split("async function refreshLockAccountState()", 1)[1]
    refresh = refresh.split("\n}\n", 1)[0]
    assert "Offline setup is not done for " in refresh
    assert "Turn the " in refresh and "internet ON, log in online as " in refresh
    assert "IPS WORKSPACE, create your PIN and let the data " in refresh
    assert '"Create PIN (internet needed)"' in refresh
    # PIN + Confirm shown together for first-time setup
    assert "confirmWrap.hidden = !firstTime" in refresh


def test_online_first_setup_create_pin_and_download():
    refresh = JS.split("async function refreshLockAccountState()", 1)[1]
    refresh = refresh.split("\n}\n", 1)[0]
    assert '"Create PIN & Download Data"' in refresh
    assert "data downloads automatically, then " in refresh
    finish = JS.split("async function finishUnlock", 1)[1].split(
        "\nasync function unlockWithFingerprint", 1)[0]
    assert "createdOfflineStorage" in finish
    assert "await refreshOfflineData(true)" in finish


def test_unlock_never_silent_message_in_pin_card():
    lock = HTML.split('<section id="lockSection">', 1)[1].split(
        '<section id="workspace"', 1)[0]
    assert 'id="lockMessage"' in lock
    assert HTML.count('id="lockMessage"') == 1
    unlock = JS.split("async function unlockOrCreate()", 1)[1].split(
        "\nasync function finishUnlock", 1)[0]
    assert 'unlockButton.textContent="Checking PIN…"' in unlock
    assert "ipsAuthBusy=true" in unlock and "ipsAuthBusy=false" in unlock
    # offline no-vault tap explains the online-first steps
    assert "Offline setup is not done for " in unlock
    assert "internet ON, log in online as " in unlock
    # short PIN / no account also explain in the card
    assert "Enter your offline PIN (at least 6 characters)" in unlock
    assert "Choose your account first" in unlock


def test_no_saved_password_autocomplete_on_lock_page():
    lock = HTML.split('<section id="lockSection">', 1)[1].split(
        '<section id="workspace"', 1)[0]
    assert 'autocomplete="username"' not in lock
    assert 'name="ips-offline-account-v57" autocomplete="off"' in lock
    assert 'name="ips-offline-pin-v57"' in lock
    assert 'name="ips-offline-pin-confirm-v57"' in lock
    assert lock.count('data-form-type="other"') >= 3
    # username readonly until tapped; signed-in stays readonly
    assert "ipsUserTouched" in JS
    assert "!field.dataset.ipsUserTouched" in JS


def test_passkey_and_manual_open_untouched():
    assert "/?ips_sound=login" in APP
    assert "fingerprintUnlockButton" in HTML
    assert "ips_manual_workspace_v1" in JS
    assert "preservePreviousV2Cache" in SW
