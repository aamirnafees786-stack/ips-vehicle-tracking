from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text()
HTML = (ROOT / "static/offline-work-v2.html").read_text()
JS = (ROOT / "static/offline-work-v2.js").read_text()
SHELL = (ROOT / "static/offline-work-v2-shell.js").read_text()

EMIRATES = ["Dubai", "Abu Dhabi", "Sharjah", "Ajman", "Umm Al Quwain",
            "Ras Al Khaimah", "Fujairah", "Saudi Arabia", "Qatar",
            "Oman", "Bahrain", "Kuwait"]


def test_vehicle_search_menu_visible_for_admin_and_search_roles():
    # Admin/GM always see VEHICLE SEARCH in the offline corner menu,
    # plus any role that can search/view vehicles.
    assert 'jump("VEHICLE SEARCH", "searchSection",' in JS
    assert '["admin", "GM"].includes(role) || can("search_vehicles")' in JS
    assert 'can("view_all_vehicles") || can("view_vehicle_records")' in JS
    # Bootstrap payload carries the permission; GM has_permission is True.
    assert '"search_vehicles": has_permission("search_vehicles")' in APP
    assert "if role in ADMIN_ROLES:" in APP


def test_search_controls_not_hidden_for_admin():
    assert 'const canSearch=["admin","GM"].includes(role)' in SHELL
    assert 'setHidden("searchButton",canSearch)' in SHELL
    assert 'setHidden("vehicleSearchBlock",canSearch)' in SHELL


def test_emirate_dropdowns_in_offline_forms():
    for fid in ("vo_emirate", "pm_emirate", "sw_emirate"):
        assert f'<select id="{fid}"' in HTML
        assert f'<input id="{fid}"' not in HTML
    # Plate number/code stay manual inputs.
    for fid in ("vo_plate_number", "vo_plate_code", "pm_plate_number",
                "pm_plate_code", "sw_plate_number", "sw_plate_code"):
        assert f'<input id="{fid}"' in HTML


def test_emirate_options_full_online_list_with_fallback():
    # Populated from bootstrap options.emirates, hardcoded online list
    # as fallback, same order as app_postgres.py options.
    assert '["vo_emirate","pm_emirate","sw_emirate"].forEach' in JS
    assert "options.emirates" in JS
    fallback = ",".join(f'"{e}"' for e in EMIRATES)
    assert fallback in JS
    for e in EMIRATES:
        assert f'"{e}"' in APP


def test_emirate_values_still_in_queue_payloads():
    for fid in ("vo_emirate", "pm_emirate", "sw_emirate"):
        assert f'$("{fid}").value.trim()' in JS
