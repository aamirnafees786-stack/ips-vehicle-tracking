from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
APP=(ROOT/'app_postgres.py').read_text()
HTML=(ROOT/'static/offline-work-v2.html').read_text()
SW=(ROOT/'static/service-worker.js').read_text()

def test_version_v58():
    assert '20261222-v58' in HTML and '20261222-v58' in SW
    assert '🟢' in APP or '🟢' in HTML

def test_offline_menu_ancestors_no_contain():
    assert 'main,#workspace .section' not in HTML
    assert 'main,#workspace,.workspace-top,details.ips-corner-menu' in HTML
    assert 'contain:none!important' in HTML

def test_offline_panel_opaque_above_backdrop():
    assert '.ips-menu-backdrop{z-index:1900' in HTML
    seg=HTML[HTML.find('V58 ghost/menu'):]
    assert 'z-index:2100' in seg and 'opacity:1!important' in seg
    assert 'background-color:#fff!important' in seg

def test_online_menu_ancestors_no_contain():
    assert 'body>*{contain:layout paint}' not in APP
    assert '.box,details.ips-corner-menu{contain:none!important' in APP
    seg=APP[APP.find('V58 ghost/menu online'):]
    assert 'opacity:1!important' in seg and 'background-color:#fff!important' in seg

def test_condition_heading_not_duplicate():
    assert '<h4>Receiving Condition / Damage</h4>\n<label>Condition</label>' not in HTML
    assert 'Condition / Damage Type' in HTML
    assert HTML.count('<h4>Receiving Condition / Damage</h4>')==1

def test_clock_scroll_pause_kept():
    js=(ROOT/'static/offline-work-v2.js').read_text()
    assert 'ipsLastScrollAt' in js and '350' in js

JS=(ROOT/'static/offline-work-v2.js').read_text()
def test_admin_items_gates():
    # online: Admin/GM via has_permission/is_gm, Area Manager audit+clear, valet neither
    assert "has_permission('clear_old_data')" in APP
    assert "is_gm() or session.get('role') == 'IPS Area Manager'" in APP
    menu=APP[APP.index('IPS WORKSPACE</a>'):APP.index('⏻ LOGOUT',APP.index('IPS WORKSPACE</a>'))]
    assert menu.index('ADMIN: CLEAR') < menu.index('ADMIN: VIEW AUDIT')
    # bootstrap must send clear_old_data or offline Admin never sees it
    assert '"clear_old_data": has_permission("clear_old_data")' in APP
    # stale vault fallback by role, valet excluded
    assert '["admin","GM","IPS Area Manager"].includes(role)' in JS
    assert '["admin","GM"].includes(role)' in JS

def test_offline_panel_scroll_tap():
    seg=HTML[HTML.find('V58 ghost/menu'):]
    assert 'overflow-y:scroll!important' in seg
    assert 'pointer-events:auto!important' in seg
    assert 'touch-action:pan-y!important' in seg

def test_plate_pill_light():
    assert '#e8f1f8' in HTML and '#e8f1f8' in APP
