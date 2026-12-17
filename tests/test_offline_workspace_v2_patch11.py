from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text()
JS = (ROOT / "static/offline-work-v2.js").read_text()
HTML = (ROOT / "static/offline-work-v2.html").read_text()

def test_audit_snapshot_matches_existing_online_route_access_scope():
    block = APP.split('def offline_feature_snapshot_api():', 1)[1].split('\n\n@app.route', 1)[0]
    assert 'if is_gm() or session.get("role") == "IPS Area Manager":' in block
    assert 'FROM audit_logs' in block
    assert 'ORDER BY id DESC' in block and 'LIMIT 200' in block
    assert 'payload["audit_logs"]' in block

def test_audit_snapshot_contains_only_fields_exposed_by_existing_audit_page():
    block = APP.split('if is_gm() or session.get("role") == "IPS Area Manager":', 1)[1].split('\n\n        # Staff login/logout', 1)[0]
    for field in ('actor_username', 'actor_role', 'action', 'target_type', 'target_id', 'status', 'details', 'created_at'):
        assert field in block

def test_audit_panel_is_role_gated_and_read_only():
    assert 'permissions.is_gm || config().role === "IPS Area Manager"' in JS
    assert 'phase11AuditHistorySection' in JS
    assert 'offlineAuditHistoryRows' in HTML
    section = HTML.split('id="phase11AuditHistorySection"', 1)[1].split('</section>', 1)[0]
    assert '<button' not in section and '<form' not in section

def test_audit_snapshot_is_saved_in_existing_encrypted_feature_snapshot():
    assert 'audit_logs: Array.isArray(data.audit_logs) ? data.audit_logs : []' in JS
    assert 'await encryptAndSave(); renderFeatureSnapshot(); renderPhase5Snapshot();' in JS
