"""Patch 34 source checks for safe cross-tab session notice validation."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")


def handler_source():
    start = JS.index("const handleRemoteSessionEvent = event => {")
    end = JS.index("\n  const openSessionEventChannel", start)
    return JS[start:end]


def test_unknown_and_non_object_notices_are_ignored():
    block = handler_source()
    assert 'typeof notice !== "object"' in block
    assert '["ips-logout", "ips-vault-open"].includes(notice.type)' in block


def test_notice_requires_positive_safe_integer_timestamp():
    block = handler_source()
    assert "!Number.isSafeInteger(notice.at)" in block
    assert "notice.at <= 0" in block


def test_far_future_timestamp_is_rejected_but_old_logout_is_not_age_filtered():
    block = handler_source()
    assert "notice.at > Date.now() + 5 * 60 * 1000" in block
    assert "notice.at < Date.now()" not in block
    assert "valid so a suspended tab still locks" in block


def test_valid_notice_only_locks_decrypted_memory():
    block = handler_source()
    assert "if (currentKey && vaultData)" in block
    assert "clearUnlockedWorkspace(message);" in block
    assert "indexedDB.deleteDatabase" not in block
    assert "queue = []" not in block
