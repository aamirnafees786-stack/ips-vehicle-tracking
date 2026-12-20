"""Patch 33 source checks for BroadcastChannel lifecycle across BFCache."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")


def start_source():
    start = JS.index("function start() {")
    end = JS.index('\n  if(!("indexedDB" in window)', start)
    return JS[start:end]


def test_session_channel_is_reopened_after_bfcache_pageshow():
    block = start_source()
    assert "const openSessionEventChannel = () => {" in block
    assert 'new BroadcastChannel("ips-session-events-v1")' in block
    assert 'window.addEventListener("pageshow", () => {' in block
    assert "openSessionEventChannel();" in block


def test_pagehide_closes_channel_and_resets_reference_for_reopen():
    block = start_source()
    assert 'window.addEventListener("pagehide", () => {' in block
    assert "sessionEventChannel.close()" in block
    assert "sessionEventChannel = null;" in block


def test_reopened_channel_keeps_remote_logout_and_vault_open_handler():
    block = start_source()
    assert 'sessionEventChannel.addEventListener("message", handleRemoteSessionEvent)' in block
    assert '["ips-logout", "ips-vault-open"].includes(notice.type)' in block
    assert 'window.addEventListener("storage"' in block


def test_patch33_asset_versions_are_bumped():
    assert "offline-work-v2.js?v=20261219-same-look-v18" in HTML
    assert "offline-work-v2-shell.js?v=20261219-same-look-v18" in HTML
