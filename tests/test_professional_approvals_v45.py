"""V45: Account Approvals + Password Reset Requests professional
(Aamir: dono page normal old version, latest 3D/2D IPS logo colour
matching professional nahi) + plain subpages brand header layer."""
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
APP=(ROOT/"app_postgres.py").read_text(encoding="utf-8")
HTML=(ROOT/"static/offline-work-v2.html").read_text(encoding="utf-8")
SW=(ROOT/"static/service-worker.js").read_text(encoding="utf-8")
APPROVALS=APP[APP.index('def account_approvals():'):APP.index('@app.route("/account_approvals/<int:registration_id>/approve"')]

def test_version_v45_emoji():
    assert "20261221-v53" in HTML and "20261221-v53" in SW
    assert "20261221-v44" not in HTML and "20261221-v44" not in SW
    assert "🟢" in APP and "🔴" in APP

def test_approvals_brand_header_logo():
    assert 'class="brand-header"' in APPROVALS
    assert '/static/ips_logo.png' in APPROVALS
    assert "INTEGRATED PARKING SERVICES" in APPROVALS
    assert "Vehicle Tracking System" in APPROVALS
    assert "border-bottom:4px solid #328342" in APPROVALS
    assert "background:#173e5c" in APPROVALS

def test_approvals_status_pills():
    assert "ips-status-pill ips-status-{{a['status']}}" in APPROVALS
    assert "ips-status-pill ips-status-{{r['status']}}" in APPROVALS
    for cls in ("ips-status-pending","ips-status-approved","ips-status-rejected"):
        assert cls in APPROVALS

def test_approvals_buttons_green_red_navy():
    assert 'class="btn-green">Approve Account' in APPROVALS
    assert 'class="btn-red">Reject Application' in APPROVALS
    assert 'class="btn-green">Approve &amp; Set New Password' in APPROVALS
    assert 'class="btn-red">Reject Request' in APPROVALS
    assert 'class="btn btn-navy" href="/">Back to Dashboard' in APPROVALS
    assert "#075985" not in APPROVALS  # old plain blue gone

def test_approvals_forms_unchanged():
    # redesign only: same actions/fields/security
    assert 'action="/account_approvals/{{a[\'id\']}}/approve"' in APPROVALS
    assert 'action="/account_approvals/password-reset/{{r[\'id\']}}"' in APPROVALS
    assert 'name="new_password"' in APPROVALS and 'minlength="8"' in APPROVALS
    assert 'name="admin_password"' in APPROVALS
    assert "Only the main GM account" in APPROVALS

def test_plain_subpages_brand_header_layer():
    assert "ips-v45-professional" in APP
    assert "ips-v45-brand brand-header" in APP
    for path in ("/admin_accounts","/second_vehicle_approvals",
                 "/archived_payments","/archived_vehicles","/audit_logs",
                 "/clear_vehicle_data","/vehicle_history/","/edit_vehicle/"):
        assert path in APP
    # dashboard/login untouched, no duplicate header
    assert 'request.path not in ("/", "/security/passkeys", "/register")' in APP
    assert '"brand-header" not in html' in APP

def test_subpage_professional_css():
    assert "body.ips-v45-subpage" in APP
    assert 'a[href="/"]' in APP  # Back to Dashboard navy button
    assert "border-left:5px solid #328342" in APP
