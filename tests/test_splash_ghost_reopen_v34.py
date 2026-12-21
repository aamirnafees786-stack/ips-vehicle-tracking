from pathlib import Path
import json
ROOT=Path(__file__).resolve().parents[1]
APP=(ROOT/"app_postgres.py").read_text()
HTML=(ROOT/"static/offline-work-v2.html").read_text()
SW=(ROOT/"static/service-worker.js").read_text()
MANIFEST=json.loads((ROOT/"static/manifest.webmanifest").read_text())

def test_critical_navy_paint_first():
    assert '<html style="background:#102b46">' in APP
    assert '<style>html,body{background:#102b46!important}' in APP
    assert '<body style="background:#102b46">' in APP
    assert 'id="ips-critical-navy"' in APP
    assert '<html lang="en" style="background:#102b46">' in HTML
    assert '<body style="background:#102b46">' in HTML
    # splash is first element in body both sides
    assert APP.index('<div id="ipsSplash"') < APP.index('<div class="box">')
    assert HTML.index('<div id="ipsSplash"') < HTML.index('<main>')

def test_manifest_navy():
    assert MANIFEST["background_color"]=="#102b46"
    assert MANIFEST["theme_color"]=="#102b46"

def test_ghost_free_phone_transitions():
    for src in (APP,HTML):
        assert "V34 ghost-free transitions" in src
        assert "animation:none!important;transition:none!important" in src
        assert ".ips-corner-menu-panel{box-shadow:none!important;transform:none!important" in src

def test_reopen_closed_flag_and_reload_stays():
    assert 'ips_closed_v1' in APP
    assert 'navType === "reload"' in APP
    assert 'if (wasClosed && !tabSession) { goLogin(); return; }' in APP
    assert 'internalNav' in APP
    assert 'if (remember)' in APP
    # internal navigation (visible pagehide) does not mark closed
    assert 'wasHidden||document.visibilityState==="hidden"' in APP

def test_version_v34():
    assert "20261221-v53" in SW and "20261221-v53" in HTML
    assert "20261221-v33" not in SW
