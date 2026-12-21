"""V31 (Aamir picture): attendance purple card text must be English,
no Roman Urdu user-facing text, old login page look restored with
only a small Remember me checkbox. Auth behaviour unchanged."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")

ROMAN_URDU = [
    "khulti hai", "save hote hain", "dabao", "gaari", "dikhta hai",
    "ke baad ka time", "andar scroll", "choose karo", "wapis jao",
    "nayi gaari", "pehle se saved",
]


def test_version_v31():
    assert "20261221-v40" in HTML and "20261221-v40" in SW
    assert "20261221-v30" not in HTML and "20261221-v30" not in SW


def test_attendance_card_english():
    assert ("Attendance Sheet opens online — login/logout time, shifts "
            "and reliever cover are saved on the server.") in HTML
    assert "Reliever entries show R-Focal ID." in APP
    assert "OT = time after the shift ends." in APP


def test_no_roman_urdu_user_facing_text():
    for phrase in ROMAN_URDU:
        assert phrase not in HTML, phrase
        assert phrase not in JS, phrase
    # app: only code comments may mention gaari, never user text
    for line in APP.splitlines():
        if "gaari" in line:
            assert line.strip().startswith("#"), line


def test_scanner_messages_english():
    assert "Tap ADD NEW VEHICLE to add a new vehicle." in JS
    assert "This ticket is already saved (Plate " in JS
    assert "Scroll inside the table card" in JS


def test_old_login_look_restored():
    assert '<label for="loginUsername">' not in APP
    assert '<label for="loginPassword">' not in APP
    assert 'placeholder="Username"' in APP
    assert 'placeholder="Password"' in APP
    assert "Username (example:" not in APP
    assert "OLD saved password" not in APP
    assert "stay logged in when app is reopened" not in APP
    assert 'id="loginRemember"' in APP
    assert "Remember me on this device</label>" in APP
    # Create Account / Forgot Password right after the form, no scroll
    form = APP.split('id="loginForm"')[1].split("{% else %}")[0]
    assert "Create Account" in form and "Forgot Password?" in form
    assert "Login with Password" in form
    assert "Login with Fingerprint / Passkey" in form


def test_auth_behaviour_unchanged():
    assert '{"ok": True, "redirect": "/?ips_sound=login"}' in APP
    assert 'sessionStorage.getItem("ips_tab_session")' in APP
    assert "enableFingerprintUnlock" in JS
    assert "🟢" in APP and "🔴" in APP
