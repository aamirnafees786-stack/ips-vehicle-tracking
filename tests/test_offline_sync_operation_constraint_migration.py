"""Regression tests for the offline_sync_operations operation allowlist migration."""
from pathlib import Path
import re

ROOT = Path(__file__).parent
APP = (ROOT.parent / "app_postgres.py").read_text(encoding="utf-8")
MIGRATION = (ROOT.parent / "migrations/20261215_offline_sync_operation_types.sql").read_text(encoding="utf-8")


def _app_operation_allowlist():
    match = re.search(
        r'if operation_type not in \((.*?)\):\s*\n\s*return jsonify',
        APP,
        re.S,
    )
    assert match, "Could not locate offline_sync_api operation allowlist"
    return re.findall(r'"([a-z_]+)"', match.group(1))


def _migration_operation_allowlist():
    match = re.search(
        r'ADD CONSTRAINT offline_sync_operations_operation_type_check\s+'
        r'CHECK \(operation_type IN \((.*?)\)\)\s*;',
        MIGRATION,
        re.S | re.I,
    )
    assert match, "Migration CHECK constraint not found"
    return re.findall(r"'([a-z_]+)'", match.group(1))


def test_migration_allowlist_matches_application_exactly():
    assert _migration_operation_allowlist() == _app_operation_allowlist()


def test_migration_changes_only_the_operation_type_constraint():
    assert "BEGIN;" in MIGRATION and "COMMIT;" in MIGRATION
    assert "DROP CONSTRAINT IF EXISTS offline_sync_operations_operation_type_check" in MIGRATION
    assert "ADD CONSTRAINT offline_sync_operations_operation_type_check" in MIGRATION
    assert "DROP CONSTRAINT offline_sync_operations_pkey" not in MIGRATION
    assert "DROP CONSTRAINT offline_sync_operations_status_check" not in MIGRATION
    assert "DELETE FROM offline_sync_operations" not in MIGRATION
    assert "TRUNCATE offline_sync_operations" not in MIGRATION


def test_migration_does_not_expand_or_bypass_server_permission_checks():
    assert "has_permission(" in APP
    assert '"Invalid operation type"' in APP
