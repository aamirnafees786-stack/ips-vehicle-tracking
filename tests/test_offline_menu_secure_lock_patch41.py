from pathlib import Path

JS = (Path(__file__).resolve().parents[1] / "static/offline-work-v2.js").read_text()


def test_offline_menu_requests_secure_lock():
    assert 'window.dispatchEvent(new CustomEvent("ips-offline-v2-request-lock"))' in JS
    assert 'window.addEventListener("ips-offline-v2-request-lock"' in JS


def test_offline_menu_event_calls_existing_secure_lock():
    block = JS[
        JS.index('window.addEventListener("ips-offline-v2-request-lock"'):
        JS.index("function lockForAccountSwitch()")
    ]
    assert "clearUnlockedWorkspace(" in block
    assert "currentKey=null" in JS
    assert "currentSalt=null" in JS
    assert "currentUsername=null" in JS
    assert "vaultData=null" in JS


def test_menu_no_longer_uses_insecure_soft_lock():
    start = JS.index("function buildOfflineCornerMenu")
    end = JS.index("// Start clock when page loads", start)
    menu = JS[start:end]
    assert "Soft lock: hide workspace" not in menu
    assert 'ips-offline-v2-request-lock' in menu
