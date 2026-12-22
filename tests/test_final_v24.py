import pathlib, re
ROOT = pathlib.Path(__file__).resolve().parents[1]
HTML = (ROOT/"static/offline-work-v2.html").read_text()
JS = (ROOT/"static/offline-work-v2.js").read_text()
SHELL = (ROOT/"static/offline-work-v2-shell.js").read_text()
SW = (ROOT/"static/service-worker.js").read_text()
APP = (ROOT/"app_postgres.py").read_text()

def test_version_v24():
    assert "20261222-v57" in HTML and "20261222-v57" in SW
    assert "20261219-same-look-v23" not in HTML

def test_quick_links_reachable_sections():
    assert 'id="offlineQuickLinksSection"' in HTML
    for target in ["phase7StaffDocumentsSection","phase10StaffActivitySection",
                   "phase11AuditHistorySection","phase14GuestCheckoutHistorySection",
                   "phase15PlateScannerSection","phase13VehicleTimelineSection",
                   "phase12FineCheckSection","phase12MulkiyaSection",
                   "phase19MulkiyaExpirySection","phase9ArchiveSection"]:
        assert f'data-jump="{target}"' in HTML, target
        assert f'id="{target}"' in HTML
    assert 'jump("QUICK LINKS' in JS and "offlineQuickLinksSection" in JS

def test_every_menu_target_exists():
    targets = set(re.findall(r'data-jump="([A-Za-z0-9_]+)"', HTML+JS))
    missing = [t for t in targets if f'id="{t}"' not in HTML]
    assert missing == [], missing

def test_search_activates_and_no_auto_results():
    assert 'activateFor($("searchSection"))' in JS
    assert "const visible = rawQuery ? matches : matches.slice(0, 30);" in JS

def test_shell_gates_rerun_and_back_bar():
    assert "__ipsApplyRoleGates" in SHELL
    assert "ips-back-bar" in SHELL and "popstate" in SHELL
    assert "child.hidden=false" not in SHELL

def test_receiving_optional_and_defaults():
    assert "Guest Valuables declaration is optional" in JS
    assert 'setDefault("plate_category","Private")' in JS
    assert "Self-Parked by Guest" in JS
    assert "Operation Manager" not in HTML

def test_delivery_time_blank_rejected():
    assert 'delivery_hour").value===""' in JS

def test_sync_plain_errors_password_code_savepoint():
    assert "SAVEPOINT ips_sync_op" in APP
    assert "ROLLBACK TO SAVEPOINT ips_sync_op" in APP
    assert '"code": "password_required"' in APP
    assert "Server error syncing" not in APP
    assert "password_required" in JS

def test_setup_creates_sync_tables():
    for table in ["audit_logs","account_registrations","guest_valuables_declarations",
                  "short_time_waiting","hotel_guest_checkouts","vehicle_events"]:
        assert f"CREATE TABLE IF NOT EXISTS" in APP and table in APP

def test_sw_never_caches_login_as_shell():
    assert 'id="lockSection"' in SW
    assert "!response.redirected" in SW
    # V43: server error pages pass through untouched (no splash
    # interception on 502/503/504, which looped on Aamir's phone).
    assert "502,503,504" not in SW
    assert "IPS_STARTUP" not in SW

def test_retry_same_id_and_vault_mutex():
    assert "vaultSaveChain" in JS
    assert 'item.status==="Conflict"' in JS
    assert "queued_at:item.created_at" in JS

def test_pin_confirm_and_case_insensitive():
    assert 'id="offlinePinConfirm"' in HTML
    assert "toLowerCase()===String(currentUsername).toLowerCase()" in JS

def test_reports_security_gate_aligned():
    assert APP.count('has_permission("view_staff_reports") and has_permission("view_all_vehicles")') >= 3
    assert 'permission("view_staff_reports")&&permission("view_all_vehicles")' in JS

def test_no_surrogates_and_real_emoji():
    for text in [APP, JS, HTML, SHELL]:
        text.encode("utf-8")
        assert "\\uD83D" not in text
    assert "🟢" in APP and "🔴" in APP
