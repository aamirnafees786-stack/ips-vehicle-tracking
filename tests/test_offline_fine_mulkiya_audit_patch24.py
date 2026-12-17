"""Patch 24 source-level tests for fine-check and Mulkiya workflow boundaries."""
from pathlib import Path
import ast

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")


def function_source(name):
    tree = ast.parse(APP)
    node = next(
        n for n in tree.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name
    )
    return ast.get_source_segment(APP, node)


FINE = function_source("vehicle_fine_check")
MULKIYA = function_source("vehicle_mulkiya")
MULKIYA_FILE = function_source("vehicle_mulkiya_file")
SNAPSHOT = function_source("offline_feature_snapshot_api")


def test_fine_check_requires_login_and_police_permission_before_database_open():
    assert FINE.index('if not session.get("user")') < FINE.index("con = database()")
    assert FINE.index('if not has_permission("police_fine_check")') < FINE.index("con = database()")


def test_fine_check_validates_fixed_statuses_methods_and_required_remarks():
    assert 'allowed_statuses = ("no_fines", "fine_found", "unable_to_check", "review_required")' in FINE
    assert 'allowed_methods = ("vehicle_plate", "traffic_code", "driving_licence", "fine_number")' in FINE
    assert "status not in allowed_statuses or method not in allowed_methods" in FINE
    assert "len(remarks) < 3" in FINE
    assert 'status == "fine_found" and not (details or reference or amount_text)' in FINE


def test_fine_check_does_not_claim_automatic_dubai_police_integration():
    assert "IPS does not connect to or retrieve fine data directly." in FINE
    assert "official_url = " in FINE
    assert "OPEN OFFICIAL DUBAI POLICE SERVICES" in FINE


def test_fine_check_persists_audit_record_and_commits_transaction():
    assert "INSERT INTO vehicle_fine_checks" in FINE
    assert '"vehicle_fine_check_recorded"' in FINE
    assert "con.commit()" in FINE
    assert "con.rollback()" in FINE


def test_offline_fine_check_snapshot_is_read_only_and_permission_gated():
    block = SNAPSHOT[SNAPSHOT.index("# Read-only vehicle fine-check history"):SNAPSHOT.index("# Mulkiya snapshot")]
    assert 'has_permission("police_fine_check")' in block
    assert "SELECT f.id" in block
    assert "ORDER BY f.checked_at DESC, f.id DESC LIMIT 200" in block
    assert "INSERT " not in block and "UPDATE " not in block


def test_offline_fine_check_panel_only_renders_cached_rows_for_authorized_user():
    start = JS.index('const finePanel = $("phase12FineCheckSection")')
    end = JS.index('const mulkiyaPanel = $("phase12MulkiyaSection")', start)
    block = JS[start:end]
    assert 'config().permissions || {}).police_fine_check' in block
    assert "snapshot.vehicle_fine_checks || []" in block
    assert "textContent" in block
    assert "fetch(" not in block
    assert "addQueue(" not in block


def test_mulkiya_page_separates_read_permission_from_upload_permission():
    assert 'request.method == "POST" and not (has_permission("receive_vehicle") or is_gm())' in MULKIYA
    assert 'request.method == "GET" and not (has_permission("view_vehicle_records") or is_gm())' in MULKIYA
    assert 'can_view = has_permission("view_vehicle_photos") or is_gm()' in MULKIYA
    assert 'can_upload = has_permission("receive_vehicle") or is_gm()' in MULKIYA


def test_mulkiya_upload_has_size_mime_signature_and_filename_controls():
    assert "upload.read(10 * 1024 * 1024 + 1)" in MULKIYA
    assert "len(data) > 10 * 1024 * 1024" in MULKIYA
    assert '"application/pdf": data.startswith(b"%PDF-")' in MULKIYA
    assert '"image/jpeg": data.startswith(b"\\xff\\xd8\\xff")' in MULKIYA
    assert '"image/png": data.startswith(b"\\x89PNG\\r\\n\\x1a\\n")' in MULKIYA
    assert 'data[:4] == b"RIFF" and data[8:12] == b"WEBP"' in MULKIYA
    assert "os.path.basename(upload.filename.replace" in MULKIYA


def test_mulkiya_upload_writes_audit_event_before_commit():
    assert "INSERT INTO vehicle_mulkiya_documents" in MULKIYA
    assert '"mulkiya_document_uploaded"' in MULKIYA
    assert "con.commit()" in MULKIYA


def test_mulkiya_document_download_requires_separate_permission_and_no_store_headers():
    assert 'if not (has_permission("view_vehicle_photos") or is_gm())' in MULKIYA_FILE
    assert "SELECT document_bytes, document_mime, document_filename" in MULKIYA_FILE
    assert '"X-Content-Type-Options": "nosniff"' in MULKIYA_FILE
    assert '"Cache-Control": "private, no-store"' in MULKIYA_FILE


def test_offline_mulkiya_snapshot_contains_metadata_not_document_bytes():
    block = SNAPSHOT[SNAPSHOT.index("# Mulkiya snapshot"):SNAPSHOT.index("# Read-only Mulkiya expiry")]
    assert 'has_permission("view_vehicle_records") or is_gm()' in block
    assert "document_filename" in block and "document_mime" in block
    assert "document_bytes" not in block
    assert 'has_permission("view_vehicle_photos") or is_gm()' in block
    assert "mulkiya_document_download_allowed" in block


def test_offline_mulkiya_panel_explains_online_only_download_and_never_fetches_document_bytes():
    start = JS.index('const mulkiyaPanel = $("phase12MulkiyaSection")')
    end = JS.index('const expiryPanel = $("phase19MulkiyaExpirySection")', start)
    block = JS[start:end]
    assert "Document download requires an online connection." in block
    assert "Document metadata only." in block
    assert "fetch(" not in block
    assert "document_bytes" not in block
