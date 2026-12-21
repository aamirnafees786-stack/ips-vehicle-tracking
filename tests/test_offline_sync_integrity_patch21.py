"""Patch 21 source-level regression tests for offline sync integrity."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
MIGRATION = (ROOT / "migrations/20261215_offline_sync_operation_types.sql").read_text(encoding="utf-8")
PREFLIGHT = (ROOT / "migrations/20261215_offline_sync_operation_types_preflight.sql").read_text(encoding="utf-8")
POSTFLIGHT = (ROOT / "migrations/20261215_offline_sync_operation_types_postflight.sql").read_text(encoding="utf-8")


def app_allowlist():
    match = re.search(r'if operation_type not in \((.*?)\):\s*\n\s*return jsonify', APP, re.S)
    assert match, "offline_sync_api allowlist not found"
    return re.findall(r'"([a-z_]+)"', match.group(1))


def migration_allowlist():
    match = re.search(
        r'ADD CONSTRAINT offline_sync_operations_operation_type_check\s+'
        r'CHECK \(operation_type IN \((.*?)\)\)\s*;', MIGRATION, re.S | re.I
    )
    assert match, "operation type migration CHECK constraint not found"
    return re.findall(r"'([a-z_]+)'", match.group(1))


def test_database_migration_allowlist_exactly_matches_server_17_operations():
    assert len(app_allowlist()) == 17
    assert migration_allowlist() == app_allowlist()


def test_migration_is_transactional_and_only_changes_operation_type_check():
    assert re.search(r"\bBEGIN\s*;", MIGRATION, re.I)
    assert re.search(r"\bCOMMIT\s*;", MIGRATION, re.I)
    assert "DROP CONSTRAINT IF EXISTS offline_sync_operations_operation_type_check" in MIGRATION
    assert "offline_sync_operations_pkey" not in MIGRATION
    assert "offline_sync_operations_status_check" not in MIGRATION
    assert not re.search(r"\b(DELETE|TRUNCATE)\s+FROM\s+offline_sync_operations", MIGRATION, re.I)


def test_preflight_and_postflight_are_read_only():
    for sql in (PREFLIGHT, POSTFLIGHT):
        assert re.search(r"\bSELECT\b", sql, re.I)
        assert not re.search(r"\b(INSERT|UPDATE|DELETE|ALTER|DROP|TRUNCATE|CREATE)\b", sql, re.I)
    assert "current_database()" in PREFLIGHT
    assert "pg_get_constraintdef" in PREFLIGHT and "pg_get_constraintdef" in POSTFLIGHT


def test_server_validates_uuid_and_rejects_unknown_operation_types():
    block = APP.split('@app.route("/api/offline-sync", methods=["POST"])', 1)[1].split('@app.route', 1)[0]
    assert "uuid.UUID(operation_id)" in block
    assert '"Invalid operation type"' in block
    assert "if not isinstance(data, dict)" in block


def test_idempotency_fingerprint_excludes_reauthentication_secrets():
    assert 'if k not in ("_manager_password", "_new_password")' in APP
    assert 'hashlib.sha256(' in APP
    assert 'json.dumps(fingerprint_data, sort_keys=True' in APP


def test_duplicate_operation_id_is_locked_and_payload_identity_checked():
    assert "ON CONFLICT (operation_id) DO NOTHING" in APP
    assert "WHERE operation_id=?\n                FOR UPDATE" in APP
    assert 'old["username"] != username' in APP
    assert 'old["operation_type"] != operation_type or old["payload_hash"] != payload_hash' in APP
    assert 'return jsonify(result), 409 if old["status"] == "conflict" else 200' in APP


def test_business_change_and_idempotency_result_share_single_transaction():
    start = APP.index('@app.route("/api/offline-sync", methods=["POST"])')
    end = APP.index('@app.route("/api/offline-feature-snapshot", methods=["GET"])', start)
    block = APP[start:end]
    assert "con.execute(\"\"\"\n            INSERT INTO offline_sync_operations" in block
    assert "SET status='completed', result=?::jsonb" in block
    assert "con.commit()" in block
    assert "con.rollback()" in block
    assert '"message": reason}), 500' in block  # v11: exact reason, not generic
    assert "Sync failed. Operation can be retried." not in block


def test_client_keeps_same_operation_id_until_successful_acknowledgement():
    start = JS.index('async function syncQueueCore(manual=false)')
    end = JS.index('// Serialize sync across tabs', start)
    block = JS[start:end]
    assert "operation_id:item.operation_id" in block
    assert 'item.status="Retry"' in block
    assert "vaultData.queue=vaultData.queue.filter(row=>row.operation_id!==item.operation_id)" in block
    assert block.index("if(!response.ok || !result.ok)") < block.index("vaultData.queue=vaultData.queue.filter")
    assert 'Network connection interrupted.' in block  # V39: timeout-aware error


def test_conflict_retry_is_explicit_and_uses_new_operation_id():
    assert 'retry.textContent="Retry Sync"' in JS
    assert 'item.previous_operation_ids=[...(item.previous_operation_ids || []),item.operation_id]' in JS
    assert 'item.operation_id=uid()' in JS
