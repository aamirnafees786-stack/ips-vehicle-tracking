"""V32 (Aamir pictures, all together): menu button + bell same
online/offline, offline login same design as online login with
professional navy buttons, light blue/green tap processing."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
SHELL = (ROOT / "static/offline-work-v2-shell.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")
V32 = HTML.split("V32 Aamir pictures")[1].split("</style>")[0]


def test_version_v32():
    assert "20261221-v49" in HTML and "20261221-v49" in SW
    assert "20261221-v31" not in HTML and "20261221-v31" not in SW


def test_menu_button_in_header_like_online():
    # Root cause: workspace-top was the containing block.
    assert ".workspace-top{position:static!important}" in V32
    assert ".ips-corner-menu{position:absolute;top:18px;right:18px" in V32
    assert ".ips-corner-menu{top:12px;right:12px}" in V32
    # Same size/colours/white frame as online summary.
    assert "width:46px;height:42px" in V32
    assert "border:3px solid #fff" in V32
    assert "background:linear-gradient(135deg,#173e5c,#28669b)" in V32
    assert ".ips-corner-menu>summary{box-sizing:border-box;border:3px solid #fff}" in APP
    # No small white menu button layer wins any more (V32 is last).
    assert HTML.rindex(".ips-corner-menu>summary{box-sizing") > \
        HTML.rindex(".ips-corner-menu>summary{background:#fff")


def test_bell_top_left_like_online_and_role_full():
    assert "#ipsOfflineBellRoot{position:absolute;left:16px;top:14px" in V32
    assert "#ipsOfflineBellRoot{left:10px;top:8px}" in V32
    assert "#ipsOfflineBrand{padding-left:76px;padding-right:76px}" in V32
    assert ".user-welcome .role-green{flex:none;white-space:nowrap" in V32
    # Online bell root coordinates match.
    assert "#ips-notification-root{position:absolute;z-index:900;left:16px" in APP


def test_offline_login_same_as_online_login():
    # Navy brand header + badge + card already in shell; every lock
    # action is a professional navy button, none simple white.
    assert 'id="ipsOfflineBrand"' in HTML
    assert "🔴 OFFLINE" in HTML
    for btn in ("#lockSection button", "#fingerprintUnlockButton",
                "#resetOfflineStorageButton"):
        assert btn in V32
    assert "background:linear-gradient(120deg,#173e5c,#28669b)" in V32
    assert "color:#fff" in V32
    # Long English shortened to one line.
    assert ('<small class="ips-lock-note">Offline records are encrypted '
            'on this device. Your PIN is not saved.</small>') in HTML
    assert "Use HTTPS when accessing" not in HTML
    assert "encrypted data cannot be recovered" not in HTML


def test_tap_processing_light_blue_green_online_offline():
    for src in (APP, HTML):
        # V33 superseded the moving shimmer (ghost text on phone):
        # static light blue/green pressed colour, no animation.
        assert "@keyframes ips-tap-process" not in src
        assert "#cfe9f7" in src and "#c9ecd4" in src
        assert ".ips-tap-processing" in src
    # JS adds/removes the class on tap, both sides, incl. lock buttons.
    assert "ips-tap-processing" in SHELL
    assert 'closest("button,a,summary,.menu-link")' in SHELL
    assert "ips-tap-processing" in APP
    assert "closest('button,a,summary,.ips-dashboard-shortcut')" in APP
    # Ghost-safe: processing layer has no transform / text change.
    assert "animation:none!important" in V32


def test_v31_kept_and_auth_preserved():
    assert ("Attendance Sheet opens online — login/logout time, shifts "
            "and reliever cover are saved on the server.") in HTML
    assert "Remember me on this device</label>" in APP
    assert '{"ok": True, "redirect": "/?ips_sound=login"}' in APP
    assert "🟢" in APP and "🔴" in APP and "🔴" in HTML
