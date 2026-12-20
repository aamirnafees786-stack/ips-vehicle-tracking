from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "static/offline-work-v2.html").read_text()
JS = (ROOT / "static/offline-work-v2.js").read_text()
SW = (ROOT / "static/service-worker.js").read_text()
V1_HTML = (ROOT / "static/offline-work.html").read_bytes()
V1_JS = (ROOT / "static/offline-work.js").read_bytes()

def test_v2_parity_dashboard_elements_exist():
    for element_id in (
        "ipsDubaiClockTime", "ipsDubaiClockDate", "offlineCornerMenu",
        "offlineMenuPanel", "menuRefreshBtn", "menuSyncBtn", "menuLockBtn",
        "receiveSection", "deliverySection", "queueSection",
    ):
        assert f'id="{element_id}"' in HTML

def test_v2_menu_uses_scoped_permissions_and_binds_once():
    assert "buildOfflineCornerMenu(permission, config())" in JS
    assert "canPermission(name)" in JS
    assert "panel.innerHTML = items.join" in JS
    assert "data-jump" in JS

def test_v2_asset_versions_are_bumped_together():
    assert "offline-work-v2.js?v=20261219-same-look-v14" in HTML
    assert "offline-work-v2-shell.js?v=20261219-same-look-v14" in HTML
    assert "ips-offline-v2-shell-20261219-same-look-v14" in SW
    assert "v=20261219-same-look-v14" in SW

def test_legacy_v1_workspace_is_preserved():
    assert V1_HTML
    assert V1_JS
