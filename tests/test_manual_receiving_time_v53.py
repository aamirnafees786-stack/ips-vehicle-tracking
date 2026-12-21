"""V53: Manual receiving time alongside Automatic.

Aamir 2026-12-21 23:59: barcode/QR scan ya kisi bhi tareeqe vehicle
add karte hain time automatic aata hai. Kabhi busy hote hain, us
time add nahi kar paate, head copy ticket par likh lete hain kis
time received ki. Baad scan/add par automatic time se original
ticket aur add vehicle time alag ho jata hai. Manual option ho
automatic ke saath.
"""
import importlib.util
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")
DUBAI = ZoneInfo("Asia/Dubai")


def _load_app():
    os.environ.setdefault("IPS_SKIP_SETUP", "1")
    os.environ.setdefault("FLASK_SECRET_KEY", "test-only")
    for k, v in {"IPS_DATABASE_TARGET": "staging",
                 "IPS_STAGING_PROJECT_REF": "stagingref123",
                 "SUPABASE_DB_HOST": "example.invalid",
                 "SUPABASE_DB_PORT": "5432", "SUPABASE_DB_NAME": "postgres",
                 "SUPABASE_DB_USER": "postgres.stagingref123",
                 "SUPABASE_DB_PASSWORD": "test-only",
                 "SESSION_COOKIE_SECURE": "false"}.items():
        os.environ.setdefault(k, v)
    spec = importlib.util.spec_from_file_location(
        "ips_app_v53", ROOT / "app_postgres.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["ips_app_v53"] = module
    spec.loader.exec_module(module)
    return module


def test_version_v53_emoji():
    assert "20261222-v55" in HTML and "20261222-v55" in SW
    assert "🟢 ONLINE" in APP and "🔴 OFFLINE" in APP


def test_online_form_automatic_default_manual_picker():
    assert '<select name="received_time_mode" id="receivedTimeMode"' in APP
    assert '<option value="automatic" selected>Automatic — time now</option>' in APP
    assert '<option value="manual">Manual — time written on ticket</option>' in APP
    assert 'type="datetime-local" name="manual_received_time"' in APP
    assert 'id="manualReceivingTimeWrap" hidden' in APP
    assert "head-copy ticket" in APP
    # scanner ADD NEW VEHICLE lands on this same receiving form
    assert 'window.location.href="/?new_ticket="' in APP
    assert 'scanned_ticket = request.args.get("new_ticket"' in APP


def test_offline_form_same_option_scanner_flow():
    assert '<select id="received_time_mode">' in HTML
    assert '<option value="automatic" selected>Automatic — time now</option>' in HTML
    assert '<option value="manual">Manual — time written on ticket</option>' in HTML
    assert 'type="datetime-local" id="manual_received_time"' in HTML
    assert "head-copy ticket" in HTML
    # offline scanner ADD NEW opens the same receiving form
    assert "openReceivingFromScan" in JS
    assert 'scanAddNewButton' in JS


def test_resolve_receiving_time_rules():
    app = _load_app()
    now = datetime.now(DUBAI)
    manual = (now - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M")
    value, error, is_manual = app.resolve_receiving_time("manual", manual)
    assert (value, error, is_manual) == (manual, "", True)
    # automatic default = now / supplied queued time
    value, error, is_manual = app.resolve_receiving_time("", "", "2026-12-21T20:15")
    assert (value, error, is_manual) == ("2026-12-21T20:15", "", False)
    # manual required + valid + not future + not older than 30 days
    assert "enter the manual" in app.resolve_receiving_time("manual", "")[1]
    assert "not a valid" in app.resolve_receiving_time("manual", "21-12-2026")[1]
    future = (now + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
    assert "cannot be in the future" in app.resolve_receiving_time("manual", future)[1]
    old = (now - timedelta(days=31)).strftime("%Y-%m-%dT%H:%M")
    assert "older than 30 days" in app.resolve_receiving_time("manual", old)[1]
    assert "Automatic or Manual" in app.resolve_receiving_time("later", manual)[1]


def test_online_receive_uses_manual_time_everywhere():
    assert 'request.form.get("received_time_mode", "automatic")' in APP
    assert 'request.form.get("manual_received_time", "")' in APP
    assert '"receiving_time_mode": "manual" if receiving_time_manual else "automatic"' in APP
    # vehicle row + event both store received_time, so records/reports
    # (which read received_time) show the manual ticket time
    assert APP.count("received_time,") >= 3
    assert '"Received Time", "received_time"' in JS or '"Received Time"' in APP


def test_offline_sync_preserves_manual_time():
    # client validates and queues the chosen time
    assert 'received_time_mode:receivedTimeMode' in JS
    assert 'manual_received_time:receivedTimeMode==="manual" ? chosenReceivedTime : ""' in JS
    assert 'received_time:chosenReceivedTime' in JS
    assert "Manual receiving time cannot be in the future." in JS
    assert "older than 30 days" in JS
    # local record shows manual time immediately, before sync
    assert "received_time:chosenReceivedTime," in JS
    # server: manual wins over queued_at, automatic keeps queued time
    assert 'data.get("received_time_mode", "automatic")' in APP
    assert 'data.get("manual_received_time") or data.get("received_time")' in APP
    assert "automatic_value=_automatic" in APP
    assert "return save_conflict(receiving_time_error)" in APP


def test_passkey_previous_look_untouched_v53():
    assert '"/security/passkeys"' in APP
    assert "received_time_mode" not in APP.split("/security/passkeys")[0][-200:]
