from pathlib import Path
import ast

ROOT=Path(__file__).parent
APP=(ROOT/"app_postgres.py").read_text()
JS=(ROOT/"static/offline-work.js").read_text()
HTML=(ROOT/"static/offline-work.html").read_text()

def function_source(name):
    tree=ast.parse(APP)
    node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name==name)
    return ast.get_source_segment(APP,node)

def test_offline_payment_update_is_permission_checked_and_idempotent():
    route=function_source("offline_sync_api")
    assert '"payment_update"' in route and 'has_permission("edit_payments")' in route
    assert 'payment_archived' in route and 'payment_updated_offline_sync' in route
    assert 'A payment update reason' in route
    assert '"payment_update"' in JS and 'savePaymentUpdate' in JS
    assert 'paymentUpdateSection' in HTML

def test_offline_bootstrap_exposes_payment_and_condition_permissions():
    route=function_source("offline_bootstrap_api")
    for key in ('edit_payments','view_condition_reports','view_vehicle_photos'):
        assert f'"{key}": has_permission("{key}")' in route

def test_offline_vehicle_details_respect_view_permissions_and_exclude_photo_bytes():
    route=function_source("offline_vehicle_details_api")
    assert 'view_condition_reports' in route and 'guest_valuables' in route
    assert 'photo_bytes IS NOT NULL' in route
    assert 'photo_bytes,' not in route
    assert 'Cache-Control' in route
    assert '/api/offline-vehicle-details' in JS

def test_offline_condition_and_valuables_details_are_encrypted_in_vault():
    assert 'offline_details' in JS
    assert 'condition_reports' in JS
    assert 'guest_valuables' in JS
    assert 'showCachedConditionPhoto' in JS and 'showCachedValuablesPhoto' in JS
    assert 'encryptAndSave()' in JS

def test_offline_payment_update_excludes_local_and_archived_records():
    assert '!String(v.id).startsWith("local-")' in JS
    assert '!v.payment_archived' in JS
    assert 'payment_archived' in function_source('offline_vehicle_cache_api')
