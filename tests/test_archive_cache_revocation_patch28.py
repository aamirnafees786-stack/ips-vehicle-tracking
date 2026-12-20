"""Patch 28 regression tests for authoritative archive permission refresh."""
from pathlib import Path
import ast

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")


def function_source(name):
    tree = ast.parse(APP)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    return ast.get_source_segment(APP, node)


def refresh_source():
    start = JS.index("async function refreshFeatureSnapshot()")
    end = JS.index("async function syncQueueCore(manual=false)", start)
    return JS[start:end]


def test_archive_api_requires_authenticated_session_before_database_access():
    block = function_source("offline_archives_api")
    assert block.index('if not session.get("user")') < block.index("con = database()")


def test_archive_api_checks_vehicle_and_payment_permissions_separately():
    block = function_source("offline_archives_api")
    assert 'has_permission("archive_vehicle_records")' in block
    assert 'has_permission("archive_payments")' in block
    assert 'session.get("role") != "Valet Staff"' in block
    assert 'if not can_vehicles and not can_payments' in block


def test_archive_api_returns_only_fields_needed_by_offline_archive_panel():
    block = function_source("offline_archives_api")
    assert '"archived_vehicles": vehicles, "archived_payments": payments' in block
    assert '"permissions": {"archive_vehicle_records": can_vehicles' in block
    assert 'response.headers["Cache-Control"] = "no-store, private"' in block


def test_offline_refresh_always_checks_server_archive_authorization():
    block = refresh_source()
    assert 'fetch("/api/offline-archives", {credentials:"same-origin", cache:"no-store"})' in block
    assert "const archivePerms = config().permissions" not in block
    assert "archiveResponse.status === 403" in block


def test_server_403_is_treated_as_authoritative_denial_not_refresh_failure():
    block = refresh_source()
    denial = block.index("if (archiveResponse.status === 403)")
    denial_end = block.index("} else {", denial)
    denial_block = block[denial:denial_end]
    assert 'archiveData = {archived_vehicles:[], archived_payments:[]}' in denial_block
    assert 'throw new Error("Archive access denied by the server.")' not in block


def test_denied_archive_access_clears_both_previously_cached_archive_collections():
    block = refresh_source()
    assert 'archived_vehicles: archiveData.archived_vehicles || []' in block
    assert 'archived_payments: archiveData.archived_payments || []' in block
    assert '(old.archived_vehicles || [])' not in block
    assert '(old.archived_payments || [])' not in block


def test_archive_snapshot_username_must_match_current_offline_account():
    block = refresh_source()
    assert 'archiveData.username !== currentUsername' in block
    assert 'Offline archive snapshot account mismatch.' in block


def test_archive_refresh_transport_or_server_errors_do_not_silently_reuse_old_rows():
    block = refresh_source()
    assert 'if (!archiveResponse.ok) {' in block
    assert 'error.status = archiveResponse.status' in block
    assert 'archiveData = await archiveResponse.json()' in block
    assert 'archived_vehicles: archiveData.archived_vehicles || []' in block
