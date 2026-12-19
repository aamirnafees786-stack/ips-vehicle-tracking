from pathlib import Path
import re
ROOT=Path(__file__).resolve().parents[1]
def test_v2_route_added_without_replacing_old_route():
    source=(ROOT/'app_postgres.py').read_text()
    assert '@app.route("/offline-work-v2", methods=["GET"])' in source
    assert '@app.route("/offline-work", methods=["GET"])' in source
def test_v2_keeps_existing_secure_vault_namespace():
    js=(ROOT/'static/offline-work-v2.js').read_text()
    assert 'const DB_NAME = "ips_offline_secure_v2"' in js
    assert 'const DB_VERSION = 1' in js
    assert 'const STORE = "vault"' in js
def test_v2_shell_has_all_navigation_groups():
    shell=(ROOT/'static/offline-work-v2-shell.js').read_text()
    # Phase 1 same-look labels
    for label in ['Dashboard','Vehicles','Operations','Management','Sync']:
        assert label in shell
def test_server_permission_snapshot_uses_existing_matrix():
    source=(ROOT/'app_postgres.py').read_text()
    js=(ROOT/'static/offline-work-v2.js').read_text()
    assert '"view_dashboard": has_permission("view_dashboard")' in source
    assert '"view_notifications": has_permission("view_notifications")' in source
    assert 'return !!(config().permissions || {})[name]' in js
    assert 'ROLE_PERMISSION_DEFAULTS' not in js
def test_existing_offline_workflow_handlers_preserved():
    js=(ROOT/'static/offline-work-v2.js').read_text()
    for fn in ['saveReceiving','saveDelivery','savePaymentUpdate','saveCheckout','syncQueue','unlockOrCreate']:
        assert re.search(r'function\s+'+fn+r'\s*\(',js) or re.search(r'const\s+'+fn+r'\s*=',js)
def test_html_uses_v2_assets_and_keeps_existing_form_ids():
    html=(ROOT/'static/offline-work-v2.html').read_text()
    assert 'offline-work-v2.js' in html and 'offline-work-v2-shell.js' in html
    for element_id in ['receiveButton','deliveryButton','checkoutButton','syncButtonBottom','offlinePin']:
        assert f'id="{element_id}"' in html
