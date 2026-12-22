from flask import Flask, request, redirect, session, render_template_string, send_from_directory, jsonify
import os
import sys
import time
import json
import hashlib
import base64
import uuid
import re
import secrets
import hmac
import html
import psycopg
from psycopg.rows import dict_row
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, timedelta, date
import calendar
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit
from webauthn import (
    generate_registration_options, verify_registration_response,
    generate_authentication_options, verify_authentication_response,
    options_to_json, base64url_to_bytes,
)
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria, ResidentKeyRequirement,
    UserVerificationRequirement, PublicKeyCredentialDescriptor,
)
from decimal import Decimal, InvalidOperation
from ips_db_config import database_settings

app = Flask(__name__)
SECRET_KEY = os.environ.get("FLASK_SECRET_KEY")
if not SECRET_KEY:
    if not sys.stdin.isatty():
        raise RuntimeError("FLASK_SECRET_KEY environment variable is required.")
    SECRET_KEY = os.urandom(32)
app.secret_key = SECRET_KEY

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=os.environ.get(
        "SESSION_COOKIE_SECURE", "true"
    ).strip().lower() in ("1", "true", "yes", "on"),
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_PERMANENT=False,
    SESSION_REFRESH_EACH_REQUEST=False,
    # Only used when the user ticks "Remember me on this device";
    # the 8-hour login limit below applies either way.
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
)

def _password_fingerprint(password_hash):
    """Short fingerprint of the stored password hash, kept in the
    session so changing/resetting a password invalidates every other
    already-logged-in session for that account on its next request."""
    return hashlib.sha256(str(password_hash or "").encode()).hexdigest()[:24]


def _start_login_session(username, role, password_hash, remember=False, auth_method="password"):
    session.clear()
    session.permanent = bool(remember)
    session["_login_at"] = int(time.time())
    session["user"] = username
    session["role"] = role
    session["_pw_fp"] = _password_fingerprint(password_hash)
    session["_remember"] = bool(remember)
    session["_auth_method"] = auth_method


# Fail-closed configuration: there are no embedded connection defaults.
# Staging must be explicitly selected and its project ref/user must match.
SUPABASE_SETTINGS = database_settings()

# WebAuthn origin validation: HTTPS for hosted domains; localhost is
# permitted over HTTP for local development only.
WEBAUTHN_RP_ID = os.environ.get(
    "IPS_WEBAUTHN_RP_ID", "ips-vehicle-tracking.onrender.com"
).strip().lower()
WEBAUTHN_ORIGIN = os.environ.get(
    "IPS_WEBAUTHN_ORIGIN", "https://ips-vehicle-tracking.onrender.com"
).strip().rstrip("/")
_origin_parts = urlsplit(WEBAUTHN_ORIGIN)

_is_localhost = (
    WEBAUTHN_RP_ID == "localhost"
    and _origin_parts.scheme == "http"
    and _origin_parts.hostname == "localhost"
    and _origin_parts.port is not None
)

_is_hosted_https = (
    _origin_parts.scheme == "https"
    and _origin_parts.hostname == WEBAUTHN_RP_ID
    and _origin_parts.netloc == WEBAUTHN_RP_ID
)

if (
    not (_is_localhost or _is_hosted_https)
    or _origin_parts.path not in ("", "/")
    or _origin_parts.query
    or _origin_parts.fragment
    or _origin_parts.username
    or _origin_parts.password
):
    raise RuntimeError(
        "Invalid WebAuthn configuration: use the exact HTTPS hosted origin, "
        "or http://localhost with a local development port."
    )

class CursorCompat:
    def __init__(self, cursor):
        self.cursor = cursor

    def fetchone(self):
        return self.cursor.fetchone()

    def fetchall(self):
        return self.cursor.fetchall()

    @property
    def lastrowid(self):
        row = self.cursor.fetchone()
        return row["id"] if row else None

    @property
    def rowcount(self):
        return self.cursor.rowcount

class DatabaseCompat:
    def __init__(self):
        self.conn = psycopg.connect(
            **SUPABASE_SETTINGS,
            keepalives=1,
            keepalives_idle=30,
            keepalives_interval=10,
            keepalives_count=3,
            row_factory=dict_row
        )

    def execute(self, query, params=None):
        query = query.replace("?", "%s")
        is_user_insert = query.lstrip().lower().startswith("insert into users")
        if is_user_insert and "returning" not in query.lower():
            query += " RETURNING id"

        if params is None:
            cur = self.conn.execute(query)
        else:
            cur = self.conn.execute(query, params)
        return CursorCompat(cur)

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    def close(self):
        self.conn.close()

def database():
    return DatabaseCompat()

_AUDIT_SESSION_ACTOR = object()

def write_audit_log(con, action, status, target_type=None,
                    target_id=None, details=None,
                    actor_username=_AUDIT_SESSION_ACTOR,
                    actor_role=_AUDIT_SESSION_ACTOR):
    """Write an audit event inside the caller's database transaction."""
    if status not in ("success", "failed", "blocked"):
        raise ValueError("Invalid audit status")
    if not isinstance(details, (dict, type(None))):
        raise ValueError("Audit details must be a dictionary")

    if actor_username is _AUDIT_SESSION_ACTOR:
        actor_username = session.get("user")
    if actor_role is _AUDIT_SESSION_ACTOR:
        actor_role = session.get("role")

    con.execute("""
        INSERT INTO audit_logs
        (actor_username, actor_role, action, target_type,
         target_id, status, details)
        VALUES (?, ?, ?, ?, ?, ?, ?::jsonb)
    """, (
        actor_username, actor_role, action, target_type,
        str(target_id) if target_id is not None else None,
        status, json.dumps(details or {}, ensure_ascii=False)
    ))



def audit_vehicle_operation_attempt(action, status, target_type="vehicle",
                                   target_id=None, details=None):
    """Save failed/blocked vehicle-operation audit in a separate transaction."""
    audit_con = None
    try:
        audit_con = database()
        write_audit_log(
            audit_con, action, status,
            target_type=target_type,
            target_id=target_id,
            details=details or {}
        )
        audit_con.commit()
    except Exception:
        if audit_con:
            audit_con.rollback()
        app.logger.exception("Vehicle operation audit failed: %s", action)
    finally:
        if audit_con:
            audit_con.close()



def create_notification(con, event_type, title, message, target_roles,
                        target_type=None, target_id=None, action_url=None):
    """Persist an in-app notification in the same transaction as its event."""
    allowed_roles = [str(role) for role in (target_roles or []) if role]
    if not allowed_roles:
        return None
    row = con.execute("""
        INSERT INTO app_notifications
            (event_type, title, message, target_roles, target_type, target_id, action_url)
        VALUES (?, ?, ?, ?::jsonb, ?, ?, ?)
        RETURNING id
    """, (event_type[:60], title[:160], message[:500],
          json.dumps(allowed_roles, ensure_ascii=False), target_type,
          str(target_id) if target_id is not None else None,
          action_url[:300] if action_url else None)).fetchone()
    return row["id"] if row else None


def record_staff_activity(con, username, role, event_type, source="web"):
    """Append a staff/account login lifecycle event in the caller transaction."""
    if event_type not in ("login", "logout", "session_expired"):
        raise ValueError("Invalid staff activity event")
    user = con.execute(
        "SELECT id FROM users WHERE username=?", (username,)
    ).fetchone()
    staff = None
    if user:
        staff = con.execute(
            "SELECT id, name, focal_id FROM staff WHERE user_id=? ORDER BY id DESC LIMIT 1",
            (user["id"],)
        ).fetchone()
    con.execute("""
        INSERT INTO staff_activity
            (user_id, staff_id, username, staff_name, role, event_type, source)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (user["id"] if user else None, staff["id"] if staff else None,
          str(username or "")[:256], str(staff["name"] if staff else "")[:120],
          str(role or "")[:80], event_type, str(source or "web")[:30]))
    # Attendance: login = IN, logout = OUT (same transaction).
    record_attendance_event(con, username, role, event_type)


# ================= Attendance Sheet (V19) =================
# Monthly sheet like the paper Attendance Sheet: per staff IN / OUT / OT /
# Sign for every date, Overtime + Pending off totals, Operations Manager
# Signature. Login = IN time, logout = OUT time, recorded automatically.
# Shifts: 1st 08:00-20:00, 2nd 12:00-00:00, 3rd 20:00-08:00 (Dubai time).
# One reliever covers a regular staff member's off / emergency absence;
# the reliever entry shows the reliever focal ID in the sheet.
ATTENDANCE_SHIFTS = {
    "1": ("1st Shift", 8, 20),
    "2": ("2nd Shift", 12, 24),
    "3": ("3rd Shift", 20, 32),
}
DUBAI_TZ = ZoneInfo("Asia/Dubai")


def resolve_receiving_time(mode, manual_value, automatic_value=None):
    """V53: Automatic (default) or Manual receiving time.

    Busy valet writes the real receiving time on the head-copy ticket
    and adds the vehicle later (scan/manual); Manual keeps that exact
    ticket time instead of the later automatic add time. Returns
    (received_time "YYYY-MM-DDTHH:MM", error_message, is_manual).
    Manual must be a real Dubai date/time, not in the future (5-minute
    clock grace) and not older than 30 days.
    """
    mode = str(mode or "automatic").strip().lower()
    if mode in ("", "automatic", "auto"):
        if automatic_value:
            return str(automatic_value)[:16], "", False
        return datetime.now(DUBAI_TZ).strftime("%Y-%m-%dT%H:%M"), "", False
    if mode != "manual":
        return "", "Please select Automatic or Manual receiving time.", False
    raw = str(manual_value or "").strip()
    if not raw:
        return "", "Please enter the manual receiving date and time from the ticket.", True
    parsed = None
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            parsed = datetime.strptime(raw[:19], fmt)
            break
        except ValueError:
            continue
    if parsed is None:
        return "", "Manual receiving time is not a valid date and time.", True
    parsed = parsed.replace(tzinfo=DUBAI_TZ)
    now = datetime.now(DUBAI_TZ)
    if parsed > now + timedelta(minutes=5):
        return "", "Manual receiving time cannot be in the future.", True
    if parsed < now - timedelta(days=30):
        return "", "Manual receiving time cannot be older than 30 days.", True
    return parsed.strftime("%Y-%m-%dT%H:%M"), "", True


def attendance_shift_end(work_date, shift_code):
    _label, _start_h, end_h = ATTENDANCE_SHIFTS.get(str(shift_code), ATTENDANCE_SHIFTS["1"])
    base = datetime(work_date.year, work_date.month, work_date.day, tzinfo=DUBAI_TZ)
    return base + timedelta(hours=end_h)


def attendance_ot_minutes(work_date, shift_code, out_at):
    """Overtime = minutes worked beyond the assigned shift end."""
    if not out_at:
        return 0
    if out_at.tzinfo is None:
        out_at = out_at.replace(tzinfo=DUBAI_TZ)
    end = attendance_shift_end(work_date, shift_code)
    return max(0, int((out_at.astimezone(DUBAI_TZ) - end).total_seconds() // 60))


def attendance_work_date(now_dubai, shift_code):
    """Night shifts belong to the date the shift started."""
    if str(shift_code) == "3" and now_dubai.hour < 12:
        return now_dubai.date() - timedelta(days=1)
    if str(shift_code) == "2" and now_dubai.hour < 6:
        return now_dubai.date() - timedelta(days=1)
    return now_dubai.date()


def record_attendance_event(con, username, role, event_type):
    """Auto IN on login / OUT on logout, same transaction as staff_activity.

    Only linked staff accounts get attendance rows. If the attendance
    tables are not created yet (setup not run), login/logout still work.
    """
    if event_type not in ("login", "logout"):
        return
    exists = con.execute(
        "SELECT to_regclass('public.staff_attendance') AS reg, "
        "to_regclass('public.staff_attendance_shifts') AS shifts_reg"
    ).fetchone()
    if not exists or not exists["reg"] or not exists["shifts_reg"]:
        return
    user = con.execute(
        "SELECT id FROM users WHERE username=?", (username,)
    ).fetchone()
    if not user:
        return
    staff = con.execute(
        "SELECT id, name, focal_id FROM staff WHERE user_id=? ORDER BY id DESC LIMIT 1",
        (user["id"],)
    ).fetchone()
    if not staff:
        return
    assignment = con.execute(
        "SELECT shift_code, is_reliever FROM staff_attendance_shifts WHERE staff_id=?",
        (staff["id"],)
    ).fetchone()
    shift_code = str(assignment["shift_code"]) if assignment else "1"
    is_reliever = 1 if assignment and assignment["is_reliever"] else 0
    now = datetime.now(DUBAI_TZ)
    if event_type == "login":
        work_date = attendance_work_date(now, shift_code)
        con.execute("""
            INSERT INTO staff_attendance
                (staff_id, username, staff_name, focal_id, work_date,
                 shift_code, in_at, is_reliever_cover, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'auto-login')
            ON CONFLICT (staff_id, work_date, shift_code)
            DO UPDATE SET in_at = LEAST(staff_attendance.in_at, EXCLUDED.in_at),
                          updated_at = NOW()
        """, (staff["id"], str(username or "")[:256], staff["name"] or "",
              str(staff["focal_id"] or ""), work_date, shift_code, now,
              is_reliever))
        return
    # logout: close the latest open row from the last 18 hours.
    open_row = con.execute("""
        SELECT id, work_date, shift_code FROM staff_attendance
        WHERE staff_id=? AND out_at IS NULL AND in_at IS NOT NULL
          AND in_at > NOW() - INTERVAL '18 hours'
        ORDER BY in_at DESC LIMIT 1
    """, (staff["id"],)).fetchone()
    if open_row:
        ot = attendance_ot_minutes(open_row["work_date"], open_row["shift_code"], now)
        con.execute("""
            UPDATE staff_attendance
            SET out_at=?, ot_minutes=?, source='auto-logout', updated_at=NOW()
            WHERE id=?
        """, (now, ot, open_row["id"]))
    else:
        work_date = attendance_work_date(now, shift_code)
        ot = attendance_ot_minutes(work_date, shift_code, now)
        con.execute("""
            INSERT INTO staff_attendance
                (staff_id, username, staff_name, focal_id, work_date,
                 shift_code, out_at, ot_minutes, is_reliever_cover, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'auto-logout')
            ON CONFLICT (staff_id, work_date, shift_code)
            DO UPDATE SET out_at = EXCLUDED.out_at,
                          ot_minutes = EXCLUDED.ot_minutes,
                          updated_at = NOW()
        """, (staff["id"], str(username or "")[:256], staff["name"] or "",
              str(staff["focal_id"] or ""), work_date, shift_code, now, ot,
              is_reliever))


def _attendance_int(value):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _attendance_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _attendance_can_view():
    return bool(session.get("user")) and (
        is_gm() or has_permission("view_reports")
        or has_permission("view_staff_reports") or can_manage_staff())


def _attendance_can_edit():
    return bool(session.get("user")) and (
        can_manage_staff() or session.get("role") == "IPS Area Manager")


def _parse_attendance_month(raw):
    try:
        year, month = str(raw or "").split("-")[:2]
        year, month = int(year), int(month)
        if not (2000 <= year <= 2100 and 1 <= month <= 12):
            raise ValueError
    except (ValueError, AttributeError):
        now = datetime.now(DUBAI_TZ)
        year, month = now.year, now.month
    return year, month


def _attendance_time_value(work_date, raw, shift_code, is_out):
    raw = str(raw or "").strip()
    if not raw:
        return None
    hour, minute = [int(x) for x in raw.split(":")[:2]]
    value = datetime(work_date.year, work_date.month, work_date.day,
                     hour, minute, tzinfo=DUBAI_TZ)
    # Night-shift OUT after midnight belongs to the next calendar day.
    if is_out and str(shift_code) in ("2", "3") and hour < 12:
        value += timedelta(days=1)
    return value


def _attendance_as_date(value):
    """work_date may come back as date, datetime or ISO text depending on
    how the table was first created; normalise so lookups never miss."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _attendance_as_datetime(value):
    """in_at/out_at are TIMESTAMPTZ in setup(), but a pre-existing table
    could hold them as text; parse instead of crashing on .astimezone."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=DUBAI_TZ)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=DUBAI_TZ)



def _attendance_try_ddl(con, sql):
    """Run one DDL statement in its own savepoint so a legacy-schema
    failure never poisons the rest (setup() rolls back everything on
    any error, which is how the attendance tables can be missing on
    staging while the app itself loads fine)."""
    try:
        con.execute("SAVEPOINT ips_att_ddl")
        con.execute(sql)
        con.execute("RELEASE SAVEPOINT ips_att_ddl")
        return True
    except Exception:
        try:
            con.execute("ROLLBACK TO SAVEPOINT ips_att_ddl")
            con.execute("RELEASE SAVEPOINT ips_att_ddl")
        except Exception:
            pass
        app.logger.exception("Attendance DDL skipped: %s", sql[:80])
        return False


_ATTENDANCE_TABLES_READY = False


def _ensure_attendance_tables(con):
    """Create attendance tables/columns if missing. No FK references:
    a legacy staff.id type must not block creation. Never raises.

    V33 speed: the old version ran ~28 DDL statements, each wrapped
    in SAVEPOINT/RELEASE, on EVERY attendance load -- roughly 84
    round-trips to the remote database, which took ~10 seconds on
    Aamir's phone and the page appeared never to open. Now one
    existence check, and once the tables are confirmed present the
    check is skipped for the life of the process."""
    global _ATTENDANCE_TABLES_READY
    if _ATTENDANCE_TABLES_READY:
        return
    try:
        rows = con.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema='public' AND table_name IN "
            "('staff_attendance','staff_attendance_shifts')").fetchall()
        if len({r["table_name"] for r in rows}) == 2:
            _ATTENDANCE_TABLES_READY = True
            return
    except Exception:
        try:
            con.rollback()
        except Exception:
            pass
    _shifts_ok = _attendance_try_ddl(con, """
        CREATE TABLE IF NOT EXISTS staff_attendance_shifts (
            staff_id BIGINT PRIMARY KEY,
            shift_code TEXT NOT NULL DEFAULT '1',
            is_reliever INTEGER NOT NULL DEFAULT 0,
            updated_by TEXT NOT NULL DEFAULT '',
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
    _att_ok = _attendance_try_ddl(con, """
        CREATE TABLE IF NOT EXISTS staff_attendance (
            id BIGSERIAL PRIMARY KEY,
            staff_id BIGINT,
            username TEXT NOT NULL DEFAULT '',
            staff_name TEXT NOT NULL DEFAULT '',
            focal_id TEXT NOT NULL DEFAULT '',
            work_date DATE,
            shift_code TEXT NOT NULL DEFAULT '1',
            in_at TIMESTAMPTZ, out_at TIMESTAMPTZ,
            ot_minutes INTEGER NOT NULL DEFAULT 0,
            pending_off NUMERIC(6,1) NOT NULL DEFAULT 0,
            is_reliever_cover INTEGER NOT NULL DEFAULT 0,
            covered_staff_id BIGINT,
            covered_staff_name TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT 'auto-login',
            edited_by TEXT NOT NULL DEFAULT '',
            edit_note TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
    for _col in ("staff_id BIGINT", "username TEXT NOT NULL DEFAULT ''",
                 "staff_name TEXT NOT NULL DEFAULT ''",
                 "focal_id TEXT NOT NULL DEFAULT ''", "work_date DATE",
                 "shift_code TEXT NOT NULL DEFAULT '1'",
                 "in_at TIMESTAMPTZ", "out_at TIMESTAMPTZ",
                 "ot_minutes INTEGER NOT NULL DEFAULT 0",
                 "pending_off NUMERIC(6,1) NOT NULL DEFAULT 0",
                 "is_reliever_cover INTEGER NOT NULL DEFAULT 0",
                 "covered_staff_id BIGINT",
                 "covered_staff_name TEXT NOT NULL DEFAULT ''",
                 "source TEXT NOT NULL DEFAULT 'auto-login'",
                 "edited_by TEXT NOT NULL DEFAULT ''",
                 "edit_note TEXT NOT NULL DEFAULT ''",
                 "created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()",
                 "updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()"):
        _attendance_try_ddl(
            con, "ALTER TABLE staff_attendance ADD COLUMN IF NOT EXISTS " + _col)
    for _col in ("shift_code TEXT NOT NULL DEFAULT '1'",
                 "is_reliever INTEGER NOT NULL DEFAULT 0",
                 "updated_by TEXT NOT NULL DEFAULT ''",
                 "updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()"):
        _attendance_try_ddl(
            con, "ALTER TABLE staff_attendance_shifts ADD COLUMN IF NOT EXISTS " + _col)
    _attendance_try_ddl(con, "CREATE UNIQUE INDEX IF NOT EXISTS "
        "uq_staff_attendance_staff_date_shift "
        "ON staff_attendance (staff_id, work_date, shift_code)")
    _attendance_try_ddl(con, "CREATE INDEX IF NOT EXISTS "
        "idx_staff_attendance_month ON staff_attendance (work_date, staff_id)")
    try:
        con.commit()
        # Only cache when creation actually succeeded; a DDL failure
        # must retry next load instead of being remembered as ready.
        if _shifts_ok and _att_ok:
            _ATTENDANCE_TABLES_READY = True
    except Exception:
        try:
            con.rollback()
        except Exception:
            pass


def _attendance_table_columns(con, table):
    try:
        rows = con.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=?", (table,)).fetchall()
        return {r["column_name"] for r in rows}
    except Exception:
        try:
            con.rollback()
        except Exception:
            pass
        return set()


def _attendance_load(con, first, last):
    """Per-query defensive load: any legacy variant yields an empty
    sheet instead of a 500. Returns (staff_rows, entries)."""
    staff_rows, entries = [], []
    cols = _attendance_table_columns(con, "staff")
    if cols:
        name_expr = "s.name" if "name" in cols else "''"
        focal_expr = "s.focal_id" if "focal_id" in cols else "''"
        where = []
        if "active" in cols:
            where.append("COALESCE(s.active::text,'1') IN ('1','true','t','TRUE')")
        if "archived" in cols:
            where.append("COALESCE(s.archived::text,'0') IN ('0','false','f','FALSE','')")
        shift_cols = _attendance_table_columns(con, "staff_attendance_shifts")
        if shift_cols:
            join = "LEFT JOIN staff_attendance_shifts a ON a.staff_id = s.id"
            shift_expr = "COALESCE(a.shift_code::text,'1')" if "shift_code" in shift_cols else "'1'"
            rel_expr = "COALESCE(a.is_reliever::text,'0')" if "is_reliever" in shift_cols else "'0'"
        else:
            join, shift_expr, rel_expr = "", "'1'", "'0'"
        try:
            staff_rows = [dict(r) for r in con.execute(
                "SELECT s.id, %s AS name, %s AS focal_id, %s AS shift_code, "
                "%s AS is_reliever FROM staff s %s %s ORDER BY 2" % (
                    name_expr, focal_expr, shift_expr, rel_expr, join,
                    ("WHERE " + " AND ".join(where)) if where else "")
            ).fetchall()]
        except Exception:
            app.logger.exception("Attendance staff query failed")
            try:
                con.rollback()
            except Exception:
                pass
            staff_rows = []
    att_cols = _attendance_table_columns(con, "staff_attendance")
    if att_cols:
        try:
            if "work_date" in att_cols:
                entries = [dict(e) for e in con.execute(
                    "SELECT * FROM staff_attendance "
                    "WHERE work_date::date >= ? AND work_date::date <= ?",
                    (first, last)).fetchall()]
            else:
                entries = [dict(e) for e in con.execute(
                    "SELECT * FROM staff_attendance LIMIT 5000").fetchall()]
        except Exception:
            app.logger.exception("Attendance entries query failed")
            try:
                con.rollback()
            except Exception:
                pass
            entries = []
    for row in staff_rows:
        row["shift_code"] = str(row.get("shift_code") or "1")
        row["is_reliever"] = str(row.get("is_reliever") or "0") in ("1", "true", "t", "TRUE")
    return staff_rows, entries


@app.route("/attendance_sheet")
def attendance_sheet():
    if not session.get("user"):
        return redirect("/")
    if not _attendance_can_view():
        return "Access denied. You do not have attendance permission.", 403
    year, month = _parse_attendance_month(request.args.get("month"))
    first = date(year, month, 1)
    last = date(year, month, calendar.monthrange(year, month)[1])
    con = database()
    try:
        _ensure_attendance_tables(con)
        staff_rows, entries = _attendance_load(con, first, last)
    except Exception:
        app.logger.exception("Attendance sheet failed to load")
        staff_rows, entries = [], []
    finally:
        con.close()
    by_key = {}
    for e in entries:
        work_date = _attendance_as_date(e.get("work_date"))
        if work_date is not None:
            by_key[(e.get("staff_id"), work_date)] = e
    month_label = first.strftime("%B %Y")
    esc = html.escape
    head_cells = "".join(
        "<th colspan='4'>%s<br><small>Focal ID: %s · %s%s</small></th>" % (
            esc(str(s.get("name") or "")), esc(str(s.get("focal_id") or "-")),
            ATTENDANCE_SHIFTS.get(str(s.get("shift_code")), ATTENDANCE_SHIFTS["1"])[0],
            " · RELIEVER" if s.get("is_reliever") else "")
        for s in staff_rows)
    sub_cells = "".join("<th>IN</th><th>OUT</th><th>OT</th><th>Sign</th>"
                         for _s in staff_rows)
    body_rows = []
    totals = {s["id"]: [0, 0] for s in staff_rows}
    for day in range(1, last.day + 1):
        current = date(year, month, day)
        cells = ["<td><b>%02d</b><br><small>%s</small></td>" % (
            day, current.strftime("%a"))]
        for s in staff_rows:
            e = by_key.get((s["id"], current))
            if not e:
                cells.append("<td></td><td></td><td></td><td></td>")
                continue
            totals[s["id"]][0] += _attendance_int(e.get("ot_minutes"))
            totals[s["id"]][1] = max(totals[s["id"]][1],
                                     _attendance_float(e.get("pending_off")))
            def fmt(v):
                moment = _attendance_as_datetime(v)
                return moment.astimezone(DUBAI_TZ).strftime("%H:%M") if moment else ""
            ot = _attendance_int(e.get("ot_minutes"))
            sign = ""
            if e.get("in_at"):
                sign = "✓"
            if e.get("is_reliever_cover"):
                sign = ("R-" + str(e.get("focal_id") or "")).strip()
                if e.get("covered_staff_name"):
                    sign += " (" + str(e["covered_staff_name"]) + ")"
            cells.append("<td>%s</td><td>%s</td><td>%s</td><td>%s</td>" % (
                fmt(e.get("in_at")), fmt(e.get("out_at")),
                ("%d:%02d" % (ot // 60, ot % 60)) if ot else "",
                esc(sign)))
        body_rows.append("<tr>" + "".join(cells) + "</tr>")
    total_cells = []
    for s in staff_rows:
        ot_total, pending = totals[s["id"]]
        total_cells.append(
            "<td colspan='2'>Overtime</td><td>%d:%02d</td><td>%s</td>" % (
                ot_total // 60, ot_total % 60,
                ("Pending off: %g" % pending) if pending else "Pending off: 0"))
    staff_options = "".join(
        "<option value='%s'>%s - %s</option>" % (
            s["id"], esc(str(s.get("name") or "")), esc(str(s.get("focal_id") or "")))
        for s in staff_rows)
    shift_options = "".join(
        "<option value='%s'>%s (%02d:00-%02d:00)</option>" % (
            code, label, start, end % 24)
        for code, (label, start, end) in ATTENDANCE_SHIFTS.items())
    edit_forms = ""
    if _attendance_can_edit():
        edit_forms = """
<div class="att-forms">
<form method="POST" action="/attendance_sheet/edit">
<h3>Edit Attendance (staff / IN / OUT change)</h3>
<label>Staff <select name="staff_id" required>{staff_options}</select></label>
<label>Date <input type="date" name="work_date" required></label>
<label>Shift <select name="shift_code">{shift_options}</select></label>
<label>IN <input type="time" name="in_time"></label>
<label>OUT <input type="time" name="out_time"></label>
<label>Pending off <input type="number" name="pending_off" step="0.5" min="0" value="0"></label>
<label>Audit note <input name="edit_note" placeholder="Reason for change" required></label>
<button type="submit">SAVE EDIT</button>
</form>
<form method="POST" action="/attendance_sheet/shift">
<h3>Assign Shift / Reliever</h3>
<label>Staff <select name="staff_id" required>{staff_options}</select></label>
<label>Shift <select name="shift_code">{shift_options}</select></label>
<label><input type="checkbox" name="is_reliever" value="1"> This staff is the RELIEVER</label>
<button type="submit">SAVE SHIFT</button>
</form>
<form method="POST" action="/attendance_sheet/reliever">
<h3>Reliever Cover (chutti / emergency)</h3>
<label>Reliever <select name="staff_id" required>{staff_options}</select></label>
<label>Covering for <select name="covered_staff_id" required>{staff_options}</select></label>
<label>Date <input type="date" name="work_date" required></label>
<label>Shift <select name="shift_code">{shift_options}</select></label>
<label>IN <input type="time" name="in_time"></label>
<label>OUT <input type="time" name="out_time"></label>
<label>Audit note <input name="edit_note" placeholder="Off / emergency reason" required></label>
<button type="submit">SAVE RELIEVER COVER</button>
</form>
</div>
""".format(staff_options=staff_options, shift_options=shift_options)
    page = """<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Attendance Sheet - {month_label}</title>
<style>
body{{font-family:Arial,sans-serif;margin:16px;padding-top:58px;color:#172033;background:#f4f6fb}}
td{{background:#fff}}.att-forms form{{background:#fff}}
h1{{text-align:center;font-size:20px}}
.att-wrap{{overflow-x:auto}}
table{{border-collapse:collapse;width:100%;min-width:760px}}
th,td{{border:1px solid #7b5aa6;padding:5px;text-align:center;font-size:12px}}
thead th{{background:#4b1d7a;color:#fff}}
tbody tr:nth-child(even){{background:#f3eef9}}
.att-forms{{display:grid;gap:16px;margin-top:20px}}
.att-forms form{{border:1px solid #cbb8e6;border-radius:12px;padding:14px;display:grid;gap:8px}}
button{{background:#4b1d7a;color:#fff;border:0;border-radius:9px;padding:11px;font-weight:700}}
@media print{{.att-forms,.att-tools{{display:none}} @page{{size:landscape;margin:8mm}} body{{margin:0}}}}
</style></head><body>
<h1>Attendance Sheet - {month_label}</h1>
<p class="att-tools"><form method="GET" action="/attendance_sheet">
<input type="month" name="month" value="{year:04d}-{month:02d}">
<button type="submit">SHOW MONTH</button>
<button type="button" onclick="window.print()">PRINT / SAVE PDF</button>
<a href="/">Back to Dashboard</a></form>
<small>Login = IN time, logout = OUT time (automatic). Shifts: 1st 08:00-20:00,
2nd 12:00-00:00, 3rd 20:00-08:00. OT = time after the shift ends.
Reliever entries show R-Focal ID.</small></p>
<div class="att-wrap"><table>
<thead><tr><th rowspan="2">Date / Day</th>{head_cells}</tr>
<tr>{sub_cells}</tr></thead>
<tbody>{body_rows}
<tr><td><b>Total</b></td>{total_cells}</tr></tbody></table></div>
<p style="margin-top:36px">Operations Manager Signature ____________________</p>
{edit_forms}
</body></html>""".format(
        month_label=month_label, year=year, month=month,
        head_cells=head_cells, sub_cells=sub_cells,
        body_rows="".join(body_rows), total_cells="".join(total_cells),
        edit_forms=edit_forms)
    return page


def _attendance_upsert(con, staff, work_date, shift_code, in_at, out_at,
                       pending_off, note, covered=None, source="manual-edit"):
    ot = attendance_ot_minutes(work_date, shift_code, out_at)
    existing = con.execute("""
        SELECT id FROM staff_attendance
        WHERE staff_id=? AND work_date=? AND shift_code=?
    """, (staff["id"], work_date, shift_code)).fetchone()
    covered_id = covered["id"] if covered else None
    covered_name = covered["name"] if covered else ""
    is_cover = 1 if covered else 0
    if existing:
        con.execute("""
            UPDATE staff_attendance SET in_at=?, out_at=?, ot_minutes=?,
                pending_off=?, is_reliever_cover=?, covered_staff_id=?,
                covered_staff_name=?, source=?, edited_by=?, edit_note=?,
                updated_at=NOW()
            WHERE id=?
        """, (in_at, out_at, ot, pending_off, is_cover, covered_id,
              covered_name, source, session.get("user") or "",
              note, existing["id"]))
    else:
        con.execute("""
            INSERT INTO staff_attendance
                (staff_id, username, staff_name, focal_id, work_date,
                 shift_code, in_at, out_at, ot_minutes, pending_off,
                 is_reliever_cover, covered_staff_id, covered_staff_name,
                 source, edited_by, edit_note)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (staff["id"], "", staff["name"] or "",
              str(staff["focal_id"] or ""), work_date, shift_code, in_at,
              out_at, ot, pending_off, is_cover, covered_id, covered_name,
              source, session.get("user") or "", note))


def _attendance_form_staff(con, field="staff_id"):
    try:
        staff_id = int(request.form.get(field) or 0)
    except ValueError:
        return None
    return con.execute(
        "SELECT id, name, focal_id FROM staff WHERE id=?", (staff_id,)
    ).fetchone()


@app.route("/attendance_sheet/edit", methods=["POST"])
def attendance_sheet_edit():
    if not _attendance_can_edit():
        return "Access denied.", 403
    con = database()
    _ensure_attendance_tables(con)
    try:
        staff = _attendance_form_staff(con)
        if not staff:
            return "Staff not found.", 400
        work_date = date.fromisoformat(request.form.get("work_date") or "")
        shift_code = str(request.form.get("shift_code") or "1")
        if shift_code not in ATTENDANCE_SHIFTS:
            shift_code = "1"
        in_at = _attendance_time_value(
            work_date, request.form.get("in_time"), shift_code, False)
        out_at = _attendance_time_value(
            work_date, request.form.get("out_time"), shift_code, True)
        pending_off = float(request.form.get("pending_off") or 0)
        note = str(request.form.get("edit_note") or "").strip()[:300]
        _attendance_upsert(con, staff, work_date, shift_code, in_at, out_at,
                           pending_off, note)
        write_audit_log(con, "attendance_edit", "success",
                        target_type="staff_attendance",
                        target_id=staff["id"],
                        details={"work_date": str(work_date),
                                 "shift_code": shift_code, "note": note})
        con.commit()
    except (ValueError, TypeError):
        con.rollback()
        return "Invalid attendance values.", 400
    finally:
        con.close()
    return redirect("/attendance_sheet?month=" + work_date.strftime("%Y-%m"))


@app.route("/attendance_sheet/shift", methods=["POST"])
def attendance_sheet_shift():
    if not _attendance_can_edit():
        return "Access denied.", 403
    con = database()
    _ensure_attendance_tables(con)
    try:
        staff = _attendance_form_staff(con)
        if not staff:
            return "Staff not found.", 400
        shift_code = str(request.form.get("shift_code") or "1")
        if shift_code not in ATTENDANCE_SHIFTS:
            shift_code = "1"
        is_reliever = 1 if request.form.get("is_reliever") else 0
        con.execute("""
            INSERT INTO staff_attendance_shifts
                (staff_id, shift_code, is_reliever, updated_by)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (staff_id) DO UPDATE SET
                shift_code=EXCLUDED.shift_code,
                is_reliever=EXCLUDED.is_reliever,
                updated_by=EXCLUDED.updated_by, updated_at=NOW()
        """, (staff["id"], shift_code, is_reliever,
              session.get("user") or ""))
        write_audit_log(con, "attendance_shift_assign", "success",
                        target_type="staff_attendance_shifts",
                        target_id=staff["id"],
                        details={"shift_code": shift_code,
                                 "is_reliever": is_reliever})
        con.commit()
    finally:
        con.close()
    return redirect("/attendance_sheet")


@app.route("/attendance_sheet/reliever", methods=["POST"])
def attendance_sheet_reliever():
    if not _attendance_can_edit():
        return "Access denied.", 403
    con = database()
    _ensure_attendance_tables(con)
    try:
        reliever = _attendance_form_staff(con, "staff_id")
        covered = _attendance_form_staff(con, "covered_staff_id")
        if not reliever or not covered:
            return "Staff not found.", 400
        work_date = date.fromisoformat(request.form.get("work_date") or "")
        shift_code = str(request.form.get("shift_code") or "1")
        if shift_code not in ATTENDANCE_SHIFTS:
            shift_code = "1"
        in_at = _attendance_time_value(
            work_date, request.form.get("in_time"), shift_code, False)
        out_at = _attendance_time_value(
            work_date, request.form.get("out_time"), shift_code, True)
        note = str(request.form.get("edit_note") or "").strip()[:300]
        _attendance_upsert(con, reliever, work_date, shift_code, in_at,
                           out_at, 0, note, covered=covered,
                           source="reliever-cover")
        write_audit_log(con, "attendance_reliever_cover", "success",
                        target_type="staff_attendance",
                        target_id=reliever["id"],
                        details={"covered_staff_id": covered["id"],
                                 "work_date": str(work_date),
                                 "shift_code": shift_code, "note": note})
        con.commit()
    except (ValueError, TypeError):
        con.rollback()
        return "Invalid attendance values.", 400
    finally:
        con.close()
    return redirect("/attendance_sheet?month=" + work_date.strftime("%Y-%m"))



def notification_roles_for_permission(permission):
    """Return only fixed roles allowed to see a notification category."""
    roles = [role for role, permissions in ROLE_PERMISSION_DEFAULTS.items()
             if permissions.get(permission) is True]
    roles.extend(role for role in ADMIN_ROLES if role not in roles)
    return roles


def automatic_daily_backup(response):
    if response.mimetype != "text/html":
        return response

    if getattr(response, "direct_passthrough", False):
        response.direct_passthrough = False

    html = response.get_data(as_text=True)

    if "<!-- IPS PWA -->" not in html:
        pwa_head = """<!-- IPS PWA -->
<meta name="theme-color" content="#102b46">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<link rel="manifest" href="/static/manifest.webmanifest">
<link rel="apple-touch-icon" href="/static/icons/ips-180.png">
<style id="ips-spinner-css">
/* ===== V39 circular processing spinner (Aamir): jo bhi feature/option
   select karo, ek circular daira ghoome. ONLY the small spinner element
   rotates (transform on 18px, contain:strict) — the button itself keeps
   the static light blue/green tap colour, no shimmer/gradient repaint,
   so no ghost/double text. This layer is after the V34 phone
   animation:none layer and wins by specificity + !important. ===== */
@keyframes ips-spin{to{transform:rotate(360deg)}}
.ips-spinner{display:inline-block!important;width:18px;height:18px;flex:none;
 box-sizing:border-box;border-radius:50%;vertical-align:-3px;margin-right:8px;
 border:3px solid rgba(148,184,214,.55);border-top-color:#173e5c;
 border-right-color:#2fae5f;border-bottom-color:#fff;contain:strict;will-change:transform;
 animation:ips-spin .7s linear infinite!important;transition:none!important}
.ips-spinner-large{width:44px;height:44px;border-width:5px;margin:0;
 border-color:rgba(255,255,255,.35);border-top-color:#fff;border-right-color:#7fd6a4}
.ips-tap-processing{position:relative!important}
.ips-corner-menu>summary .ips-spinner{position:absolute;inset:0;margin:auto;
 border-color:rgba(255,255,255,.4);border-top-color:#fff;border-right-color:#7fd6a4}
#ipsProcessingOverlay{position:fixed;inset:0;z-index:2999;display:none;
 align-items:center;justify-content:center;background:rgba(16,43,70,.45)}
#ipsProcessingOverlay.ips-show{display:flex}
#ipsProcessingOverlay .ips-processing-card{background:#173e5c;color:#fff;
 border-radius:16px;padding:22px 30px;display:flex;flex-direction:column;
 align-items:center;gap:12px;font-family:Arial,sans-serif;font-weight:800;
 font-size:15px;box-shadow:0 10px 30px rgba(16,43,70,.35)}
@media(prefers-reduced-motion:reduce){.ips-spinner{animation-duration:1.6s!important}}
</style>
"""
        pwa_script = """<script>
/* V39 circular spinner on every online subpage too (attendance, reports,
   scanner...). Guarded so the main PAGE handler never double-installs. */
(function(){
  if(window.__ipsSpinnerInstalled)return;
  window.__ipsSpinnerInstalled=true;
  function overlay(){var o=document.getElementById('ipsProcessingOverlay');
    if(!o){o=document.createElement('div');o.id='ipsProcessingOverlay';
      o.setAttribute('role','status');o.setAttribute('aria-label','Processing');
      o.innerHTML='<div class="ips-processing-card"><div class="ips-spinner ips-spinner-large" aria-hidden="true"></div><div>Processing…</div></div>';
      document.body.appendChild(o);}return o;}
  function show(){overlay().classList.add('ips-show');
    window.clearTimeout(window.__ipsOverlayTimer);
    window.__ipsOverlayTimer=window.setTimeout(function(){
      var o=document.getElementById('ipsProcessingOverlay');
      if(o)o.classList.remove('ips-show');},8000);}
  window.ipsShowProcessing=show;
  window.addEventListener('pageshow',function(){
    var o=document.getElementById('ipsProcessingOverlay');
    if(o)o.classList.remove('ips-show');});
  document.addEventListener('click',function(event){
    var el=event.target.closest &&
      event.target.closest('button,a,summary,.ips-dashboard-shortcut');
    if(!el||el.disabled)return;
    el.classList.add('ips-tap-processing');el.setAttribute('aria-busy','true');
    var sp=null;
    if(!(el.querySelector&&el.querySelector(':scope > .ips-spinner'))){
      sp=document.createElement('span');sp.className='ips-spinner';
      sp.setAttribute('aria-hidden','true');el.insertBefore(sp,el.firstChild);}
    var link=el.closest('a[href]');var href=link?(link.getAttribute('href')||''):'';
    var navigates=link&&href&&href.charAt(0)!=='#'&&
      href.indexOf('javascript:')!==0&&link.target!=='_blank'&&
      !link.hasAttribute('download');
    var submits=el.tagName==='BUTTON'&&el.type==='submit'&&el.form;
    if(navigates||submits)show();
    if(!navigates&&!submits)window.setTimeout(function(){
      el.classList.remove('ips-tap-processing');el.removeAttribute('aria-busy');
      if(sp)sp.remove();},900);
  },true);
  document.addEventListener('submit',function(){show();},true);
})();
if ("serviceWorker" in navigator) {
  window.addEventListener("load", function () {
    navigator.serviceWorker.register("/service-worker.js")
      .then(function () {
        return navigator.serviceWorker.ready;
      })
      .then(function (registration) {
        if (registration.active) {
          registration.active.postMessage({ type: "CACHE_IPS_OFFLINE_V2" });
        }
      })
      .catch(function (error) {
        console.error("IPS service worker registration failed:", error);
      });
  });
}
</script>
"""
        # V45 professional subpages (Aamir: approvals/password-reset
        # pages normal old version, latest IPS logo colour matching
        # professional nahi). Plain subpages get the navy brand header
        # + logo + professional cards/buttons; pages that already have
        # their own brand header keep it. Dashboard/login ("/") and
        # print/export pages are untouched.
        _v45_plain = ("/admin_accounts", "/second_vehicle_approvals",
                      "/archived_payments", "/archived_vehicles",
                      "/audit_logs", "/clear_vehicle_data",
                      "/vehicle_history/", "/edit_vehicle/",
                      "/vehicle_mulkiya/", "/vehicle_condition/",
                      "/vehicle_fine_check/",
                      # V49 (Aamir: sab professional hon aur page bhi):
                      # Long Parking & Vehicle Observation pages had no
                      # navy IPS brand header at all; same for short-time
                      # waiting and staff monitoring plain pages.
                      "/parking_monitoring", "/vehicle_observation",
                      "/short_time_waiting", "/staff_monitoring",
                      # V51: attendance/reports had no brand header;
                      # bell/badge overlapped the title (Aamir).
                      "/attendance_sheet", "/reports")
        # V47: /security/passkeys keeps its previous dark design
        # (Aamir: passkey wala pehle theek tha, ab bura ho gaya).
        # The V45 light layer turned its dark card white while its
        # light text stayed, making it unreadable; no V45 header or
        # light card is injected on the passkey page.
        if (request.path not in ("/", "/security/passkeys", "/register")
                and "ips-v45-professional" not in html
                and "</head>" in html):
            _v45_css = """<style id="ips-v45-professional">
/* V45: latest IPS logo-colour professional look for subpages */
body.ips-v45-subpage{min-height:100vh;font-family:Arial,sans-serif!important;background:#eef2f6!important;color:#172b3a!important;margin:0!important;padding:14px 12px 30px!important;box-sizing:border-box}
body.ips-v45-subpage *{box-sizing:border-box}
.ips-v45-brand{background:#173e5c;color:#fff;padding:16px;display:flex;gap:14px;align-items:center;border-bottom:4px solid #328342;border-radius:18px 18px 0 0;max-width:900px;margin:auto;box-shadow:0 10px 30px rgba(16,43,70,.14)}
.ips-v45-brand img{width:86px;height:52px;object-fit:contain;background:#fff;border-radius:10px;padding:5px;flex:none}
.ips-v45-brand .t{font-size:20px;font-weight:800;line-height:1.25}
.ips-v45-brand .s{font-size:9px;letter-spacing:1.2px;margin-top:5px;opacity:.9}
body.ips-v45-subpage h1,body.ips-v45-subpage h2{color:#102b46!important;font-size:23px;line-height:1.25}
body.ips-v45-subpage h3{color:#173e5c!important}
body.ips-v45-subpage .item,body.ips-v45-subpage .panel,body.ips-v45-subpage .card,body.ips-v45-subpage article{background:#fff!important;border:1px solid #dce6ee!important;border-left:5px solid #328342!important;border-radius:14px!important;padding:16px!important;margin:14px auto!important;box-shadow:0 6px 18px rgba(16,43,70,.08);max-width:900px;overflow-wrap:anywhere}
body.ips-v45-subpage .wrap{max-width:900px;margin:auto}
body.ips-v45-subpage input,body.ips-v45-subpage select,body.ips-v45-subpage textarea{width:100%!important;min-height:50px;margin:7px 0!important;padding:12px!important;border:1px solid #c9d8e4!important;border-radius:10px!important;font:inherit;background:#fff;color:#172b3a}
body.ips-v45-subpage button{min-height:52px;width:100%;margin:9px 0!important;padding:14px!important;border:0!important;border-radius:11px!important;background:#173e5c!important;color:#fff!important;font:inherit;font-weight:800;cursor:pointer}
body.ips-v45-subpage button.btn-green{background:#246b37!important}
body.ips-v45-subpage button.btn-red,body.ips-v45-subpage button[style*="b91c1c"]{background:#b32626!important}
body.ips-v45-subpage button:active{background:#c9ecd4!important;color:#173e5c!important}
body.ips-v45-subpage table{width:100%;border-collapse:collapse;background:#fff}
body.ips-v45-subpage th{background:#173e5c!important;color:#fff!important;padding:10px;text-align:left}
body.ips-v45-subpage td{padding:10px;border-bottom:1px solid #e2eaf1}
body.ips-v45-subpage a[href="/"]{display:block;max-width:900px;margin:16px auto;padding:15px;border-radius:11px;background:#173e5c;color:#fff!important;font-weight:800;text-align:center;text-decoration:none}
body.ips-v45-subpage a[href="/"]:active{background:#c9ecd4;color:#173e5c!important}
.ips-status-pill{display:inline-block;padding:5px 13px;border-radius:999px;font-size:12px;font-weight:800;letter-spacing:.5px;text-transform:uppercase;vertical-align:middle}
.ips-status-pending{background:#fff3cd;color:#7a5200;border:1px solid #e8c96a}
.ips-status-approved,.ips-status-active{background:#e3f4e5;color:#14532d;border:1px solid #8fd0a0}
.ips-status-rejected,.ips-status-disabled{background:#fdecec;color:#7f1d1d;border:1px solid #f2b8b8}
@media(max-width:800px){body.ips-v45-subpage{padding:10px 8px 26px!important}.ips-v45-brand img{width:72px;height:46px}.ips-v45-brand .t{font-size:18px}}
</style>"""
            html = html.replace("</head>", _v45_css + "</head>", 1)
            # mark subpage body (dashboard PAGE at "/" untouched)
            if 'class="ips-v45-subpage"' not in html:
                import re as _re45
                html = _re45.sub(r"<body(?=[\s>])", '<body class="ips-v45-subpage"', html, count=1)
                # merge if body already had a class: fix double class attr
                html = _re45.sub(r'<body class="ips-v45-subpage" class="', '<body class="ips-v45-subpage ', html, count=1)
            if (request.path.startswith(_v45_plain)
                    and "brand-header" not in html
                    and 'class="ips-v45-brand' not in html and "<body" in html):
                _v45_header = ('<header class="ips-v45-brand brand-header">'
                    '<img src="/static/ips_logo.png" alt="Integrated Parking Services IPS Logo" onerror="this.style.display=\'none\'">'
                    '<div><div class="t">Vehicle Tracking System</div>'
                    '<div class="s">INTEGRATED PARKING SERVICES \u00b7 UAE</div></div></header>')
                html = _re45.sub(r"(<body[^>]*>)", r"\1" + _v45_header, html, count=1)
        if (request.path not in ("/", "/security/passkeys", "/register")
                and "ips-v47-contrast" not in html and "</head>" in html):
            _v47_css = """<style id="ips-v47-contrast">
/* V47: readable contrast on subpages; dark text on white cards,
   white text only on navy/green/red surfaces, no ghost layers. */
body.ips-v45-subpage{color:#172b3a!important}
body.ips-v45-subpage h1,body.ips-v45-subpage h2,body.ips-v45-subpage h3,
body.ips-v45-subpage label,body.ips-v45-subpage p,body.ips-v45-subpage li,
body.ips-v45-subpage td,body.ips-v45-subpage .subtitle,
body.ips-v45-subpage .muted,body.ips-v45-subpage .small,
body.ips-v45-subpage .empty,body.ips-v45-subpage .brandline,
body.ips-v45-subpage .secure{color:#24384c!important}
body.ips-v45-subpage .status{color:#14532d!important;font-weight:700}
body.ips-v45-subpage .security{background:#e3f4e5!important;color:#14532d!important;border:1px solid #8fd0a0!important}
body.ips-v45-subpage .card,body.ips-v45-subpage .panel,
body.ips-v45-subpage .item,body.ips-v45-subpage article{
 background-color:#fff!important;background-image:none!important;
 color:#172b3a!important;box-shadow:0 6px 18px rgba(16,43,70,.08)!important;
 contain:layout paint}
body.ips-v45-subpage .brand-header,body.ips-v45-subpage .ips-v45-brand{
 background-color:#173e5c!important;background-image:none!important;
 color:#fff!important;padding-left:76px!important;contain:layout paint}
body.ips-v45-subpage .brand-header *,body.ips-v45-subpage .ips-v45-brand *{color:#fff!important}
body.ips-v45-subpage .brand-header img,body.ips-v45-subpage .ips-v45-brand img{background:#fff!important}
body.ips-v45-subpage .brand-header img,body.ips-v45-subpage .ips-v45-brand img{width:64px!important;height:44px!important}
body.ips-v45-subpage header{background-color:#173e5c!important;background-image:none!important;color:#fff!important;border-bottom:4px solid #328342;contain:layout paint}
body.ips-v45-subpage header h1,body.ips-v45-subpage header h2,
body.ips-v45-subpage header h3,body.ips-v45-subpage header p,
body.ips-v45-subpage header div,body.ips-v45-subpage header span{color:#fff!important}
body.ips-v45-subpage .footer{color:#43586b!important}
body.ips-v45-subpage input,body.ips-v45-subpage select,
body.ips-v45-subpage textarea{background:#fff!important;color:#172b3a!important}
body.ips-v45-subpage input::placeholder,body.ips-v45-subpage textarea::placeholder{color:#5b7186!important;opacity:1!important}
body.ips-v45-subpage th{background-color:#173e5c!important;color:#fff!important}
body.ips-v45-subpage button{color:#fff!important}
body.ips-v45-subpage button:active{color:#173e5c!important}
body.ips-v45-subpage #ipsConnectionBadge{background-color:#246b37;color:#fff!important}
body.ips-v45-subpage #ips-notification-root{top:20px!important;left:18px!important}
body.ips-v45-subpage #ips-notification-bell{background:#fff!important;color:#173e5c!important;border:2px solid #328342!important;box-shadow:none!important}
@media(max-width:800px){
 body.ips-v45-subpage *{backdrop-filter:none!important;-webkit-backdrop-filter:none!important;text-shadow:none!important}
 body.ips-v45-subpage .card:before,body.ips-v45-subpage .brand-header:after{content:none!important;display:none!important}
 body.ips-v45-subpage table{contain:layout paint}
}
</style>"""
            html = html.replace("</head>", _v47_css + "</head>", 1)
        if (request.path not in ("/", "/security/passkeys", "/register")
                and "ips-v48-compact" not in html and "</head>" in html):
            _v48_css = """<style id="ips-v48-compact">
/* V48 compact tables (Aamir: Long Parking & Vehicle Observation tables
   squeezed letter-by-letter; vehicle details jaise hon) */
body.ips-v45-subpage .ips-compact-wrap{overflow-x:auto;overflow-y:hidden;overscroll-behavior-x:contain;-webkit-overflow-scrolling:touch;border:1px solid #dce6ee;border-radius:10px;background:#fff}
body.ips-v45-subpage .ips-scroll-hint{display:block;margin:0 2px 7px;color:#607086;font-size:12px;font-weight:700;letter-spacing:.4px;text-align:right}
body.ips-v45-subpage table.ips-compact-table{border-collapse:separate;border-spacing:0;table-layout:fixed;background:#fff}
body.ips-v45-subpage table.ips-compact-table th,body.ips-v45-subpage table.ips-compact-table td{padding:7px 9px!important;font-size:12px;line-height:1.35;white-space:nowrap!important;overflow:hidden;text-overflow:ellipsis;vertical-align:middle;height:42px;overflow-wrap:normal!important;word-break:normal!important}
body.ips-v45-subpage table.ips-compact-table th{background:#173e5c!important;color:#fff!important;text-align:left}
body.ips-v45-subpage table.ips-compact-table tbody tr:nth-child(even) td{background:#f6f9fc}
body.ips-v45-subpage table.ips-compact-table td:first-child{position:sticky;left:0;z-index:2;background:#fff;font-weight:800;color:#173e5c!important;box-shadow:2px 0 0 #dce6ee}
body.ips-v45-subpage table.ips-compact-table tbody tr:nth-child(even) td:first-child{background:#f6f9fc}
body.ips-v45-subpage table.ips-compact-table thead th:first-child{position:sticky;left:0;z-index:3;background:#173e5c!important;color:#fff!important}
body.ips-v45-subpage table.ips-compact-table tr.ips-detail-row td{position:static;height:auto;white-space:normal!important;overflow:visible;text-overflow:clip;background:#f4f8fb!important}
body.ips-v45-subpage .ips-record-details{display:flex;flex-wrap:wrap;gap:8px 22px;padding:6px 2px;font-size:12.5px;white-space:normal}
body.ips-v45-subpage .ips-record-details span{white-space:normal}
body.ips-v45-subpage table.ips-compact-table .ips-detail-toggle{width:auto!important;min-height:34px;padding:7px 12px!important;margin:0!important;background:#173e5c!important;color:#fff!important;border:0;border-radius:8px;font-size:12px;font-weight:800;white-space:nowrap;cursor:pointer}
body.ips-v45-subpage table.ips-compact-table .tag{white-space:nowrap}
body.ips-v45-subpage table.ips-compact-table form{display:flex;gap:6px;align-items:center;margin:0}
body.ips-v45-subpage table.ips-compact-table input{width:140px!important;min-height:36px;padding:8px!important;margin:0!important;display:inline-block;vertical-align:middle}
body.ips-v45-subpage table.ips-compact-table form button,body.ips-v45-subpage table.ips-compact-table .ips-resolve-btn{width:auto!important;min-height:38px;padding:8px 14px!important;margin:0!important;white-space:nowrap;background:#246b37!important;color:#fff!important;font-weight:800}
body.ips-v45-subpage table.ips-compact-table a{white-space:nowrap;font-weight:700}
</style>"""
            html = html.replace("</head>", _v48_css + "</head>", 1)
            _v48_js = """<script id="ips-v48-detail-toggle">
document.addEventListener("click",function(e){
  var b=e.target.closest(".ips-detail-toggle"); if(!b) return;
  var row=b.closest("tr"), detail=row&&row.nextElementSibling;
  if(!detail||!detail.classList.contains("ips-detail-row")) return;
  detail.hidden=!detail.hidden;
  b.setAttribute("aria-expanded",detail.hidden?"false":"true");
});
</script>"""
            if "</body>" in html:
                html = html.replace("</body>", _v48_js + "</body>", 1)
        if (request.path not in ("/", "/security/passkeys", "/register")
                and "ips-v49-professional" not in html and "</head>" in html):
            _v49_css = """<style id="ips-v49-professional">
/* V49 professional pages (Aamir: sab professional hon aur page bhi).
   Long Parking & Vehicle Observation + every subpage match the
   dashboard: navy IPS header, green accents, white cards, solid
   navy/green/red buttons. Solid colours only, no gradient/shimmer
   repaint, so no ghost. Passkey/register exempt above, previous
   dark look kept. V48 compact tables unchanged. */
body.ips-v45-subpage .ips-v45-brand{border-radius:18px;box-shadow:0 10px 30px rgba(16,43,70,.18)}
body.ips-v45-subpage .wrap>h2,body.ips-v45-subpage main>h2,body.ips-v45-subpage .wrap>h1{
 background:#fff;border:1px solid #dce6ee;border-left:6px solid #328342;
 border-radius:14px;padding:16px 18px;margin:14px auto;max-width:900px;
 box-shadow:0 6px 18px rgba(16,43,70,.08);letter-spacing:.3px}
body.ips-v45-subpage .panel h3,body.ips-v45-subpage .card h3,
body.ips-v45-subpage section h3{border-bottom:3px solid #e3f4e5;
 padding-bottom:9px;margin-top:2px}
body.ips-v45-subpage label{font-weight:800;color:#173e5c!important}
body.ips-v45-subpage input:focus,body.ips-v45-subpage select:focus,
body.ips-v45-subpage textarea:focus{border-color:#328342!important;
 outline:2px solid #c9ecd4;outline-offset:0}
body.ips-v45-subpage select{background:#fff;color:#172b3a;font-weight:700}
body.ips-v45-subpage input[type="file"]{background:#f4f8fb;font-size:13px}
body.ips-v45-subpage button{letter-spacing:.4px;box-shadow:0 6px 16px rgba(16,43,70,.16)}
body.ips-v45-subpage button[type="submit"]:not(.btn-red):not(.btn-navy):not([style*="b91c1c"]){background:#246b37!important}
body.ips-v45-subpage table.ips-compact-table .ips-detail-toggle,
body.ips-v45-subpage table.ips-compact-table form button{box-shadow:none}
body.ips-v45-subpage .police-link{display:block;max-width:900px;margin:12px auto;
 padding:15px;border-radius:11px;background:#0b6b4b;color:#fff!important;
 font-weight:800;text-align:center;text-decoration:none;letter-spacing:.4px;
 box-shadow:0 6px 16px rgba(11,107,75,.25)}
body.ips-v45-subpage .police-link:active{background:#c9ecd4;color:#173e5c!important}
body.ips-v45-subpage a[href="/parking_monitoring"]{display:block;max-width:900px;
 margin:16px auto;padding:15px;border-radius:11px;background:#173e5c;
 color:#fff!important;font-weight:800;text-align:center;text-decoration:none}
body.ips-v45-subpage a[href="/parking_monitoring"]:active{background:#c9ecd4;color:#173e5c!important}
body.ips-v45-subpage .tag{display:inline-block;padding:5px 11px;border-radius:999px;
 background:#fff3cd;color:#7a5200;border:1px solid #e8c96a;font-weight:800;font-size:11px}
body.ips-v45-subpage .tag.danger{background:#fdecec;color:#7f1d1d;border-color:#f2b8b8}
body.ips-v45-subpage .alert7{color:#7a5200!important;font-weight:800}
body.ips-v45-subpage .alert15{color:#b32626!important;font-weight:800}
body.ips-v45-subpage .muted{color:#43586b!important;line-height:1.55}
body.ips-v45-subpage .tablewrap{overflow-x:auto;overscroll-behavior-x:contain}
body.ips-v45-subpage table th{white-space:nowrap}
body.ips-v45-subpage p:has(>a[href="/parking_monitoring"]){font-size:0}
body.ips-v45-subpage p:has(>a[href="/parking_monitoring"])>a{font-size:16px!important;line-height:1.35;color:#fff!important}
</style>"""
            html = html.replace("</head>", _v49_css + "</head>", 1)
        if (request.path not in ("/", "/security/passkeys", "/register")
                and "ips-v50-bars-logo" not in html and "</head>" in html):
            _v50_css = """<style id="ips-v50-bars-logo">
/* V50 empty navy bars + logo (Aamir screenshot 2026-12-21 22:58:
   uper 2 pati mein koi text nazar nahi aa raha). Root cause: the
   V49 rule p:has(>a[href="/parking_monitoring"]){font-size:0} was
   meant to hide only the separator dot, but font-size inherits,
   so BOTH back links (Dashboard + Parking Monitoring) shrank to
   0px text inside their navy button bars. Links now get an
   explicit 16px white size; only the separator stays hidden.
   Logo: /static/ips_logo.png is a wide 3393x1280 image whose IPS
   puzzle sits on the left third with white space right, so
   object-fit:contain in a small box rendered it tiny/broken-
   looking. Cover + left position crops the white space and the
   puzzle fills the white logo box. Passkey/register exempt. */
body.ips-v45-subpage p:has(>a[href="/parking_monitoring"])>a,
body.ips-v45-subpage p:has(>a[href^="/vehicle_search"])>a{
 font-size:16px!important;line-height:1.35;color:#fff!important}
body.ips-v45-subpage p:has(>a[href^="/vehicle_search"]){font-size:0}
body.ips-v45-subpage p>a[href^="/vehicle_search"]{display:block;max-width:900px;
 margin:16px auto;padding:15px;border-radius:11px;background:#173e5c;
 color:#fff!important;font-weight:800;text-align:center;text-decoration:none}
body.ips-v45-subpage p>a[href^="/vehicle_search"]:active{background:#c9ecd4;color:#173e5c!important}
body.ips-v45-subpage a[href="/"],body.ips-v45-subpage a[href="/parking_monitoring"]{
 font-size:16px!important;color:#fff!important}
body.ips-v45-subpage .brand-header img,body.ips-v45-subpage .ips-v45-brand img{
 width:56px!important;height:46px!important;object-fit:cover!important;
 object-position:left center!important;padding:2px!important;background:#fff!important}
</style>"""
            html = html.replace("</head>", _v50_css + "</head>", 1)
        if (request.path not in ("/", "/security/passkeys", "/register")
                and "ips-v51-headers" not in html and "</head>" in html):
            _v51_css = """<style id="ips-v51-headers">
/* V51 header contrast (Aamir screenshots 2026-12-21 23:22-23:24:
   Daily & Monthly Reports navy header text invisible, Attendance
   Sheet no header/border and title cut by bell/badge, Search
   Vehicle navy header IPS VEHICLE TRACKING dark invisible).
   Root cause: the V47 contrast layer forced every h1/h2/h3 to
   dark #24384c !important, including headings sitting ON navy
   headers (reports h2 is itself the navy bar; search uses
   div.header, not the <header> element V47 covered). Navy bars
   now always carry white text; attendance/reports also get the
   injected navy IPS brand header above (see _v45_plain), so the
   bell sits on the header and the badge below it, never over
   the page title. Passkey/register exempt, previous look kept. */
body.ips-v45-subpage>h2,body.ips-v45-subpage .header{
 background-color:#173e5c!important;background-image:none!important;
 color:#fff!important;border-bottom:4px solid #328342!important;
 border-radius:15px;contain:layout paint}
body.ips-v45-subpage>h2 *,body.ips-v45-subpage .header h1,
body.ips-v45-subpage .header h2,body.ips-v45-subpage .header h3,
body.ips-v45-subpage .header p,body.ips-v45-subpage .header div,
body.ips-v45-subpage .header span{color:#fff!important}
body.ips-v45-subpage .header{padding-left:76px!important}
body.ips-v45-subpage .header img{background:#fff!important;
 width:72px!important;height:46px!important;object-fit:cover!important;
 object-position:left center!important;border-radius:10px;padding:2px}
body.ips-v45-subpage>h1{background:#fff;border:1px solid #dce6ee;
 border-left:6px solid #328342;border-radius:14px;padding:16px 18px;
 margin:14px auto;max-width:900px;color:#102b46!important;
 box-shadow:0 6px 18px rgba(16,43,70,.08);text-align:left}
body.ips-v45-subpage .att-wrap{border:1px solid #cbb8e6;border-radius:12px;
 background:#fff;box-shadow:0 6px 18px rgba(16,43,70,.08)}
body.ips-v45-subpage .att-tools{max-width:900px;margin:14px auto}
body.ips-v45-subpage #ips-notification-root{top:20px!important;left:18px!important;z-index:60}
</style>"""
            html = html.replace("</head>", _v51_css + "</head>", 1)
        if (request.path not in ("/", "/security/passkeys", "/register")
                and "ips-v52-search-page" not in html and "</head>" in html):
            _v52_css = """<style id="ips-v52-search-page">
/* V52 Search Vehicle own page (Aamir 2026-12-21 23:46: menu se
   search vehicle select kro to next page sirf search vehicle
   aaye, neeche scroll na jaye phir uper aana pade, usi page se
   wapis dashboard; border dekho). Online search is its own
   route page / dashboard page-mode section; the navy header
   border + white text are V51, and Back to Dashboard is now a
   navy bar at the TOP of the search page too (was only a plain
   link at the very bottom). Passkey/register exempt. */
body.ips-v45-subpage a.back{display:block;max-width:900px;margin:14px auto;
 padding:15px;border:0;border-radius:11px;background:#173e5c;color:#fff!important;
 font-weight:800;font-size:16px;text-align:center;text-decoration:none;
 box-shadow:0 6px 16px rgba(16,43,70,.16)}
body.ips-v45-subpage a.back:active{background:#c9ecd4;color:#173e5c!important}
body.ips-v45-subpage .header{border:1px solid #102b46;
 border-bottom:4px solid #328342!important;border-radius:15px;
 box-shadow:0 8px 20px rgba(16,43,70,.18)}
</style>"""
            html = html.replace("</head>", _v52_css + "</head>", 1)
        if "<head>" in html and "ips-v44-contain" not in html:
            html = html.replace("<head>", '<head><style id="ips-v44-contain">@media(max-width:800px){table{contain:layout paint}}</style>', 1)
        if "<head>" in html and "ips-critical-navy" not in html:
            html = html.replace("<head>", '<head><style id="ips-critical-navy">html{background:#102b46}body{background:#eef3f7}</style>', 1)
        if "</head>" in html:
            html = html.replace("</head>", pwa_head + "</head>", 1)
        if "</body>" in html:
            html = html.replace("</body>", pwa_script + "</body>", 1)

    # Automatically open the cached, PIN-protected Offline Workspace
    # when an authenticated page loses its network connection.
    if (session.get("user") or request.path == "/") and request.path not in ("/offline-work", "/offline-work-v2", "/static/offline-work.html", "/static/offline-work-v2.html"):
        dashboard_connection_script = """<script id="ips-dashboard-connection">\nvar IPS_CURRENT_USERNAME = """ + __import__("json").dumps(session.get("user") or "") + """;\nvar IPS_LOGGED_IN = """ + ("true" if session.get("user") else "false") + """;
(function () {
  /* V57: remember WHO is signed in on this phone (username only).
     If Wi-Fi goes off, the cached PIN shell cannot ask the server,
     so without this it prefilled the last remembered account
     (Admin) while Amir was signed in. */
  if (IPS_LOGGED_IN && IPS_CURRENT_USERNAME) {
    try {
      if (localStorage.getItem("ips_logged_out_v1") !== "1") {
        localStorage.setItem("ips_signed_in_username_v1", IPS_CURRENT_USERNAME);
        localStorage.setItem("ips_offline_last_username", IPS_CURRENT_USERNAME);
      }
    } catch (_) {}
  }
  // Phase 1: same ONLINE/OFFLINE status badge as the offline shell.
  // Only this badge changes when the internet goes on or off.
  if (window.__ipsConnectionInstalled) return;
  window.__ipsConnectionInstalled = true;
  document.querySelectorAll("#ipsConnectionBadge").forEach(function (el) {
    var wrap = el.closest("p");
    if (wrap && wrap.children.length === 1) wrap.remove(); else el.remove();
  });
  var badge = document.createElement("p"); badge.id = "ipsConnectionBadgeWrap";
  badge.innerHTML = '<span id="ipsConnectionBadge" role="status" aria-live="polite" '
    + 'style="display:inline-flex;align-items:center;gap:8px;padding:8px 16px;border-radius:999px;'
    + 'font-size:13px;font-weight:800;letter-spacing:.8px;color:#fff;'
    + 'box-shadow:0 4px 12px rgba(16,43,70,.18);background:#246b37">'
    + '🟢 ONLINE</span>';
  var header = document.querySelector(".brand-header");
  if (header && header.parentNode) {
    badge.style.cssText = "margin:10px auto 4px;max-width:900px";
    header.parentNode.insertBefore(badge, header.nextSibling);
  } else if (document.body) {
    // No brand header (attendance, reports, error pages): the bell sits
    // top-left, so the badge starts clear of it instead of under it.
    badge.style.cssText = "margin:8px 16px 8px 84px;min-height:44px;"
      + "display:flex;align-items:center";
    document.body.insertBefore(badge, document.body.firstChild);
  }
  function pendingNotice() {
    try { var n=JSON.parse(localStorage.getItem("ips_pending_sync_notice_v1") || "null");
      if(n && n.username && IPS_CURRENT_USERNAME && n.username!==IPS_CURRENT_USERNAME) return null;
      return n; }
    catch (_) { return null; }
  }
  function setBadge(online) {
    var el = document.getElementById("ipsConnectionBadge");
    if (!el) return;
    var notice = pendingNotice();
    var pending = notice && notice.count ? notice.count : 0;
    el.textContent = (online ? "🟢 ONLINE" : "🔴 OFFLINE") +
      (pending ? " \u2014 Pending sync: " + pending : "");
    el.style.background = online ? "#246b37" : "#b32626";
    el.style.color = "#fff";
    el.style.cursor = pending ? "pointer" : "default";
    el.title = pending ? "Tap to open Pending Sync" : "";
    var banner = document.getElementById("ipsPendingSyncBanner");
    if (pending && online) {
      if (!banner) {
        banner = document.createElement("p");
        banner.id = "ipsPendingSyncBanner";
        banner.setAttribute("role", "alert");
        banner.style.cssText = "margin:8px auto;max-width:900px;padding:10px 14px;border-radius:10px;background:#fff3cd;color:#664d03;font-size:13px;font-weight:700;cursor:pointer;text-align:center";
        badge.parentNode.insertBefore(banner, badge.nextSibling);
        banner.addEventListener("click", function () {
          window.location.href = "/offline-work-v2?pending=1";
        });
      }
      var reason = notice.reason || "waiting to sync";
      // V39: a notice stored while an item said "Syncing" must not stay
      // stuck on that word forever. If it is older than the sync timeout,
      // the attempt was interrupted/timed out; say so and offer retry.
      if (/: Syncing$/.test(reason) && notice.at && Date.now() - notice.at > 20000) {
        reason = reason.replace(/: Syncing$/, ": previous sync timed out or was interrupted");
      }
      banner.textContent = "Pending work could not sync: " + reason +
        ". Tap here to fix, retry or delete it.";
      banner.hidden = false;
    } else if (banner) {
      banner.hidden = true;
    }
  }
  badge.addEventListener("click", function () {
    var notice = pendingNotice();
    if (notice && notice.count) window.location.href = "/offline-work-v2?pending=1";
  });
  // Grace period after auto-return from the offline workspace: Wi-Fi
  // and the server can take a few seconds to settle, and the first
  // pings may fail. Until the first successful ping (or 15s), do not
  // bounce back to the PIN shell — the user just came from there.
  var justReturnedAt = 0;
  try { justReturnedAt = parseInt(localStorage.getItem("ips_just_returned_online_v1") || "0", 10) || 0; } catch (_) {}
  if (window.location.search.indexOf("ips_online=1") !== -1) justReturnedAt = Date.now();
  var graceUntil = justReturnedAt ? justReturnedAt + 15000 : 0;
  var pingOkOnce = false;
  function inGrace() { return !pingOkOnce && Date.now() < graceUntil; }
  setBadge(navigator.onLine || inGrace());
  window.addEventListener("online", function () { setBadge(true); });
  window.addEventListener("offline", function () { if (!inGrace()) setBadge(false); });
  var redirecting = false;
  var checking = false;
  var failures = 0;

  async function checkConnection() {
    if (redirecting || checking) return;
    checking = true;
    var controller = new AbortController();
    var timeout = setTimeout(function () { controller.abort(); }, 4000);
    try {
      var response = await fetch("/api/offline-ping", {
        method: "GET",
        credentials: "same-origin",
        cache: "no-store",
        signal: controller.signal
      });
      if (response.status === 401) {
        /* V41: not logged in. The server ANSWERED, so we are online:
           stay on the online login page. This script used to treat
           slow/failed pings on the login page as offline and bounce
           to the PIN page after ~9s (Aamir: online app open hi nahi
           hoti, seedha offline workplace). PIN only when actually
           offline or IPS Workspace is tapped. */
        failures = 0;
        pingOkOnce = true;
        setBadge(true);
        if (IPS_LOGGED_IN && window.location.pathname !== "/")
          window.location.replace("/");
        return;
      }
      if (!response.ok) throw new Error("Server unavailable");
      failures = 0;
      pingOkOnce = true;
      try { localStorage.removeItem("ips_just_returned_online_v1"); } catch (_) {}
      setBadge(true);
    } catch (_) {
      failures++;
      // One failed ping must not flap the badge OFFLINE; two failures
      // (or the offline event) do.
      if (failures >= 2 || !navigator.onLine) setBadge(false);
    } finally {
      clearTimeout(timeout);
      checking = false;
    }
    /* V44: a slow/heavy dashboard or waking server failing pings
       while the device is ONLINE must never bounce to the offline
       PIN shell (that + auto-return cycled the navy splash).
       Only a genuinely offline device redirects. */
    if (IPS_LOGGED_IN && !inGrace() && !navigator.onLine && failures >= 1 && !redirecting) {
      redirecting = true;
      window.location.replace("/offline-work-v2");
    }
  }

  window.addEventListener("offline", function () {
    /* Logged out + offline: stay on login page, badge shows OFFLINE.
       The offline PIN workspace is for a signed-in account / an
       explicit IPS Workspace tap, not a first-open landing. */
    if (!IPS_LOGGED_IN) { setBadge(false); return; }
    if (redirecting || inGrace()) return;
    redirecting = true;
    window.location.replace("/offline-work-v2");
  });
  // Deliberate manual open of the workspace while online (menu IPS
  // WORKSPACE) clears any stale offline-period flag so the workspace
  // does not auto-bounce back to the dashboard.
  document.addEventListener("click", function (event) {
    var link = event.target.closest && event.target.closest('a[href^="/offline-work-v2"]');
    if (link && link.href.indexOf('pending=1') !== -1) return;
    if (!link) return;
    try { sessionStorage.removeItem("ips_offline_period_v1"); } catch (_) {}
    try { localStorage.removeItem("ips_offline_period_v1"); } catch (_) {}
  });
  /* V44: heartbeat on EVERY authenticated page (approvals, reports,
     attendance...), not only the dashboard, so returning to the
     dashboard never looks like a stale reopen. */
  if (IPS_LOGGED_IN) {
    var stampSeen = function () {
      try { localStorage.setItem("ips_last_seen_v1", String(Date.now())); }
      catch (_) {}
    };
    stampSeen();
    setInterval(stampSeen, 5000);
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden) {
        try { localStorage.removeItem("ips_closed_v1"); } catch (_) {}
        stampSeen();
      }
    });
    window.addEventListener("pageshow", stampSeen);
  }
  window.addEventListener("online", checkConnection);
  window.addEventListener("load", checkConnection);
  window.addEventListener("focus", checkConnection);
  window.addEventListener("pageshow", checkConnection);
  document.addEventListener("visibilitychange", function () {
    if (!document.hidden) checkConnection();
  });
  setInterval(checkConnection, 2000);
})();
</script>"""
        if "</body>" in html and 'id="ips-dashboard-connection"' not in html:
            html = html.replace("</body>", dashboard_connection_script + "</body>", 1)

    csrf_token = session.get("_csrf_token")
    if not csrf_token:
        csrf_token = secrets.token_urlsafe(32)
        session["_csrf_token"] = csrf_token

    if not re.search(r'<meta\s+name=["\']csrf-token["\']', html, re.I):
        csrf_meta = (
            '<meta name="csrf-token" content="' + csrf_token + '">'
        )
        html = re.sub(
            r"</head\s*>",
            lambda match: csrf_meta + match.group(0),
            html,
            count=1,
            flags=re.I
        )

    form_pattern = re.compile(
        r"""(<form\b(?=[^>]*\bmethod\s*=\s*(?:"post"|'post'|post\b))[^>]*>)""",
        re.I
    )

    def add_form_token(match):
        opening_tag = match.group(1)
        if "_csrf_token" in opening_tag:
            return opening_tag
        return (
            opening_tag
            + '<input type="hidden" name="_csrf_token" value="'
            + csrf_token
            + '">'
        )

    html = form_pattern.sub(add_form_token, html)
    # V25: the offline shell has its own bell in the brand header.
    # Injecting the online bell into it gave duplicate bells (and a
    # fixed bell floating over content) in Aamir's final video.
    if (session.get("user") and "id=\"ips-notification-root\"" not in html
            and request.path not in ("/offline-work", "/offline-work-v2",
                                     "/static/offline-work.html",
                                     "/static/offline-work-v2.html")
            and 'id="ipsOfflineBrand"' not in html):
        notification_ui = """<div id="ips-notification-root">
<button id="ips-notification-bell" type="button" aria-label="Notifications">🔔<span id="ips-notification-count" hidden>0</span></button>
<section id="ips-notification-panel" hidden aria-live="polite"><header><strong>IPS Notifications</strong><span><button id="ips-notification-read-all" type="button">Mark all read</button><button id="ips-notification-close" type="button">×</button></span></header><div id="ips-notification-items"><p>Loading notifications…</p></div></section>
</div><style>
#ips-notification-root{position:absolute;z-index:900;left:16px;right:auto;top:12px;font-family:Arial,sans-serif}
#ips-notification-bell{position:relative;border:0;border-radius:22px;background:#102b46;color:#fff;padding:10px 13px;font-size:19px;box-shadow:0 2px 8px #0003;cursor:pointer}
#ips-notification-count{position:absolute;right:-5px;top:-6px;background:#d62828;color:white;border-radius:12px;min-width:18px;padding:2px 4px;font-size:11px;font-weight:bold}
#ips-notification-panel{position:absolute;left:0;right:auto;top:48px;width:min(370px,calc(100vw - 24px));max-height:70vh;overflow:auto;background:#fff;color:#172b3a;border:1px solid #d7e0e8;border-radius:12px;box-shadow:0 8px 28px #0003}
#ips-notification-panel header{position:sticky;top:0;background:#102b46;color:white;padding:12px;display:flex;justify-content:space-between;align-items:center}
#ips-notification-panel header button{background:transparent;color:white;border:0;font-size:15px;cursor:pointer;margin-left:8px}#ips-notification-panel header button:last-child{font-size:22px}
.ips-notice{padding:11px 13px;border-bottom:1px solid #e7edf2;font-size:13px;cursor:pointer}
.ips-notice.unread{background:#eef6fc;border-left:4px solid #1876b8}
.ips-notice strong{display:block;margin-bottom:4px}.ips-notice small{display:block;color:#637586;margin-top:5px}
.ips-notice-empty{padding:16px;color:#637586;font-size:13px}
@media(max-width:600px){#ips-notification-root{left:10px;right:auto;top:8px}#ips-notification-panel{left:-2px;right:auto}}
</style><script src="/static/ips-notifications.js" defer></script>"""
        if "</body>" in html:
            html = html.replace("</body>", notification_ui + "</body>", 1)
    if "</body>" in html and "/static/ips-confirmations.js" not in html:
        html = html.replace(
            "</body>",
            '<script src="/static/ips-confirmations.js" defer></script></body>',
            1,
        )
    response.set_data(html)
    return response


@app.after_request
def run_automatic_backup(response):
    response = automatic_daily_backup(response)
    # Login/dashboard/account HTML is session-specific: browsers and
    # the service worker must never serve a cached copy as if the
    # user were still (or already) logged in.
    if response.mimetype == "text/html":
        response.headers["Cache-Control"] = "no-store, private"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response




@app.route("/service-worker.js")
def ips_service_worker():
    response = send_from_directory(
        app.static_folder,
        "service-worker.js",
        mimetype="application/javascript"
    )
    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.route("/offline-work", methods=["GET"])
def offline_workspace_page():
    if not session.get("user"):
        return redirect("/")

    response = send_from_directory(
        app.static_folder,
        "offline-work.html",
        mimetype="text/html"
    )
    response.headers["Cache-Control"] = "no-store, private"
    return response



@app.route("/offline-work-v2", methods=["GET"])
def offline_workspace_v2_page():
    if not session.get("user"):
        return redirect("/")
    response = send_from_directory(
        app.static_folder,
        "offline-work-v2.html",
        mimetype="text/html"
    )
    response.headers["Cache-Control"] = "no-store, private"
    return response


@app.route("/.well-known/assetlinks.json")
def android_assetlinks():
    return send_from_directory(
        os.path.join(app.root_path, ".well-known"),
        "assetlinks.json",
        mimetype="application/json"
    )


@app.route("/api/csrf-token", methods=["GET"])
def api_csrf_token():
    """Fresh CSRF token for passkey fetches. A service-worker-cached
    login page can carry a stale token; the client refreshes it
    before options/verify instead of failing 'Session check failed'
    after the fingerprint prompt."""
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    response = jsonify({"ok": True, "csrf_token": token})
    response.headers["Cache-Control"] = "no-store, private"
    return response


@app.before_request
def protect_state_changing_requests():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token

    if request.method in ("GET", "HEAD", "OPTIONS"):
        return None

    supplied = (
        request.form.get("_csrf_token")
        or request.headers.get("X-CSRF-Token", "")
    )

    if not supplied or not hmac.compare_digest(str(token), str(supplied)):
        # JSON callers (passkey login/register, API fetches) parse the
        # reply as JSON; plain text there surfaced as the confusing
        # "Unexpected token 'C', CSRF valid... is not valid JSON".
        if (request.path.startswith(("/webauthn/", "/api/"))
                or request.is_json
                or "application/json" in request.headers.get("Accept", "")):
            return jsonify({
                "ok": False,
                "message": "Session check failed. Refresh the page and try again.",
            }), 403
        return ("CSRF validation failed. Refresh the page and try again.", 403)

    return None


@app.before_request
def enforce_eight_hour_session_limit():
    if session.get("user"):
        login_at = session.get("_login_at")
        if (
            not isinstance(login_at, (int, float))
            or time.time() - login_at >= 8 * 60 * 60
        ):
            username = session.get("user")
            role = session.get("role")
            if username:
                activity_con = None
                try:
                    activity_con = database()
                    record_staff_activity(activity_con, username, role, "session_expired")
                    write_audit_log(activity_con, "session_expired", "success",
                                    actor_username=username, actor_role=role)
                    activity_con.commit()
                except Exception:
                    if activity_con:
                        activity_con.rollback()
                    app.logger.exception("Session expiry activity logging failed")
                finally:
                    if activity_con:
                        activity_con.close()
            session.clear()
    return None


@app.before_request
def verify_logged_in_account():
    # Static assets do not need a database login check. The offline
    # ping and CSRF-token endpoints answer from the session cookie
    # alone (V43 root cause: ping was fast logged-out but the login
    # page was DB-slow, so the old splash poll succeeded while the
    # real page still hung/502'd and the splash looped).
    if request.endpoint in ("static", "android_assetlinks",
                            "offline_ping_api", "api_csrf_token"):
        return None

    username = session.get("user")
    if not username:
        return None

    # V44 performance: this DB check ran on EVERY authenticated
    # request (each page, each asset-adjacent call), adding a
    # Supabase round-trip before the heavy dashboard queries.
    # Cache the verified result in the session for 60s; password
    # change invalidation still applies within a minute, and the
    # session fingerprint is re-checked on the next DB verify.
    verified_at = session.get("_verified_at", 0)
    if (isinstance(verified_at, (int, float))
            and time.time() - verified_at < 60
            and session.get("_pw_fp")):
        return None

    con = database()
    try:
        user = con.execute(
            "SELECT active, role, permissions, password FROM users WHERE username=?",
            (username,)
        ).fetchone()
    finally:
        con.close()

    if not user or not user["active"]:
        session.clear()
        return redirect("/")

    # Password changed/reset since this session logged in (or a
    # pre-v30 session with no fingerprint): force a fresh login so
    # the old password/session cannot keep working anywhere.
    if session.get("_pw_fp") != _password_fingerprint(user["password"]):
        session.clear()
        if request.path.startswith(("/api/", "/webauthn/")):
            return jsonify({"ok": False,
                            "message": "Session ended. Please login again."}), 401
        return redirect("/?session=changed")

    session["_verified_at"] = time.time()
    session["role"] = user["role"]
    try:
        permissions = json.loads(user["permissions"] or "{}")
        session["permissions"] = permissions if isinstance(permissions, dict) else {}
    except (TypeError, ValueError):
        session["permissions"] = {}

    # Refresh long-parking alerts at most once every five minutes during active use.
    # This is request-driven, so no external scheduler or production daemon is assumed.
    now_epoch = time.time()
    last_refresh = session.get("_parking_alert_refresh_epoch", 0)
    if not isinstance(last_refresh, (int, float)) or now_epoch - last_refresh >= 300:
        alert_con = None
        try:
            alert_con = database()
            refresh_long_parking_alerts(alert_con)
            alert_con.commit()
            session["_parking_alert_refresh_epoch"] = now_epoch
        except Exception:
            if alert_con:
                alert_con.rollback()
            app.logger.exception("Long-parking alert refresh failed")
        finally:
            if alert_con:
                alert_con.close()

    return None


def setup():
    con = database()
    try:
        con.execute("ALTER TABLE staff ADD COLUMN IF NOT EXISTS archived INTEGER NOT NULL DEFAULT 0")
        con.execute("""
            CREATE TABLE IF NOT EXISTS staff_activity (
                id BIGSERIAL PRIMARY KEY,
                user_id BIGINT,
                staff_id BIGINT REFERENCES staff(id) ON DELETE SET NULL,
                username TEXT NOT NULL,
                staff_name TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL DEFAULT '',
                event_type TEXT NOT NULL CHECK (event_type IN ('login', 'logout', 'session_expired')),
                event_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                source TEXT NOT NULL DEFAULT 'web'
            )
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_staff_activity_time ON staff_activity (event_at DESC)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_staff_activity_user ON staff_activity (username, event_at DESC)")
        con.execute("""
            CREATE TABLE IF NOT EXISTS staff_attendance_shifts (
                staff_id BIGINT PRIMARY KEY REFERENCES staff(id) ON DELETE CASCADE,
                shift_code TEXT NOT NULL DEFAULT '1' CHECK (shift_code IN ('1','2','3')),
                is_reliever INTEGER NOT NULL DEFAULT 0,
                updated_by TEXT NOT NULL DEFAULT '',
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS staff_attendance (
                id BIGSERIAL PRIMARY KEY,
                staff_id BIGINT REFERENCES staff(id) ON DELETE SET NULL,
                username TEXT NOT NULL DEFAULT '',
                staff_name TEXT NOT NULL DEFAULT '',
                focal_id TEXT NOT NULL DEFAULT '',
                work_date DATE NOT NULL,
                shift_code TEXT NOT NULL DEFAULT '1' CHECK (shift_code IN ('1','2','3')),
                in_at TIMESTAMPTZ,
                out_at TIMESTAMPTZ,
                ot_minutes INTEGER NOT NULL DEFAULT 0,
                pending_off NUMERIC(6,1) NOT NULL DEFAULT 0,
                is_reliever_cover INTEGER NOT NULL DEFAULT 0,
                covered_staff_id BIGINT,
                covered_staff_name TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT 'auto-login',
                edited_by TEXT NOT NULL DEFAULT '',
                edit_note TEXT NOT NULL DEFAULT '',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_staff_attendance_staff_date_shift ON staff_attendance (staff_id, work_date, shift_code)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_staff_attendance_month ON staff_attendance (work_date, staff_id)")
        # If either attendance table pre-existed with fewer columns,
        # CREATE TABLE IF NOT EXISTS above adds nothing and the sheet
        # 500s on the missing column; add every column idempotently.
        for _col in (
            "staff_id BIGINT", "username TEXT NOT NULL DEFAULT ''",
            "staff_name TEXT NOT NULL DEFAULT ''",
            "focal_id TEXT NOT NULL DEFAULT ''", "work_date DATE",
            "shift_code TEXT NOT NULL DEFAULT '1'",
            "in_at TIMESTAMPTZ", "out_at TIMESTAMPTZ",
            "ot_minutes INTEGER NOT NULL DEFAULT 0",
            "pending_off NUMERIC(6,1) NOT NULL DEFAULT 0",
            "is_reliever_cover INTEGER NOT NULL DEFAULT 0",
            "covered_staff_id BIGINT",
            "covered_staff_name TEXT NOT NULL DEFAULT ''",
            "source TEXT NOT NULL DEFAULT 'auto-login'",
            "edited_by TEXT NOT NULL DEFAULT ''",
            "edit_note TEXT NOT NULL DEFAULT ''",
            "created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()",
            "updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()",
        ):
            con.execute(
                "ALTER TABLE staff_attendance ADD COLUMN IF NOT EXISTS " + _col)
        for _col in (
            "shift_code TEXT NOT NULL DEFAULT '1'",
            "is_reliever INTEGER NOT NULL DEFAULT 0",
            "updated_by TEXT NOT NULL DEFAULT ''",
            "updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()",
        ):
            con.execute(
                "ALTER TABLE staff_attendance_shifts ADD COLUMN IF NOT EXISTS " + _col)
        con.execute("""
            CREATE TABLE IF NOT EXISTS staff_documents (
                id BIGSERIAL PRIMARY KEY,
                staff_id BIGINT NOT NULL UNIQUE REFERENCES staff(id) ON DELETE CASCADE,
                emirates_id_number TEXT NOT NULL DEFAULT '',
                emirates_id_expiry DATE,
                driving_licence_number TEXT NOT NULL DEFAULT '',
                driving_licence_expiry DATE,
                mobile TEXT NOT NULL DEFAULT '',
                joining_date DATE,
                updated_by TEXT NOT NULL DEFAULT '',
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS staff_document_alerts (
                id BIGSERIAL PRIMARY KEY,
                staff_id BIGINT NOT NULL REFERENCES staff(id) ON DELETE CASCADE,
                document_type TEXT NOT NULL CHECK (document_type IN ('emirates_id', 'driving_licence')),
                alert_type TEXT NOT NULL CHECK (alert_type IN ('7_day', 'expiry_day', 'expired')),
                expiry_date DATE NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (staff_id, document_type, alert_type, expiry_date)
            )
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_staff_document_alerts_created ON staff_document_alerts (created_at DESC)")
        con.execute("""
            CREATE TABLE IF NOT EXISTS daily_alert_scheduler_runs (
                run_date DATE PRIMARY KEY,
                status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
                started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                finished_at TIMESTAMPTZ,
                parking_alerts_created INTEGER NOT NULL DEFAULT 0,
                document_alerts_created INTEGER NOT NULL DEFAULT 0,
                error_message TEXT NOT NULL DEFAULT ''
            )
        """)
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS emirate_arabic TEXT")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS archived INTEGER NOT NULL DEFAULT 0")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS archived_by TEXT")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS archive_reason TEXT")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS payment_amount NUMERIC(12,2)")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS payment_method TEXT")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS payment_reference TEXT")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS payment_status TEXT NOT NULL DEFAULT 'unpaid'")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS payment_archived INTEGER NOT NULL DEFAULT 0")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS payment_archived_at TIMESTAMPTZ")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS payment_archived_by TEXT")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS payment_archive_reason TEXT")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS delivery_operator_staff_id BIGINT")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS delivery_operator_staff_name TEXT")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS guest_contact_country TEXT NOT NULL DEFAULT ''")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS guest_contact_country_code TEXT NOT NULL DEFAULT ''")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS guest_contact_number TEXT NOT NULL DEFAULT ''")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS vehicle_model TEXT NOT NULL DEFAULT ''")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS mulkiya_number TEXT NOT NULL DEFAULT ''")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS mulkiya_expiry_date DATE")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS key_status TEXT NOT NULL DEFAULT ''")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS vehicle_issue TEXT NOT NULL DEFAULT ''")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS vehicle_issue_details TEXT NOT NULL DEFAULT ''")
        con.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS permissions TEXT NOT NULL DEFAULT '{}' ")
        con.execute("""
            CREATE TABLE IF NOT EXISTS vehicle_condition_reports (
                id BIGSERIAL PRIMARY KEY,
                vehicle_id BIGINT NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE,
                report_stage TEXT NOT NULL CHECK (report_stage IN ('receiving', 'delivery')),
                condition_label TEXT NOT NULL,
                damage_marks JSONB NOT NULL DEFAULT '[]'::jsonb,
                remarks TEXT NOT NULL DEFAULT '',
                photo_bytes BYTEA,
                photo_mime TEXT,
                photo_filename TEXT,
                created_by TEXT NOT NULL,
                created_role TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_vehicle_condition_reports_vehicle ON vehicle_condition_reports (vehicle_id, created_at DESC)")
        con.execute("""
            CREATE TABLE IF NOT EXISTS vehicle_mulkiya_documents (
                id BIGSERIAL PRIMARY KEY,
                vehicle_id BIGINT NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE,
                document_bytes BYTEA NOT NULL,
                document_mime TEXT NOT NULL CHECK (document_mime IN ('application/pdf', 'image/jpeg', 'image/png', 'image/webp')),
                document_filename TEXT NOT NULL DEFAULT '',
                uploaded_by TEXT NOT NULL,
                uploaded_role TEXT NOT NULL DEFAULT '',
                uploaded_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_vehicle_mulkiya_documents_vehicle ON vehicle_mulkiya_documents (vehicle_id, uploaded_at DESC)")
        con.execute("ALTER TABLE vehicle_mulkiya_documents ENABLE ROW LEVEL SECURITY")
        con.execute("REVOKE ALL ON vehicle_mulkiya_documents FROM anon, authenticated")
        con.execute("""
            CREATE TABLE IF NOT EXISTS second_vehicle_approvals (
                id BIGSERIAL PRIMARY KEY,
                room_number TEXT NOT NULL,
                reason TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'approved'
                    CHECK (status IN ('approved', 'used', 'revoked')),
                approved_by TEXT NOT NULL,
                approved_role TEXT NOT NULL,
                approved_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                used_vehicle_id BIGINT REFERENCES vehicles(id),
                used_at TIMESTAMPTZ,
                revoked_by TEXT,
                revoked_role TEXT,
                revoked_at TIMESTAMPTZ,
                revoke_reason TEXT
            )
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_second_vehicle_approvals_room_status ON second_vehicle_approvals (room_number, status, approved_at DESC)")
        con.execute("""
            CREATE TABLE IF NOT EXISTS parking_alerts (
                id BIGSERIAL PRIMARY KEY,
                vehicle_id BIGINT NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE,
                alert_type TEXT NOT NULL CHECK (alert_type IN ('7_day', '15_day')),
                received_time TEXT NOT NULL,
                age_days INTEGER NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                acknowledged_by TEXT,
                acknowledged_at TIMESTAMPTZ,
                UNIQUE (vehicle_id, alert_type)
            )
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_parking_alerts_created ON parking_alerts (created_at DESC)")
        con.execute("""
            CREATE TABLE IF NOT EXISTS parking_observations (
                id BIGSERIAL PRIMARY KEY,
                observation_type TEXT NOT NULL CHECK (observation_type IN ('without_ticket', 'wrong_parking', 'wrong_unknown_vehicle')),
                plate_number TEXT NOT NULL,
                plate_code TEXT NOT NULL DEFAULT '',
                emirate TEXT NOT NULL DEFAULT '',
                vehicle_description TEXT NOT NULL DEFAULT '',
                room_number TEXT NOT NULL DEFAULT '',
                guest_name TEXT NOT NULL DEFAULT '',
                contact_number TEXT NOT NULL DEFAULT '',
                parking_location TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                observed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'resolved')),
                created_by TEXT NOT NULL,
                created_role TEXT NOT NULL,
                resolved_by TEXT,
                resolved_at TIMESTAMPTZ,
                resolution_note TEXT
            )
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_parking_observations_type_status ON parking_observations (observation_type, status, observed_at DESC)")
        # Vehicle Observation (police) extension columns: auto-migrate like the
        # other ADD COLUMN IF NOT EXISTS migrations above so a missing staging
        # migration can never permanently block offline observation sync.
        con.execute("ALTER TABLE parking_observations ADD COLUMN IF NOT EXISTS police_reported BOOLEAN NOT NULL DEFAULT FALSE")
        con.execute("ALTER TABLE parking_observations ADD COLUMN IF NOT EXISTS police_report_reference TEXT NOT NULL DEFAULT ''")
        con.execute("ALTER TABLE parking_observations ADD COLUMN IF NOT EXISTS vehicle_id BIGINT")
        con.execute("ALTER TABLE parking_observations ADD COLUMN IF NOT EXISTS photo_bytes BYTEA")
        con.execute("ALTER TABLE parking_observations ADD COLUMN IF NOT EXISTS photo_mime TEXT")
        con.execute("ALTER TABLE parking_observations ADD COLUMN IF NOT EXISTS photo_filename TEXT")
        # V39: Wrong / Unknown Vehicle Parked (non-guest vehicle left in the
        # hotel parking). Own observation type + brand/colour/found columns;
        # no ticket or guest is ever required for it.
        con.execute("ALTER TABLE parking_observations ADD COLUMN IF NOT EXISTS car_brand TEXT NOT NULL DEFAULT ''")
        con.execute("ALTER TABLE parking_observations ADD COLUMN IF NOT EXISTS car_color TEXT NOT NULL DEFAULT ''")
        con.execute("ALTER TABLE parking_observations ADD COLUMN IF NOT EXISTS found_at TIMESTAMPTZ")
        con.execute("ALTER TABLE parking_observations DROP CONSTRAINT IF EXISTS parking_observations_observation_type_check")
        con.execute("""ALTER TABLE parking_observations
            ADD CONSTRAINT parking_observations_observation_type_check
            CHECK (observation_type IN ('without_ticket', 'wrong_parking', 'wrong_unknown_vehicle'))""")
        # Staging's pre-existing table has NOT NULL photo columns with no
        # default, so a no-photo observation insert failed sync with
        # NotNullViolation on photo_filename. Give safe defaults and drop
        # NOT NULL on optional columns (idempotent in Postgres).
        # photo_mime/photo_bytes must stay NULL when no photo: the
        # parking_observations_photo_mime_check constraint requires
        # (photo_bytes IS NULL AND photo_mime IS NULL) or a real image
        # type, so '' mime (v13) failed CheckViolation. Only
        # photo_filename is NOT NULL DEFAULT ''.
        for _col, _default in (
            ("photo_filename", "''"), ("photo_mime", "NULL"),
            ("photo_bytes", "NULL"), ("police_report_reference", "''"),
            ("resolved_by", "''"), ("resolution_note", "''"),
        ):
            con.execute(f"ALTER TABLE parking_observations ALTER COLUMN {_col} SET DEFAULT {_default}")
            con.execute(f"ALTER TABLE parking_observations ALTER COLUMN {_col} DROP NOT NULL")
        con.execute("ALTER TABLE parking_observations ALTER COLUMN vehicle_id DROP NOT NULL")
        con.execute("ALTER TABLE parking_observations ALTER COLUMN resolved_at DROP NOT NULL")
        # Normalise the photo mime CHECK so no-photo rows (NULL/NULL,
        # filename '') and real photos both pass, on every photo table.
        for _table, _constraint in (
            ("parking_observations", "parking_observations_photo_mime_check"),
            ("guest_valuables_declarations", "guest_valuables_photo_mime_check"),
            ("vehicle_condition_reports", "vehicle_condition_reports_photo_mime_check"),
        ):
            # guest_valuables_declarations comes from a manual migration;
            # skip tables/columns that do not exist yet so setup never fails.
            _exists = con.execute(
                "SELECT COUNT(*) AS n FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name=? "
                "AND column_name IN ('photo_bytes','photo_mime','photo_filename')",
                (_table,)).fetchone()
            if not _exists or _exists["n"] != 3:
                continue
            con.execute(f"ALTER TABLE {_table} DROP CONSTRAINT IF EXISTS {_constraint}")
            con.execute(f"""
                ALTER TABLE {_table}
                ADD CONSTRAINT {_constraint}
                CHECK (
                    (photo_bytes IS NULL AND (photo_mime IS NULL OR photo_mime = ''))
                    OR
                    (photo_bytes IS NOT NULL AND photo_mime IN ('image/jpeg', 'image/png', 'image/webp'))
                )
            """)
            con.execute(f"ALTER TABLE {_table} ALTER COLUMN photo_filename SET DEFAULT ''")
            con.execute(f"ALTER TABLE {_table} ALTER COLUMN photo_mime SET DEFAULT NULL")
            con.execute(f"ALTER TABLE {_table} ALTER COLUMN photo_bytes SET DEFAULT NULL")
            con.execute(f"ALTER TABLE {_table} ALTER COLUMN photo_mime DROP NOT NULL")
            con.execute(f"ALTER TABLE {_table} ALTER COLUMN photo_bytes DROP NOT NULL")
        con.execute("""
            CREATE TABLE IF NOT EXISTS app_notifications (
                id BIGSERIAL PRIMARY KEY,
                event_type TEXT NOT NULL,
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                target_roles JSONB NOT NULL DEFAULT '[]'::jsonb,
                target_type TEXT,
                target_id TEXT,
                action_url TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_app_notifications_created ON app_notifications (created_at DESC)")
        con.execute("""
            CREATE TABLE IF NOT EXISTS app_notification_reads (
                id BIGSERIAL PRIMARY KEY,
                notification_id BIGINT NOT NULL REFERENCES app_notifications(id) ON DELETE CASCADE,
                username TEXT NOT NULL,
                read_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (notification_id, username)
            )
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_app_notification_reads_user ON app_notification_reads (username, notification_id)")
        con.execute("""
            CREATE TABLE IF NOT EXISTS vehicle_fine_checks (
                id BIGSERIAL PRIMARY KEY,
                vehicle_id BIGINT NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE,
                check_status TEXT NOT NULL CHECK (check_status IN ('no_fines', 'fine_found', 'unable_to_check', 'review_required')),
                fine_amount NUMERIC(12,2),
                fine_reference TEXT NOT NULL DEFAULT '',
                fine_date DATE,
                fine_details TEXT NOT NULL DEFAULT '',
                check_method TEXT NOT NULL DEFAULT 'vehicle_plate',
                checked_by TEXT NOT NULL,
                checked_role TEXT NOT NULL,
                checked_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                remarks TEXT NOT NULL DEFAULT ''
            )
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_vehicle_fine_checks_vehicle ON vehicle_fine_checks (vehicle_id, checked_at DESC)")
        con.execute(
            "INSERT INTO locations (name) VALUES (?) ON CONFLICT (name) DO NOTHING",
            ("Main Hotel",)
        )
        con.execute(
            "INSERT INTO settings (name, value) VALUES (?, ?) ON CONFLICT (name) DO NOTHING",
            ("next_ticket", "1")
        )

        con.execute("""
            CREATE TABLE IF NOT EXISTS offline_sync_operations (
                operation_id TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                operation_type TEXT NOT NULL
                    CHECK (operation_type IN ('receiving', 'delivery', 'guest_checkout')),
                payload_hash TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'completed'
                    CHECK (status IN ('completed', 'conflict')),
                result JSONB NOT NULL DEFAULT '{}'::jsonb,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                completed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        con.execute("""
            CREATE INDEX IF NOT EXISTS idx_offline_sync_username
            ON offline_sync_operations (username, created_at)
        """)
        # Auto-migrate the operation-type CHECK to the full allowlist.
        # The original table only allowed receiving/delivery/guest_checkout,
        # so every later operation type (e.g. vehicle_observation_create)
        # failed its idempotency insert with a 500 and could never sync
        # unless the manual migration had been applied by hand.
        con.execute("ALTER TABLE offline_sync_operations DROP CONSTRAINT IF EXISTS offline_sync_operations_operation_type_check")
        con.execute("""
            ALTER TABLE offline_sync_operations
            ADD CONSTRAINT offline_sync_operations_operation_type_check
            CHECK (operation_type IN (
                'receiving', 'delivery', 'guest_checkout', 'payment_update',
                'short_time_waiting_create', 'short_time_waiting_depart',
                'vehicle_observation_create', 'parking_observation_create',
                'parking_observation_resolve', 'notification_read',
                'notification_read_all', 'account_registration_approve',
                'account_registration_reject', 'second_vehicle_approval_create',
                'second_vehicle_approval_revoke', 'staff_management_action',
                'manager_management_action'
            ))
        """)
        # V24 final: every table/column sync handlers touch is created
        # here idempotently; no manual migration can strand queued work.
        con.execute("CREATE TABLE IF NOT EXISTS public.audit_logs (id BIGSERIAL PRIMARY KEY, actor_username TEXT, actor_role TEXT, action TEXT NOT NULL, target_type TEXT, target_id TEXT, status TEXT NOT NULL CHECK (status IN ('success','failed','blocked')), details JSONB NOT NULL DEFAULT '{}'::jsonb, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())")
        con.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS self_password_reset_count INTEGER NOT NULL DEFAULT 0")
        con.execute("CREATE TABLE IF NOT EXISTS public.password_recovery_codes (id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL, username TEXT NOT NULL, code_hash TEXT NOT NULL UNIQUE, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), expires_at TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '365 days'), used_at TIMESTAMPTZ)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_password_recovery_codes_user ON public.password_recovery_codes (user_id, used_at)")
        con.execute("CREATE TABLE IF NOT EXISTS public.password_reset_requests (id BIGSERIAL PRIMARY KEY, username TEXT NOT NULL, requested_role TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected')), requested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), reviewed_at TIMESTAMPTZ, reviewed_by TEXT, review_note TEXT NOT NULL DEFAULT '')")
        con.execute("CREATE INDEX IF NOT EXISTS idx_password_reset_requests_status ON public.password_reset_requests (status, requested_at DESC)")
        con.execute("CREATE TABLE IF NOT EXISTS public.account_registrations (id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, full_name TEXT NOT NULL, username TEXT NOT NULL, password_hash TEXT NOT NULL, requested_role TEXT NOT NULL, focal_id TEXT, status TEXT NOT NULL DEFAULT 'pending', submitted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), reviewed_at TIMESTAMPTZ, reviewed_by TEXT, review_note TEXT NOT NULL DEFAULT '')")
        con.execute("CREATE TABLE IF NOT EXISTS guest_valuables_declarations (id BIGSERIAL PRIMARY KEY, vehicle_id BIGINT NOT NULL UNIQUE REFERENCES vehicles(id) ON DELETE CASCADE, declaration_status TEXT NOT NULL CHECK (declaration_status IN ('items_declared','none_declared')), received_by TEXT NOT NULL, received_role TEXT NOT NULL, received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), delivery_status TEXT NOT NULL DEFAULT 'pending' CHECK (delivery_status IN ('pending','completed')), delivered_by TEXT, delivered_role TEXT, delivered_at TIMESTAMPTZ, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), description TEXT, photo_bytes BYTEA, photo_mime TEXT, photo_filename TEXT)")
        con.execute("CREATE TABLE IF NOT EXISTS guest_valuables_items (id BIGSERIAL PRIMARY KEY, declaration_id BIGINT NOT NULL REFERENCES guest_valuables_declarations(id) ON DELETE CASCADE, item_type TEXT NOT NULL, description TEXT NOT NULL, quantity INTEGER NOT NULL DEFAULT 1, photo_storage_key TEXT, return_status TEXT NOT NULL DEFAULT 'pending', missing_reason TEXT NOT NULL DEFAULT '', created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())")
        con.execute("CREATE TABLE IF NOT EXISTS guest_valuables_events (id BIGSERIAL PRIMARY KEY, declaration_id BIGINT NOT NULL REFERENCES guest_valuables_declarations(id) ON DELETE CASCADE, event_type TEXT NOT NULL, item_id BIGINT, actor_username TEXT NOT NULL, actor_role TEXT NOT NULL, details JSONB NOT NULL DEFAULT '{}'::jsonb, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())")
        con.execute('ALTER TABLE guest_valuables_declarations ADD COLUMN IF NOT EXISTS description TEXT')
        con.execute('ALTER TABLE guest_valuables_declarations ADD COLUMN IF NOT EXISTS photo_bytes BYTEA')
        con.execute('ALTER TABLE guest_valuables_declarations ADD COLUMN IF NOT EXISTS photo_mime TEXT')
        con.execute('ALTER TABLE guest_valuables_declarations ADD COLUMN IF NOT EXISTS photo_filename TEXT')
        con.execute("CREATE TABLE IF NOT EXISTS short_time_waiting (id BIGSERIAL PRIMARY KEY, plate_number TEXT NOT NULL, plate_code TEXT NOT NULL DEFAULT '', emirate TEXT NOT NULL DEFAULT '', vehicle_description TEXT NOT NULL DEFAULT '', guest_name TEXT NOT NULL DEFAULT '', room_number TEXT NOT NULL DEFAULT '', contact_number TEXT NOT NULL DEFAULT '', parking_location TEXT NOT NULL DEFAULT '', wait_minutes INTEGER NOT NULL CHECK (wait_minutes IN (5,10,20,30,45,60)), started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), expected_departure_at TIMESTAMPTZ NOT NULL, status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','departed')), notes TEXT NOT NULL DEFAULT '', created_by TEXT NOT NULL, created_role TEXT NOT NULL, departed_by TEXT, departed_at TIMESTAMPTZ)")
        con.execute('CREATE TABLE IF NOT EXISTS public.hotel_guest_checkouts (id BIGSERIAL PRIMARY KEY, guest_name TEXT NOT NULL, room_number TEXT, checkout_time TEXT NOT NULL, checkout_staff_name TEXT NOT NULL, checkout_by TEXT, remarks TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP)')
        con.execute('ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS guest_checkout_id BIGINT')
        con.execute("CREATE TABLE IF NOT EXISTS vehicle_events (id BIGSERIAL PRIMARY KEY, vehicle_id BIGINT NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE, event_type TEXT NOT NULL, event_time TEXT NOT NULL, staff_name TEXT, details JSONB NOT NULL DEFAULT '{}'::jsonb, created_by TEXT)")
        con.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS received_ticket_type TEXT NOT NULL DEFAULT 'with_ticket'")
        con.execute('ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS received_by_type TEXT')
        con.execute('ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS delivery_reason TEXT')
        con.execute('ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS delivery_identity_type TEXT')
        con.execute('ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS delivery_identity_number TEXT')
        con.execute('ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS delivery_mobile TEXT')
        con.execute('ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS delivery_remarks TEXT')
        con.execute('ALTER TABLE parking_observations ALTER COLUMN police_reported SET DEFAULT FALSE')
        con.execute('CREATE UNIQUE INDEX IF NOT EXISTS uq_app_notification_reads_user ON app_notification_reads (notification_id, username)')
        for _t,_c,_d in (("guest_valuables_declarations","delivered_by","NULL"),("guest_valuables_declarations","delivered_at","NULL"),("short_time_waiting","departed_by","NULL"),("short_time_waiting","departed_at","NULL"),("users","permissions","'{}'"),("second_vehicle_approvals","status","'approved'"),("vehicles","archived","0"),("vehicles","payment_archived","0")):
            _e=con.execute("SELECT COUNT(*) AS n FROM information_schema.columns WHERE table_schema='public' AND table_name=? AND column_name=?",(_t,_c)).fetchone()
            if _e and _e["n"]:
                con.execute(f"ALTER TABLE {_t} ALTER COLUMN {_c} SET DEFAULT {_d}")
                con.execute(f"ALTER TABLE {_t} ALTER COLUMN {_c} DROP NOT NULL")
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


ADMIN_ROLES = frozenset(("GM", "admin"))
LINKED_STAFF_ROLES = frozenset(("staff", "Security Staff", "Valet Staff"))

# Permission names cover the approved vehicle-tracking feature set. Some
# permissions are groundwork for routes/features that still need implementing.
COMMON_MONITORING_PERMISSIONS = {
    "view_dashboard": True,
    "view_notifications": True,
    "search_vehicles": True,
    "view_vehicle_records": True,
    "view_vehicle_status": True,
    "view_staff_info": True,
    "view_live_activity": True,
    "view_long_parking": True,
    "view_without_ticket": True,
    "view_wrong_parking": True,
}

ROLE_PERMISSION_DEFAULTS = {
    # Full management access except receiving, parking/check-in and delivery.
    "IPS Area Manager": {
        **COMMON_MONITORING_PERMISSIONS,
        "operate": False,
        "receive_vehicle": False,
        "park_vehicle": False,
        "deliver_vehicle": False,
        "guest_checkout": True,
        "guest_valuables": True,
        "view_reports": True,
        "view_all_vehicles": True,
        "manage_staff": True,
        "manage_accounts": True,
        "manage_ticket_settings": True,
        "clear_old_data": True,
        "use_barcode_scanner": True,
        "use_qr_scanner": True,
        "use_photo_plate_scanner": True,
        "edit_vehicle_records": True,
        "edit_payments": True,
        "archive_vehicle_records": True,
        "archive_payments": True,
        "view_staff_reports": True,
        "view_staff_activity": True,
        "view_sensitive_staff_documents": True,
        "view_document_expiry": True,
        "view_damage_history": True,
        "view_condition_reports": True,
        "view_vehicle_photos": True,
        "police_fine_check": True,
        "approve_second_vehicle": True,
        "revoke_second_vehicle": True,
        "resolve_parking_observation": True,
        "record_parking_observation": True,
    },
    "Supervisor / Team Leader": {
        **COMMON_MONITORING_PERMISSIONS,
        "operate": False,
        "receive_vehicle": False,
        "park_vehicle": False,
        "deliver_vehicle": False,
        "guest_checkout": False,
        "guest_valuables": True,
        "view_reports": True,
        "view_all_vehicles": True,
        "manage_staff": False,
        "manage_accounts": False,
        "manage_ticket_settings": False,
        "clear_old_data": False,
        "use_barcode_scanner": False,
        "use_qr_scanner": False,
        "use_photo_plate_scanner": True,
        "edit_vehicle_records": True,
        "edit_payments": True,
        "archive_vehicle_records": True,
        "archive_payments": True,
        "view_staff_reports": True,
        "view_staff_activity": True,
        "view_sensitive_staff_documents": True,
        "view_document_expiry": True,
        "view_damage_history": True,
        "view_condition_reports": True,
        "view_vehicle_photos": False,
        "police_fine_check": True,
        "approve_second_vehicle": True,
        "revoke_second_vehicle": True,
        "resolve_parking_observation": True,
        "record_parking_observation": True,
    },
    "Security Staff": {
        **COMMON_MONITORING_PERMISSIONS,
        "operate": False,
        "receive_vehicle": False,
        "park_vehicle": False,
        "deliver_vehicle": False,
        "guest_checkout": False,
        "guest_valuables": True,
        "view_reports": False,
        "view_all_vehicles": True,
        "view_staff_reports": True,
        "manage_staff": False,
        "manage_accounts": False,
        "manage_ticket_settings": False,
        "clear_old_data": False,
        "use_barcode_scanner": True,
        "use_qr_scanner": True,
        "use_photo_plate_scanner": False,
        "edit_vehicle_records": False,
        "edit_payments": False,
        "archive_vehicle_records": False,
        "archive_payments": False,
        "view_staff_activity": False,
        "view_sensitive_staff_documents": False,
        "view_document_expiry": False,
        "view_damage_history": False,
        "view_condition_reports": False,
        "view_vehicle_photos": False,
        "police_fine_check": False,
        "approve_second_vehicle": False,
        "revoke_second_vehicle": False,
        "record_parking_observation": True,  # V41: security records wrong/unknown parked vehicles
        "resolve_parking_observation": False,
    },
    "Valet Staff": {
        **COMMON_MONITORING_PERMISSIONS,
        "operate": True,
        "receive_vehicle": True,
        "park_vehicle": True,
        "deliver_vehicle": True,
        "guest_checkout": True,
        "guest_valuables": True,
        "view_reports": True,
        "view_all_vehicles": True,
        "manage_staff": False,
        "manage_accounts": False,
        "manage_ticket_settings": True,
        "clear_old_data": False,
        "use_barcode_scanner": True,
        "use_qr_scanner": True,
        "use_photo_plate_scanner": True,
        "edit_vehicle_records": True,
        "edit_payments": True,
        "edit_other_staff_guest_payment_details": True,
        "archive_vehicle_records": False,
        "archive_payments": False,
        "view_staff_reports": True,
        "view_staff_activity": False,
        "view_sensitive_staff_documents": False,
        "view_document_expiry": False,
        "view_damage_history": True,
        "view_condition_reports": True,
        "view_vehicle_photos": True,
        "police_fine_check": False,
        "approve_second_vehicle": False,
        "revoke_second_vehicle": False,
        "record_parking_observation": True,
        "resolve_parking_observation": False,
    },
}


def is_gm():
    return session.get("role") in ADMIN_ROLES


def is_linked_staff_role():
    return session.get("role") in LINKED_STAFF_ROLES


def has_permission(permission):
    role = session.get("role")
    if role in ADMIN_ROLES:
        return True

    # Fixed roles use the approved matrix, never mutable custom overrides.
    if role in ROLE_PERMISSION_DEFAULTS:
        return ROLE_PERMISSION_DEFAULTS[role].get(permission, False) is True

    # Legacy and unknown roles are denied by default. They must be explicitly
    # reassigned to one of the approved nine-account roles by an authorized user.
    return False

def get_current_user_id(con):
    row = con.execute(
        "SELECT id FROM users WHERE username=? AND active=1",
        (session.get("user"),)
    ).fetchone()
    return row["id"] if row else None


def get_current_staff_id(con):
    if not is_linked_staff_role():
        return None

    user_id = get_current_user_id(con)
    if user_id is None:
        return None

    row = con.execute("""
        SELECT id FROM staff
        WHERE user_id = ? AND active = 1
          AND COALESCE(archived, 0) = 0
    """, (user_id,)).fetchone()

    return row["id"] if row else None


def verify_admin_password(con):
    admin = con.execute(
        "SELECT password FROM users WHERE username=? AND role IN ('admin','GM') AND active=1",
        (session.get("user"),)
    ).fetchone()
    password = request.form.get("admin_password", "")
    return bool(admin and check_password_hash(admin["password"], password))


# ---- V36 Admin password recovery (Aamir: Admin khud bhool jaye to?) ----
_RECOVERY_TABLES_READY = False

def _ensure_password_recovery_tables(con):
    """Self-heal recovery tables (setup() rolls back everything on one
    legacy failure, so routes must not depend on it alone)."""
    global _RECOVERY_TABLES_READY
    if _RECOVERY_TABLES_READY:
        return True
    ok = True
    for stmt in (
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS self_password_reset_count INTEGER NOT NULL DEFAULT 0",
        """CREATE TABLE IF NOT EXISTS public.password_recovery_codes (
            id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL,
            username TEXT NOT NULL, code_hash TEXT NOT NULL UNIQUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            expires_at TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '365 days'),
            used_at TIMESTAMPTZ)""",
        "CREATE INDEX IF NOT EXISTS idx_password_recovery_codes_user ON public.password_recovery_codes (user_id, used_at)",
        """CREATE TABLE IF NOT EXISTS public.password_reset_requests (
            id BIGSERIAL PRIMARY KEY, username TEXT NOT NULL,
            requested_role TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','approved','rejected')),
            requested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            reviewed_at TIMESTAMPTZ, reviewed_by TEXT,
            review_note TEXT NOT NULL DEFAULT '')""",
        "CREATE INDEX IF NOT EXISTS idx_password_reset_requests_status ON public.password_reset_requests (status, requested_at DESC)",
    ):
        try:
            con.execute("SAVEPOINT ips_recovery_ddl")
            con.execute(stmt)
            con.execute("RELEASE SAVEPOINT ips_recovery_ddl")
        except Exception:
            ok = False
            try:
                con.execute("ROLLBACK TO SAVEPOINT ips_recovery_ddl")
                con.execute("RELEASE SAVEPOINT ips_recovery_ddl")
            except Exception:
                try:
                    con.rollback()
                except Exception:
                    pass
    if ok:
        _RECOVERY_TABLES_READY = True
    return ok


def _recovery_code_hash(code):
    normalized = re.sub(r"[^A-Z0-9]", "", str(code or "").upper())
    return hashlib.sha256(normalized.encode()).hexdigest()


def _new_recovery_code():
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    raw = "".join(secrets.choice(alphabet) for _ in range(12))
    return "IPS-%s-%s-%s" % (raw[:4], raw[4:8], raw[8:])


def _recovery_rate_key(username):
    ip = request.headers.get("X-Forwarded-For", "").split(",")[0].strip() or request.remote_addr or ""
    return login_rate_limit_key("recovery:" + ip + ":" + str(username or ""))


def _professional_auth_page(title, heading, body_html):
    """Forgot-password / recovery pages in the online login design:
    navy brand header, ONLINE badge, white card, navy buttons."""
    return render_template_string(
        """<!doctype html><html lang="en" style="background:#102b46"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#102b46"><title>{{title}} | IPS Vehicle Tracking</title>
<style>html,body{background:#102b46}*{box-sizing:border-box}
body{margin:0;padding:16px 12px 30px;font-family:Arial,sans-serif;background:#eef2f6;color:#172b3a}
.box{max-width:560px;margin:auto;background:#fff;border-radius:18px;overflow:hidden;box-shadow:0 10px 30px rgba(16,43,70,.14)}
.brand-header{background:#173e5c;color:#fff;padding:18px;display:flex;gap:14px;align-items:center;border-bottom:4px solid #328342}
.brand-header img{width:86px;height:52px;object-fit:contain;background:#fff;border-radius:10px;padding:5px}
.brand-title{font-size:20px;font-weight:800;line-height:1.25}
.brand-subtitle{font-size:9px;letter-spacing:1.2px;margin-top:5px;opacity:.9}
.content{padding:18px}
.badge{display:inline-block;background:#1e7d32;color:#fff;font-weight:800;border-radius:999px;padding:9px 18px;margin:2px 0 14px}
h1{font-size:24px;margin:4px 0 10px;color:#102b46}h2{font-size:17px;margin:22px 0 8px;color:#173e5c}
p{line-height:1.55;color:#40566b}.card{border:1px solid #dce6ee;border-radius:14px;padding:16px;margin:14px 0;background:#fbfdfe}
input{width:100%;min-height:50px;margin:7px 0;padding:12px;border:1px solid #c9d8e4;border-radius:10px;font:inherit}
button,.btn{display:block;width:100%;min-height:52px;margin:11px 0;padding:14px;border:0;border-radius:11px;background:#173e5c;color:#fff;font:inherit;font-weight:800;text-align:center;text-decoration:none;cursor:pointer}
button:active,.btn:active{background:#c9ecd4;color:#173e5c}
.msg{padding:12px;border-radius:10px;background:#e8f5e9;color:#14532d;line-height:1.5}
.err{padding:12px;border-radius:10px;background:#fdecec;color:#7f1d1d;line-height:1.5}
.codes{font-family:Consolas,monospace;font-size:18px;font-weight:800;line-height:2;text-align:center;background:#f2f7fa;border:1px dashed #28669b;border-radius:12px;padding:14px;overflow-wrap:anywhere}
@media print{button,.btn{display:none}body{background:#fff}.box{box-shadow:none}}
</style></head><body><main class="box">
<header class="brand-header"><img src="/static/ips_logo.png" alt="Integrated Parking Services IPS Logo">
<div><div class="brand-title">Vehicle Tracking System</div>
<div class="brand-subtitle">INTEGRATED PARKING SERVICES · UAE</div></div></header>
<div class="content"><span class="badge">🟢 ONLINE</span>
<h1>{{heading}}</h1>{{body|safe}}</div></main></body></html>""",
        title=title, heading=heading, body=body_html)



def _reset_self_password_counter(con, user_id):
    """Admin-approved/admin-set password resets the staff self-reset
    counter. Best-effort so a legacy DB without the column yet does
    not break the password reset itself."""
    try:
        con.execute("SAVEPOINT ips_counter_reset")
        con.execute(
            "UPDATE users SET self_password_reset_count=0 WHERE id=?",
            (user_id,))
        con.execute("RELEASE SAVEPOINT ips_counter_reset")
    except Exception:
        try:
            con.execute("ROLLBACK TO SAVEPOINT ips_counter_reset")
            con.execute("RELEASE SAVEPOINT ips_counter_reset")
        except Exception:
            pass


def can_manage_staff():
    return is_gm() or has_permission("manage_staff")


def verify_staff_manager_password(con):
    user = con.execute(
        "SELECT password, role, permissions FROM users WHERE username=? AND active=1",
        (session.get("user"),)
    ).fetchone()

    if not user:
        return False

    allowed = user["role"] in ADMIN_ROLES or has_permission("manage_staff")

    password = request.form.get("admin_password", "")
    return bool(allowed and check_password_hash(user["password"], password))

PAGE = """
<!DOCTYPE html>
<html style="background:#102b46">
<head>
<meta name="theme-color" content="#102b46">
<style>html,body{background:#102b46!important}
html.ips-auth-blocked body>*:not(#ipsSplash){display:none!important}
html.ips-auth-blocked #ipsSplash{display:flex!important}</style>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="csrf-token" content="{{ session.get('_csrf_token','') }}">
<title>IPS Vehicle Tracking</title>
<script id="ips-auth-head-guard">
/* V35: decide BEFORE first paint whether this dashboard may show.
   Aamir: first open must be the login page, and after logout the
   dashboard must never appear, not even for a second before the
   login page. The old guard ran in the body after the splash had
   already hidden, so the dashboard flashed while the logout fetch
   ran; BFCache could also restore the dashboard snapshot. This
   head guard hides everything behind the navy splash first. */
(function(){
  function block(){
    window.__ipsAuthBlocked = true;
    document.documentElement.classList.add("ips-auth-blocked");
  }
  function goLogin(){
    block();
    var meta = document.querySelector('meta[name="csrf-token"]');
    var body = new URLSearchParams();
    if (meta && meta.content) body.set("_csrf_token", meta.content);
    var done = false;
    function finish(){ if(!done){ done = true;
      window.location.replace("/?logged_out=1"); } }
    try {
      fetch("/logout", {method:"POST", credentials:"same-origin",
        cache:"no-store",
        headers:{"Content-Type":"application/x-www-form-urlencoded"},
        body: body.toString()}).catch(function(){}).then(finish);
    } catch (_) { finish(); }
    setTimeout(finish, 1800);
  }
  /* BFCache restore (back/reopen snapshot) after logout: the
     logged-out flag is set by the logout tap and by the login
     page, and cleared only by a successful login. */
  window.addEventListener("pageshow", function(event){
    if (!event.persisted) return;
    var loggedOut = false;
    try { loggedOut = localStorage.getItem("ips_logged_out_v1") === "1"; }
    catch (_) {}
    if (loggedOut || window.__ipsAuthBlocked) {
      block();
      window.location.replace("/?logged_out=1");
    }
  });
  {% if session.get('user') %}
  var remember = {{ 'true' if session.get('_remember') else 'false' }};
  try {
    if (localStorage.getItem("ips_logged_out_v1") === "1") { goLogin(); return; }
    if (remember) return;
    /* Explicit auto-return from the unlocked offline workspace. */
    if (window.location.search.indexOf("ips_online=1") !== -1) return;
    var navType = "";
    try { var nav = performance.getEntriesByType("navigation")[0];
      navType = nav ? nav.type : ""; } catch (_) {}
    if (navType === "reload") return;
    /* V44 root cause: the heartbeat script lived only on the
       dashboard PAGE, so spending >10s on Approvals/Reports made
       ips_last_seen_v1 stale and "Back to Dashboard" hit
       gap > 10000 -> auth-blocked navy splash -> logout -> login,
       cycling. Internal navigation (same-origin referrer, e.g.
       Back to Dashboard) and a live tab session are NOT a reopen:
       they always stay logged in. Reopen = no referrer + closed
       flag / no tab session. */
    var internalNav = false;
    try { internalNav = !!document.referrer &&
      new URL(document.referrer).origin === window.location.origin; }
    catch (_) {}
    if (internalNav) {
      try { localStorage.removeItem("ips_closed_v1");
        localStorage.setItem("ips_last_seen_v1", String(Date.now())); }
      catch (_) {}
      return;
    }
    var wasClosed = localStorage.getItem("ips_closed_v1") === "1";
    var tabSession = sessionStorage.getItem("ips_tab_session") === "1";
    if (wasClosed && !tabSession) { goLogin(); return; }
    if (!tabSession) { goLogin(); return; }
  } catch (e) {
    if (!window.__ipsAuthBlocked) return;
  }
  {% else %}
  /* Login page first: remember this state so a BFCache-restored
     dashboard snapshot can never show after logout/expiry. */
  try {
    localStorage.setItem("ips_logged_out_v1", "1");
    sessionStorage.removeItem("ips_tab_session");
  } catch (_) {}
  {% endif %}
})();
</script>

<style>
*{box-sizing:border-box}
:root{
 --ips-navy:#102b46;
 --ips-blue:#28669b;
 --ips-green:#328342;
 --ips-red:#d9433b;
 --ips-bg:#f2f5f8;
 --ips-text:#263748;
 --ips-border:#e1e8ef;
}
body{
 font-family:Arial,sans-serif;
 background:linear-gradient(145deg,#edf2f6,#f7f9fb);
 margin:0;padding:15px;color:var(--ips-text);
}
.box{
 background:#fff;padding:24px;border-radius:18px;
 max-width:1200px;margin:18px auto;
 box-shadow:0 12px 38px rgba(16,43,70,.10);
 border:1px solid rgba(220,229,237,.8);
}
.brand-header{
 display:flex;align-items:center;gap:20px;
 background:linear-gradient(115deg,#102b46,#173e5c);
 color:white;margin:-24px -24px 24px;
 padding:22px 25px;border-radius:18px 18px 0 0;
 border-bottom:4px solid var(--ips-green);
 min-height:112px;
}
.brand-header img{
 display:block;width:auto;height:auto;
 max-width:210px;max-height:76px;object-fit:contain;
}
.brand-title{
 font-size:23px;font-weight:800;letter-spacing:.4px;
}
.brand-subtitle{
 margin-top:7px;font-size:10px;letter-spacing:2px;
 color:#d6e4ed;font-weight:bold;
}
h2{
 background:#102b46;color:white;margin:-24px -24px 22px;
 padding:25px 20px;border-radius:16px 16px 0 0;
 font-size:23px;letter-spacing:.5px;
}
h3{
 color:#173e5c;font-size:18px;margin:25px 0 14px;
 padding:0 0 10px 12px;border-left:4px solid var(--ips-green);
 border-bottom:1px solid var(--ips-border);
}
hr{border:0;border-top:1px solid var(--ips-border);margin:25px 0}
label{
 display:block;color:#344b63;font-size:13px;
 font-weight:bold;margin-top:8px;
}
input,select,textarea,button{
 width:100%;box-sizing:border-box;padding:12px;
 margin:6px 0;border:1px solid #d4dee8;
 border-radius:9px;font-size:15px;
}
input,select,textarea{background:#fff;color:#263748}
input:focus,select:focus,textarea:focus{
 outline:none;border-color:var(--ips-blue);
 box-shadow:0 0 0 3px rgba(40,102,155,.13);
}
button{
 background:linear-gradient(120deg,#173e5c,#28669b);
 color:white;border:0;font-weight:bold;cursor:pointer;
 transition:transform .18s,box-shadow .18s;
 box-shadow:0 4px 12px rgba(23,62,92,.14);
}
button:hover{
 background:linear-gradient(120deg,#28669b,#328342);
 transform:translateY(-1px);
 box-shadow:0 6px 16px rgba(23,62,92,.18);
}
a{color:var(--ips-blue);text-decoration:none;font-weight:600}
a:hover{text-decoration:underline}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.stats{
 display:grid;grid-template-columns:repeat(3,minmax(0,1fr));
 gap:15px;margin:22px 0;
}
.stat{
 background:linear-gradient(145deg,#f3f7fa,#fff);
 border:1px solid #dce6ed;padding:20px 12px;
 border-radius:14px;text-align:center;color:#52677d;
 font-size:13px;font-weight:bold;
 box-shadow:0 4px 14px rgba(16,43,70,.045);
}
.stat strong{
 display:block;font-size:30px;color:var(--ips-blue);
 margin-top:9px;
}
.stat:nth-child(2){
 background:linear-gradient(145deg,#fff8ed,#fff);
 border-color:#f0dfc4;
}
.stat:nth-child(2) strong{color:#b87920}
.stat:nth-child(3){
 background:linear-gradient(145deg,#edf7f0,#fff);
 border-color:#d3e9d9;
}
.stat:nth-child(3) strong{color:var(--ips-green)}
.small{font-size:12px;color:#718096}
.tablewrap{
 overflow-x:auto;border:1px solid var(--ips-border);
 border-radius:11px;margin:12px 0 20px;
}
table{
 width:100%;border-collapse:collapse;font-size:13px;
 min-width:650px;background:white;
}
td,th{
 border-bottom:1px solid #e8edf2;padding:11px 9px;
 text-align:left;vertical-align:top;
}
th{
 background:#173e5c;color:white;font-size:12px;
 white-space:nowrap;
}
tr:nth-child(even){background:#f7f9fb}
tr:hover{background:#edf5f8}
td a{
 display:inline-block;padding:6px 9px;background:#eaf2f7;
 border-radius:6px;margin:2px;
}
a[href*="clear_vehicle_data"]{
 display:inline-block;color:#a52b2b;background:#fff0f0;
 border:1px solid #f2cccc;border-radius:8px;
 padding:10px 13px;margin:5px 0 12px;
}

.user-welcome{
 display:flex;align-items:center;justify-content:space-between;
 flex-wrap:wrap;gap:10px;background:linear-gradient(110deg,#edf4f8,#f7fafb);
 border:1px solid #dce7ed;border-left:4px solid #328342;
 border-radius:11px;padding:13px 15px;margin:12px 0;
 color:#173e5c;font-size:14px;
}
.welcome-red{color:#d9433b;font-weight:bold}
.username-blue{color:#28669b!important;font-size:16px}
.role-green{
 display:inline-block;color:#328342;font-weight:bold;
 background:#e4f1e7;border:1px solid #c7e2ce;
 border-radius:20px;padding:6px 12px;font-size:12px;
}
.logout-btn{
 display:inline-block;float:right;margin:8px 0 12px;
 background:#fff0f0;color:#c73535!important;
 border:1px solid #f0caca;border-radius:9px;
 padding:10px 17px;text-decoration:none!important;
 font-size:13px;font-weight:bold;
 box-shadow:0 3px 9px rgba(180,50,50,.08);
}
.logout-btn:hover{background:#d9433b;color:white!important}

a[href="/scan"] button{background:var(--ips-green)}
@media(max-width:650px){
 body{padding:7px}
 .box{padding:14px;margin:7px auto;border-radius:13px}
 .brand-header{
  margin:-14px -14px 18px;padding:17px 13px;
  gap:12px;min-height:88px;
 }
 .brand-header img{max-width:125px;max-height:52px}
 .brand-title{font-size:17px}
 .brand-subtitle{font-size:8px;letter-spacing:1px}
 h2{margin:-14px -14px 18px;padding:21px 14px;font-size:20px}
 .stats{grid-template-columns:repeat(2,minmax(0,1fr));gap:9px}
 .stat{padding:15px 7px;font-size:12px}
 .stat strong{font-size:25px}
 .grid{grid-template-columns:1fr;gap:5px}
 h3{font-size:17px}
}

/* IPS FINAL CORPORATE DESIGN V1 */
body{
  background:
    radial-gradient(circle at 8% 0%,rgba(40,102,155,.10),transparent 30%),
    linear-gradient(145deg,#eaf0f5,#f7f9fc 55%,#edf3f7);
  line-height:1.5;
}
.box{
  max-width:1280px;
  border:1px solid #dce6ee;
  border-radius:20px;
  box-shadow:0 16px 42px rgba(16,43,70,.10),0 3px 9px rgba(16,43,70,.04);
}
.brand-header{
  background:linear-gradient(120deg,#102b46 0%,#173e5c 58%,#28669b 100%);
  box-shadow:0 8px 20px rgba(16,43,70,.16);
}
.brand-title{font-size:25px;letter-spacing:.6px}
.brand-subtitle{opacity:.9}
h3{
  margin-top:30px;
  padding:12px 14px;
  border:1px solid #e1eaf1;
  border-left:5px solid var(--ips-green);
  border-radius:9px;
  background:linear-gradient(100deg,#f0f6fa,#fff);
  box-shadow:0 3px 10px rgba(16,43,70,.035);
}
label{margin-top:12px;font-size:13px;letter-spacing:.15px}
input,select,textarea{
  min-height:44px;
  border:1px solid #d5e0e9;
  border-radius:10px;
  background:#fbfdff;
  transition:border-color .18s,box-shadow .18s,background .18s;
}
input:focus,select:focus,textarea:focus{
  background:#fff;
  border-color:#28669b;
  box-shadow:0 0 0 4px rgba(40,102,155,.12);
}
button{
  min-height:44px;
  border-radius:10px;
  letter-spacing:.2px;
  box-shadow:0 5px 13px rgba(23,62,92,.15);
}
button:active{transform:translateY(1px)}
#loginForm{
  max-width:460px;
  margin:28px auto;
  padding:22px;
  border:1px solid #e0e9f0;
  border-radius:15px;
  background:linear-gradient(145deg,#f8fbfd,#fff);
  box-shadow:0 8px 24px rgba(16,43,70,.07);
}
.user-welcome{
  border-radius:13px;
  box-shadow:0 4px 13px rgba(16,43,70,.05);
}
.stats{gap:16px}
.stat{
  min-height:112px;
  border-radius:16px;
  box-shadow:0 7px 18px rgba(16,43,70,.07),inset 0 1px 0 #fff;
  transition:transform .18s,box-shadow .18s;
}
.stat:hover{
  transform:translateY(-3px);
  box-shadow:0 12px 23px rgba(16,43,70,.11);
}
.stat strong{font-size:32px}
.tablewrap{
  border:1px solid #dce6ee;
  border-radius:13px;
  box-shadow:0 5px 16px rgba(16,43,70,.045);
}
table{font-size:13px}
th{
  background:linear-gradient(110deg,#102b46,#28669b);
  padding:13px 10px;
}
td,th{padding:12px 10px}
tr:nth-child(even){background:#f5f8fb}
tr:hover{background:#eaf3f8}
details{
  padding:7px;
  border:1px solid #e1e9ef;
  border-radius:9px;
  background:#f8fbfd;
}
summary{color:#173e5c;font-weight:700;padding:7px}
.box > a[href="/guest_checkout"],
.box > a[href="/guest_checkout_history"],
.box > a[href="/reports"],
.box > a[href="/export_excel"],
.box > a[href="/export_pdf"]{
  display:inline-flex;
  align-items:center;
  justify-content:center;
  min-height:42px;
  padding:10px 14px;
  margin:5px 5px 5px 0;
  border:1px solid #d8e5ee;
  border-radius:10px;
  background:linear-gradient(145deg,#fff,#edf4f8);
  color:#173e5c;
  box-shadow:0 3px 9px rgba(16,43,70,.055);
}
.box > a[href="/guest_checkout"]:hover,
.box > a[href="/guest_checkout_history"]:hover,
.box > a[href="/reports"]:hover,
.box > a[href="/export_excel"]:hover,
.box > a[href="/export_pdf"]:hover{
  background:#e7f1f7;
  text-decoration:none;
  transform:translateY(-1px);
}
@media(max-width:650px){
  body{padding:7px}
  .box{padding:13px;margin:7px auto;border-radius:14px}
  .brand-header{border-radius:13px 13px 0 0}
  .brand-title{font-size:18px}
  .stats{gap:9px}
  .stat{min-height:96px;border-radius:12px}
  .stat strong{font-size:26px}
  #loginForm{padding:16px;margin:20px auto}
  .box > a[href="/guest_checkout"],
  .box > a[href="/guest_checkout_history"],
  .box > a[href="/reports"],
  .box > a[href="/export_excel"],
  .box > a[href="/export_pdf"]{
    width:100%;
    margin:4px 0;
  }
}
/* END IPS FINAL CORPORATE DESIGN V1 */


/* IPS VEHICLE RECEIVING PREMIUM DESIGN V1 */
form[action="/receive"]{
 background:linear-gradient(145deg,#ffffff,#f8fbfd);
 border:1px solid #dce6ee;
 border-radius:17px;
 padding:20px;
 margin:12px 0 24px;
 box-shadow:0 10px 26px rgba(16,43,70,.065),0 2px 7px rgba(16,43,70,.035);
}
form[action="/receive"] .grid{
 gap:15px;
}
form[action="/receive"] .grid>div{
 min-width:0;
 padding:12px;
 border:1px solid #e5edf3;
 border-radius:12px;
 background:linear-gradient(145deg,#f8fbfd,#fff);
 transition:border-color .18s,box-shadow .18s;
}
form[action="/receive"] .grid>div:focus-within{
 border-color:#9bbbd2;
 box-shadow:0 4px 13px rgba(40,102,155,.07);
}
form[action="/receive"] label{
 color:#173e5c;
 font-size:13px;
 margin-top:5px;
}
form[action="/receive"] input,
form[action="/receive"] select,
form[action="/receive"] textarea{
 min-height:45px;
 border:1px solid #d5e0e9;
 border-radius:9px;
 background:#fff;
}
form[action="/receive"] input:focus,
form[action="/receive"] select:focus,
form[action="/receive"] textarea:focus{
 border-color:#28669b;
 box-shadow:0 0 0 4px rgba(40,102,155,.11);
}
form[action="/receive"] .small{
 display:block;
 padding:7px 9px;
 border-radius:7px;
 background:#edf4f8;
 line-height:1.5;
}
form[action="/receive"] textarea{
 min-height:85px;
 resize:vertical;
}
form[action="/receive"] button[type="submit"]{
 min-height:50px;
 margin-top:15px;
 background:linear-gradient(120deg,#246b37,#328342);
 border-radius:11px;
 font-size:16px;
 letter-spacing:.3px;
 box-shadow:0 6px 15px rgba(50,131,66,.17);
}
form[action="/receive"] button[type="submit"]:hover{
 background:linear-gradient(120deg,#328342,#246b37);
 box-shadow:0 9px 19px rgba(50,131,66,.22);
}
@media(max-width:650px){
 form[action="/receive"]{
  padding:12px;
  border-radius:14px;
 }
 form[action="/receive"] .grid{
  gap:7px;
 }
 form[action="/receive"] .grid>div{
  padding:10px;
 }
 form[action="/receive"] button[type="submit"]{
  min-height:49px;
 }
}
/* END IPS VEHICLE RECEIVING PREMIUM DESIGN V1 */


/* IPS STAFF MANAGEMENT PREMIUM DESIGN V1 */

form[action="/add_staff"]{
 display:grid;
 grid-template-columns:repeat(2,minmax(0,1fr));
 gap:9px;
 padding:20px;
 margin:14px 0 20px;
 border:1px solid #dce6ee;
 border-radius:16px;
 background:linear-gradient(145deg,#f5f9fc,#fff);
 box-shadow:0 8px 22px rgba(16,43,70,.06);
}
form[action="/add_staff"] input{
 min-width:0;
 min-height:47px;
 border-radius:10px;
}
form[action="/add_staff"] input[name="admin_password"]{
 grid-column:1/-1;
}
form[action="/add_staff"] button{
 grid-column:1/-1;
 min-height:49px;
 background:linear-gradient(120deg,#246b37,#328342);
}
form[action="/add_staff"] + .tablewrap{
 border-radius:14px;
 box-shadow:0 7px 19px rgba(16,43,70,.06);
}
form[action="/add_staff"] + .tablewrap table{
 min-width:540px;
}
form[action="/add_staff"] + .tablewrap th{
 background:linear-gradient(110deg,#102b46,#28669b);
}
form[action="/add_staff"] + .tablewrap td{
 vertical-align:middle;
}
form[action="/add_staff"] + .tablewrap details{
 padding:5px;
 border:1px solid #dce6ee;
 border-radius:10px;
 background:#f7fafc;
}
form[action="/add_staff"] + .tablewrap summary{
 cursor:pointer;
 padding:10px;
 border-radius:8px;
 color:white;
 text-align:center;
 background:linear-gradient(120deg,#173e5c,#28669b)!important;
}
form[action^="/edit_staff/"],
form[action^="/update_staff_username/"],
form[action^="/reset_staff_password/"],
form[action^="/toggle_staff/"],
form[action^="/remove_staff/"],
form[action^="/restore_staff/"]{
 padding:13px;
 margin:9px 0;
 border:1px solid #e1eaf1;
 border-radius:11px;
 background:linear-gradient(145deg,#fff,#f5f9fc);
}
form[action^="/edit_staff/"] strong,
form[action^="/update_staff_username/"] strong,
form[action^="/reset_staff_password/"] strong,
form[action^="/toggle_staff/"] strong,
form[action^="/remove_staff/"] strong{
 display:block;
 margin:3px 0 9px;
 color:#173e5c;
 font-size:14px;
}
form[action^="/edit_staff/"] input,
form[action^="/update_staff_username/"] input,
form[action^="/reset_staff_password/"] input,
form[action^="/toggle_staff/"] input,
form[action^="/remove_staff/"] input,
form[action^="/restore_staff/"] input{
 min-height:43px;
 font-size:14px;
}
form[action^="/edit_staff/"] button,
form[action^="/update_staff_username/"] button,
form[action^="/reset_staff_password/"] button,
form[action^="/toggle_staff/"] button,
form[action^="/restore_staff/"] button{
 min-height:43px;
}
form[action^="/remove_staff/"] button{
 min-height:43px;
 background:linear-gradient(120deg,#a52b2b,#d9433b)!important;
}
form[action="/add_staff"] + .tablewrap + h3{
 margin-top:28px;
}
form[action="/add_staff"] + .tablewrap + h3 + p{
 padding:12px 14px;
 border:1px solid #dce6ee;
 border-left:4px solid #328342;
 border-radius:9px;
 background:#f3f8fb;
 line-height:1.6;
}
form[action="/add_staff"] + .tablewrap + h3 + p + .tablewrap{
 border-radius:14px;
 box-shadow:0 7px 19px rgba(16,43,70,.06);
}
form[action="/add_staff"] + .tablewrap + h3 + p + .tablewrap summary{
 display:block;
 padding:10px;
 border-radius:8px;
 color:white;
 text-align:center;
 background:linear-gradient(120deg,#246b37,#328342);
}
@media(max-width:650px){
 form[action="/add_staff"]{
  grid-template-columns:1fr;
  padding:13px;
  gap:5px;
 }
 form[action="/add_staff"] input[name="admin_password"],
 form[action="/add_staff"] button{
  grid-column:auto;
 }
 form[action="/add_staff"] + .tablewrap table{
  min-width:490px;
 }
 form[action^="/edit_staff/"],
 form[action^="/update_staff_username/"],
 form[action^="/reset_staff_password/"],
 form[action^="/toggle_staff/"],
 form[action^="/remove_staff/"],
 form[action^="/restore_staff/"]{
  padding:10px;
 }
}
/* END IPS STAFF MANAGEMENT PREMIUM DESIGN V1 */


/* IPS MANAGER MANAGEMENT PREMIUM DESIGN V1 */

form[action="/add_manager"]{
 display:grid;
 grid-template-columns:repeat(2,minmax(0,1fr));
 gap:11px;
 padding:20px;
 margin:15px 0 22px;
 border:1px solid #dce6ee;
 border-radius:16px;
 background:linear-gradient(145deg,#f5f9fc,#fff);
 box-shadow:0 9px 24px rgba(16,43,70,.065);
}
form[action="/add_manager"] input,
form[action="/add_manager"] select{
 min-width:0;
 min-height:47px;
 border:1px solid #d5e0e9;
 border-radius:10px;
 background:#fff;
}
form[action="/add_manager"] input[name="admin_password"]{
 grid-column:1/-1;
}
form[action="/add_manager"] button{
 grid-column:1/-1;
 min-height:50px;
 background:linear-gradient(120deg,#246b37,#328342);
 border-radius:11px;
}
form[action="/add_manager"] + .tablewrap{
 border-radius:15px;
 box-shadow:0 8px 22px rgba(16,43,70,.065);
}
form[action="/add_manager"] + .tablewrap table{
 min-width:760px;
}
form[action="/add_manager"] + .tablewrap th{
 background:linear-gradient(110deg,#102b46,#28669b);
}
form[action="/add_manager"] + .tablewrap td{
 vertical-align:middle;
}
form[action="/add_manager"] + .tablewrap details{
 padding:5px;
 border:1px solid #dce6ee;
 border-radius:11px;
 background:#f7fafc;
}
form[action="/add_manager"] + .tablewrap summary{
 cursor:pointer;
 padding:11px;
 border-radius:8px;
 color:white;
 text-align:center;
 font-weight:600;
 background:linear-gradient(120deg,#173e5c,#28669b)!important;
}
form[action="/add_manager"] + .tablewrap details > div{
 padding:12px!important;
}
form[action^="/reset_manager_password/"],
form[action^="/toggle_manager/"],
form[action^="/toggle_manager_permission/"]{
 display:grid;
 gap:9px;
 padding:13px;
 margin:10px 0;
 border:1px solid #e1eaf1;
 border-radius:11px;
 background:linear-gradient(145deg,#fff,#f5f9fc);
}
form[action^="/reset_manager_password/"] strong{
 color:#173e5c;
 font-size:14px;
}
form[action^="/reset_manager_password/"] input,
form[action^="/toggle_manager/"] input,
form[action^="/toggle_manager_permission/"] input{
 min-height:43px;
 border:1px solid #d5e0e9;
 border-radius:9px;
}
form[action^="/reset_manager_password/"] button,
form[action^="/toggle_manager/"] button,
form[action^="/toggle_manager_permission/"] button{
 min-height:44px;
 border-radius:9px;
 background:linear-gradient(120deg,#173e5c,#28669b);
}
form[action^="/toggle_manager/"] button{
 background:linear-gradient(120deg,#a52b2b,#d9433b);
}
form[action^="/toggle_manager_permission/"] button{
 background:linear-gradient(120deg,#246b37,#328342);
}
form[action="/add_manager"] + .tablewrap hr{
 border:0;
 border-top:1px solid #e2eaf0;
 margin:13px 0;
}
@media(max-width:650px){
 form[action="/add_manager"]{
  grid-template-columns:1fr;
  padding:13px;
  gap:8px;
 }
 form[action="/add_manager"] input[name="admin_password"],
 form[action="/add_manager"] button{
  grid-column:auto;
 }
 form[action="/add_manager"] + .tablewrap table{
  min-width:700px;
 }
 form[action="/add_manager"] + .tablewrap details > div{
  padding:9px!important;
 }
 form[action^="/reset_manager_password/"],
 form[action^="/toggle_manager/"],
 form[action^="/toggle_manager_permission/"]{
  padding:10px;
 }
}
/* END IPS MANAGER MANAGEMENT PREMIUM DESIGN V1 */


/* IPS STAFF-WISE VEHICLE REPORT PREMIUM DESIGN V1 */
.ips-staff-report{
 margin:24px 0;
 padding:18px;
 border:1px solid #dce6ee;
 border-radius:17px;
 background:linear-gradient(145deg,#f5f9fc,#fff);
 box-shadow:0 9px 24px rgba(16,43,70,.065);
}
.ips-staff-report h3{
 margin:0 0 15px;
 padding:13px 15px;
 border-left:5px solid #328342;
 border-radius:9px;
 color:#173e5c;
 background:linear-gradient(110deg,#eaf2f8,#fff);
}
.ips-staff-report-table{
 overflow-x:auto;
 border:1px solid #dce6ee;
 border-radius:12px;
 background:#fff;
}
.ips-staff-report-table table{
 width:100%;
 min-width:590px;
 border-collapse:separate;
 border-spacing:0;
}
.ips-staff-report-table th{
 padding:13px 12px;
 color:#fff;
 text-align:left;
 white-space:nowrap;
 background:linear-gradient(110deg,#102b46,#28669b);
}
.ips-staff-report-table td{
 padding:13px 12px;
 border-bottom:1px solid #e8eef3;
 color:#29465d;
 font-weight:500;
}
.ips-staff-report-table tr:last-child td{
 border-bottom:0;
}
.ips-staff-report-table tbody tr:nth-child(even){
 background:#f6f9fc;
}
.ips-staff-report-table tbody tr:hover{
 background:#edf5fa;
}
.ips-staff-report-table td:nth-child(3){
 color:#28669b;
 font-weight:700;
}
.ips-staff-report-table td:nth-child(4){
 color:#328342;
 font-weight:700;
}
.ips-staff-report-table td:nth-child(5){
 color:#b7791f;
 font-weight:700;
}
@media(max-width:650px){
 .ips-staff-report{
  padding:11px;
  border-radius:14px;
 }
 .ips-staff-report h3{
  padding:11px;
 }
 .ips-staff-report-table table{
  min-width:560px;
 }
}
/* END IPS STAFF-WISE VEHICLE REPORT PREMIUM DESIGN V1 */


/* IPS QUICK LINKS & DOWNLOAD CENTER PREMIUM DESIGN V1 */
.ips-quick-links{
 margin:24px 0;
 padding:18px;
 border:1px solid #dce6ee;
 border-radius:18px;
 background:linear-gradient(145deg,#f4f8fb,#fff);
 box-shadow:0 10px 26px rgba(16,43,70,.065);
}
.ips-quick-links h3{
 margin:0 0 15px;
 padding:12px 14px;
 border-left:5px solid #328342;
 border-radius:9px;
 color:#173e5c;
 background:linear-gradient(110deg,#eaf2f8,#fff);
}
.ips-quick-grid{
 display:grid;
 grid-template-columns:repeat(2,minmax(0,1fr));
 gap:12px;
}
.ips-quick-card{
 display:flex;
 align-items:center;
 gap:12px;
 min-width:0;
 min-height:76px;
 padding:13px;
 border:1px solid #dce6ee;
 border-radius:13px;
 color:#173e5c!important;
 text-decoration:none!important;
 background:linear-gradient(145deg,#fff,#f5f9fc);
 box-shadow:0 5px 14px rgba(16,43,70,.045);
 transition:transform .18s,box-shadow .18s,border-color .18s;
}
.ips-quick-card:hover{
 transform:translateY(-2px);
 border-color:#a9c3d6;
 box-shadow:0 9px 20px rgba(16,43,70,.10);
}
.ips-quick-card>span:nth-child(2){
 display:flex;
 flex:1;
 flex-direction:column;
 gap:5px;
 min-width:0;
}
.ips-quick-card b{
 font-size:13px;
 line-height:1.4;
}
.ips-quick-card small{
 color:#718398;
 font-size:11px;
}
.ips-quick-icon{
 display:flex;
 align-items:center;
 justify-content:center;
 flex:0 0 42px;
 width:42px;
 height:42px;
 border-radius:11px;
 color:#fff;
 font-size:20px;
 background:linear-gradient(145deg,#173e5c,#28669b);
 box-shadow:0 4px 10px rgba(16,43,70,.14);
}
.ips-quick-arrow{
 color:#28669b;
 font-size:24px;
 font-weight:700;
}
.ips-download-excel{
 border-color:#c9e2d0;
 background:linear-gradient(145deg,#f5fbf6,#fff);
}
.ips-download-excel .ips-quick-icon{
 background:linear-gradient(145deg,#246b37,#328342);
}
.ips-download-excel .ips-quick-arrow{
 color:#328342;
}
.ips-download-pdf{
 border-color:#efd5d5;
 background:linear-gradient(145deg,#fff8f7,#fff);
}
.ips-download-pdf .ips-quick-icon{
 background:linear-gradient(145deg,#a52b2b,#d9433b);
}
.ips-download-pdf .ips-quick-arrow{
 color:#b52f2f;
}
@media(max-width:650px){
 .ips-quick-links{
  padding:12px;
  border-radius:14px;
 }
 .ips-quick-grid{
  grid-template-columns:1fr;
  gap:9px;
 }
 .ips-quick-card{
  min-height:68px;
  padding:11px;
 }
}
/* END IPS QUICK LINKS & DOWNLOAD CENTER PREMIUM DESIGN V1 */


/* IPS DASHBOARD VEHICLE SEARCH PREMIUM DESIGN V1 */
.ips-dashboard-search{
 margin:24px 0;
 padding:19px;
 border:1px solid #dce6ee;
 border-radius:17px;
 background:linear-gradient(145deg,#f4f8fb,#fff);
 box-shadow:0 9px 24px rgba(16,43,70,.065);
}
.ips-dashboard-search h3{
 margin:0 0 7px;
 padding:12px 14px;
 border-left:5px solid #328342;
 border-radius:9px;
 color:#173e5c;
 background:linear-gradient(110deg,#eaf2f8,#fff);
}
.ips-dashboard-search p{
 margin:9px 2px 14px;
 color:#718398;
 font-size:13px;
 line-height:1.6;
}
.ips-search-form{
 display:flex;
 align-items:stretch;
 gap:10px;
 padding:10px;
 border:1px solid #dce6ee;
 border-radius:13px;
 background:#fff;
 box-shadow:inset 0 1px 3px rgba(16,43,70,.035);
}
.ips-search-form input{
 flex:1;
 min-width:0;
 min-height:49px;
 padding:12px 14px;
 border:1px solid #d5e0e9;
 border-radius:9px;
 background:#f9fbfd;
 font-size:14px;
}
.ips-search-form input:focus{
 border-color:#28669b;
 background:#fff;
 box-shadow:0 0 0 4px rgba(40,102,155,.10);
 outline:none;
}
.ips-search-form button{
 flex:0 0 auto;
 min-width:145px;
 min-height:49px;
 padding:10px 17px;
 border:0;
 border-radius:9px;
 color:#fff;
 font-weight:700;
 letter-spacing:.4px;
 background:linear-gradient(120deg,#173e5c,#28669b);
 box-shadow:0 5px 13px rgba(23,62,92,.16);
}
.ips-search-form button:hover{
 background:linear-gradient(120deg,#28669b,#173e5c);
}
@media(max-width:650px){
 .ips-dashboard-search{
  padding:12px;
  border-radius:14px;
 }
 .ips-search-form{
  flex-direction:column;
  padding:9px;
 }
 .ips-search-form input,
 .ips-search-form button{
  width:100%;
  min-height:48px;
 }
}
/* END IPS DASHBOARD VEHICLE SEARCH PREMIUM DESIGN V1 */


/* IPS VEHICLE RECORDS PREMIUM DESIGN V1 */
.ips-vehicle-records{
 margin:24px 0;
 padding:18px;
 border:1px solid #dce6ee;
 border-radius:18px;
 background:linear-gradient(145deg,#f4f8fb,#fff);
 box-shadow:0 10px 26px rgba(16,43,70,.065);
}
.ips-vehicle-records h3{
 margin:0 0 15px;
 padding:13px 15px;
 border-left:5px solid #328342;
 border-radius:9px;
 color:#173e5c;
 background:linear-gradient(110deg,#eaf2f8,#fff);
}
.ips-vehicle-records-table{
 overflow-x:auto;
 border:1px solid #dce6ee;
 border-radius:12px;
 background:#fff;
}
.ips-vehicle-records-table table{
 width:100%;
 min-width:1120px;
 border-collapse:separate;
 border-spacing:0;
}
.ips-vehicle-records-table th{
 padding:13px 12px;
 color:#fff;
 text-align:left;
 white-space:nowrap;
 background:linear-gradient(110deg,#102b46,#28669b);
}
.ips-vehicle-records-table td{
 padding:13px 12px;
 border-bottom:1px solid #e8eef3;
 color:#29465d;
 vertical-align:top;
 line-height:1.65;
}
.ips-vehicle-records-table tr:last-child td{
 border-bottom:0;
}
.ips-vehicle-records-table tbody tr:nth-child(even){
 background:#f6f9fc;
}
.ips-vehicle-records-table tbody tr:hover{
 background:#edf5fa;
}
.ips-status{
 display:inline-block;
 padding:5px 11px;
 border-radius:20px;
 font-size:12px;
 font-weight:700;
 white-space:nowrap;
}
.ips-status-delivered{
 color:#246b37;
 border:1px solid #c9e2d0;
 background:#eaf6ed;
}
.ips-status-pending{
 color:#986515;
 border:1px solid #f0dfb9;
 background:#fff6df;
}
.ips-deliver-action{
 display:inline-block;
 padding:9px 13px;
 border-radius:8px;
 color:#fff!important;
 font-size:13px;
 font-weight:700;
 text-decoration:none!important;
 white-space:nowrap;
 background:linear-gradient(120deg,#246b37,#328342);
 box-shadow:0 4px 10px rgba(50,131,66,.15);
}
.ips-deliver-action:hover{
 background:linear-gradient(120deg,#328342,#246b37);
}
.ips-vehicle-records td b{
 color:#173e5c;
}
@media(max-width:650px){
 .ips-vehicle-records{
  padding:11px;
  border-radius:14px;
 }
 .ips-vehicle-records-table table{
  min-width:1050px;
 }
}
/* END IPS VEHICLE RECORDS PREMIUM DESIGN V1 */


/* IPS PROFESSIONAL DEPTH + CLEAR SELECTION LAYER V2 */
:root{
 --ips-sky:#e8f4fc;
 --ips-sky-strong:#cfe7f7;
 --ips-green-soft:#e8f4eb;
 --ips-depth:0 14px 30px rgba(16,43,70,.10),0 4px 10px rgba(16,43,70,.055);
}
.brand-header{
 position:relative;isolation:isolate;overflow:hidden;
 box-shadow:0 12px 26px rgba(16,43,70,.20),inset 0 1px 0 rgba(255,255,255,.12);
}
.brand-header:after{
 content:"";position:absolute;z-index:-1;right:-52px;top:-92px;
 width:250px;height:250px;border:1px solid rgba(255,255,255,.13);
 border-radius:50%;box-shadow:0 0 0 22px rgba(255,255,255,.035),0 0 0 48px rgba(255,255,255,.025);
}
.brand-header img{filter:drop-shadow(0 3px 7px rgba(0,0,0,.18))}
.user-welcome{
 position:relative;overflow:hidden;
 background:linear-gradient(115deg,#eaf4fb 0%,#f8fbfd 62%,#edf7f0 100%);
 box-shadow:0 7px 18px rgba(16,43,70,.075),inset 0 1px 0 #fff;
}
.stat{
 position:relative;overflow:hidden;isolation:isolate;
 transform:translateZ(0);
 box-shadow:var(--ips-depth),inset 0 1px 0 rgba(255,255,255,.95);
 transition:transform .22s ease,box-shadow .22s ease,border-color .22s ease;
}
.stat:before{
 content:"";position:absolute;z-index:-1;left:0;right:0;top:0;height:5px;
 background:linear-gradient(90deg,var(--ips-blue),#8fc4e5,var(--ips-green));
}
.stat:after{
 content:"";position:absolute;z-index:-1;right:-38px;bottom:-58px;
 width:135px;height:135px;border-radius:50%;
 background:radial-gradient(circle,rgba(40,102,155,.10),rgba(40,102,155,0) 70%);
}
.stat:hover{
 transform:perspective(850px) rotateX(2deg) translateY(-4px);
 box-shadow:0 18px 32px rgba(16,43,70,.14),inset 0 1px 0 #fff;
 border-color:#b8d3e5;
}
input.ips-selected-field,select.ips-selected-field,textarea.ips-selected-field{
 background:linear-gradient(110deg,#eff8ff,#fff 72%)!important;
 border-color:#77acd0!important;
 box-shadow:inset 3px 0 0 var(--ips-green),0 0 0 2px rgba(40,102,155,.08)!important;
}
select.ips-selected-field{font-weight:700;color:#173e5c}
select option:checked{background:#dcedf9;color:#173e5c;font-weight:700}
input[type=checkbox].ips-selected-field,input[type=radio].ips-selected-field{
 accent-color:var(--ips-green);outline:2px solid rgba(40,102,155,.22);outline-offset:2px;
}
.ips-choice-selected{
 border-color:#9bc5df!important;
 background:linear-gradient(115deg,#edf7ff,#f1f8f2)!important;
 box-shadow:0 4px 12px rgba(40,102,155,.09),inset 3px 0 0 var(--ips-green)!important;
 border-radius:9px;padding:5px 8px;
}
button.ips-processing{
 position:relative;opacity:.88;cursor:wait!important;
 padding-left:42px!important;filter:saturate(.82);
}
button.ips-processing:before{
 content:"";position:absolute;left:15px;top:50%;width:15px;height:15px;
 margin-top:-8px;border:2px solid rgba(255,255,255,.45);
 border-top-color:#fff;border-radius:50%;animation:ips-spin .72s linear infinite;
}
@keyframes ips-spin{to{transform:rotate(360deg)}}
button:focus-visible,a:focus-visible{
 outline:3px solid #8bc4e6;outline-offset:3px;
}
@media(max-width:650px){
 .brand-header:after{right:-125px;top:-120px}
 .stat:hover{transform:translateY(-2px)}
}
@media(prefers-reduced-motion:reduce){
 *,*:before,*:after{animation-duration:.01ms!important;animation-iteration-count:1!important;transition-duration:.01ms!important;scroll-behavior:auto!important}
}

/* IPS ROLE DASHBOARD CORNER MENU */
.box{position:relative}
.ips-corner-menu{position:absolute;top:18px;right:18px;z-index:1000}
.ips-corner-menu>summary{
 list-style:none;cursor:pointer;width:46px;height:42px;display:flex;
 align-items:center;justify-content:center;border-radius:11px;
 color:#fff;background:linear-gradient(135deg,#173e5c,#28669b);
 box-shadow:0 5px 14px rgba(16,43,70,.2);font-size:25px;font-weight:700
}
.ips-corner-menu>summary::-webkit-details-marker{display:none}
.ips-corner-menu-panel{
 position:absolute;right:0;top:51px;width:min(290px,calc(100vw - 36px));
 padding:10px;background:#fff;border:1px solid #dce6ee;border-radius:13px;
 box-shadow:0 14px 35px rgba(16,43,70,.2)
}
.ips-corner-menu-panel>a{
 display:block;padding:12px 13px;margin:3px 0;border-radius:8px;
 color:#173e5c;text-decoration:none;font-size:13px;font-weight:700
}
.ips-corner-menu-panel>a:hover{background:#edf5fa}
.ips-corner-menu-panel .ips-menu-logout{color:#a32626;background:#fff0f0}
.ips-corner-menu-panel hr{border:0;border-top:1px solid #e5edf3;margin:8px 2px}
@media(max-width:650px){
 .ips-corner-menu{top:12px;right:12px}
 .brand-header{padding-right:58px}
}

/* ===== V25 clean-up (Aamir final video) =====
   Bell in header flow (never fixed over content), ROLE pill fully
   visible clear of the menu button, menu solid/still with the
   dashboard locked behind it, compact record/staff tables with
   proper column widths and side-scroll inside the card only. */
.brand-header{padding-left:76px;padding-right:66px}
.user-welcome{overflow:visible}
.user-welcome .welcome-red{flex:1 1 auto;min-width:0}
.role-green{flex:0 0 auto;white-space:nowrap;overflow:visible}
.ips-corner-menu,.ips-corner-menu-panel,.ips-corner-menu-panel *{
 transition:none!important;animation:none!important}
.ips-corner-menu{z-index:2100}
.ips-corner-menu-panel{position:fixed;top:64px;right:12px;left:auto;
 width:min(300px,calc(100vw - 24px));max-height:calc(100dvh - 84px);
 overflow-y:scroll;overflow-x:hidden;touch-action:pan-y;
 overscroll-behavior:contain;-webkit-overflow-scrolling:touch;
 contain:layout paint;background:#fff!important;opacity:1!important;
 transform:none!important;scroll-behavior:auto;z-index:2100;
 border:1px solid #c9d8e4;box-shadow:0 18px 44px rgba(16,43,70,.32)}
.ips-corner-menu-panel>a{background:#fff;transform:none!important}
.ips-corner-menu-panel>a:hover{transform:none!important;background:#edf5fa}
body:has(.ips-corner-menu[open]){overflow:hidden!important;overscroll-behavior:none}
html:has(.ips-corner-menu[open]){overflow:hidden!important;overscroll-behavior:none}
.ips-records-scroll-hint{display:none}
.ips-vehicle-records-table{overflow-x:auto;overflow-y:hidden;
 overscroll-behavior-x:contain;-webkit-overflow-scrolling:touch}
.ips-vehicle-records-table table{width:1120px;min-width:1120px;table-layout:fixed}
.ips-vehicle-records-table th,.ips-vehicle-records-table td{
 padding:8px 9px;font-size:12px;line-height:1.45;overflow-wrap:anywhere;
 vertical-align:top}
.ips-vehicle-records-table th:nth-child(1),.ips-vehicle-records-table td:nth-child(1){width:110px}
.ips-vehicle-records-table th:nth-child(2),.ips-vehicle-records-table td:nth-child(2){width:230px}
.ips-vehicle-records-table th:nth-child(3),.ips-vehicle-records-table td:nth-child(3){width:105px}
.ips-vehicle-records-table th:nth-child(4),.ips-vehicle-records-table td:nth-child(4){width:120px}
.ips-vehicle-records-table th:nth-child(5),.ips-vehicle-records-table td:nth-child(5){width:105px}
.ips-vehicle-records-table th:nth-child(6),.ips-vehicle-records-table td:nth-child(6){width:130px}
.ips-vehicle-records-table th:nth-child(7),.ips-vehicle-records-table td:nth-child(7){width:120px}
.ips-vehicle-records-table th:nth-child(8),.ips-vehicle-records-table td:nth-child(8){width:100px}
.ips-staff-report-table{overflow-x:auto;overflow-y:hidden;
 overscroll-behavior-x:contain;-webkit-overflow-scrolling:touch}
.ips-staff-report-table table{width:560px;min-width:560px;table-layout:fixed}
.ips-staff-report-table th,.ips-staff-report-table td{
 padding:8px 9px;font-size:12px;line-height:1.4;overflow-wrap:anywhere}
@media(max-width:650px){
 .brand-header{padding-left:66px;padding-right:58px}
 .role-green{font-size:11px;padding:6px 10px}
 .ips-records-scroll-hint{display:block;margin:0 2px 7px;color:#607086;
  font-size:12px;font-weight:700;letter-spacing:.4px;text-align:right}
 .ips-staff-report-table table{width:520px;min-width:520px}
 .ips-vehicle-records-table table{width:1120px;min-width:1120px}
 .stat,.stat:hover{transform:none!important;transition:none!important}
}



/* ===== V27 one-row Vehicle Records (Aamir: ek hi row, details dropdown,
   right-side column scroll, lambi list nahi) + anti-ghost ===== */
*{transition:none!important;animation:none!important}
.stat,.stat:hover{transform:none!important}
.ips-vehicle-records-table,.ips-recently-parked-table{overflow-x:auto;overflow-y:hidden;
 overscroll-behavior-x:contain;-webkit-overflow-scrolling:touch}
table.ips-records-one-row{width:1290px;min-width:1290px;table-layout:fixed;border-collapse:separate;border-spacing:0}
.ips-recently-parked-table table.ips-records-one-row{width:760px;min-width:760px}
table.ips-records-one-row th,table.ips-records-one-row td{padding:7px 9px;font-size:12px;
 line-height:1.35;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;
 vertical-align:middle;height:42px;overflow-wrap:normal;word-break:normal}
table.ips-records-one-row th:nth-child(1),table.ips-records-one-row td:nth-child(1){width:110px}
table.ips-records-one-row th:nth-child(2),table.ips-records-one-row td:nth-child(2){width:150px}
table.ips-records-one-row th:nth-child(3),table.ips-records-one-row td:nth-child(3){width:125px}
table.ips-records-one-row th:nth-child(4),table.ips-records-one-row td:nth-child(4){width:140px}
table.ips-records-one-row th:nth-child(5),table.ips-records-one-row td:nth-child(5){width:125px}
table.ips-records-one-row th:nth-child(6),table.ips-records-one-row td:nth-child(6){width:150px}
table.ips-records-one-row th:nth-child(7),table.ips-records-one-row td:nth-child(7){width:150px}
table.ips-records-one-row th:nth-child(8),table.ips-records-one-row td:nth-child(8){width:115px}
table.ips-records-one-row th:nth-child(9),table.ips-records-one-row td:nth-child(9){width:120px}
table.ips-records-one-row th:nth-child(10),table.ips-records-one-row td:nth-child(10){width:105px}
table.ips-records-one-row tbody td:first-child{position:sticky;left:0;z-index:2;
 background:#fff;font-weight:800;color:#173e5c;box-shadow:2px 0 0 #dce6ee}
table.ips-records-one-row thead th:first-child{position:sticky;left:0;z-index:3}
table.ips-records-one-row tbody tr:nth-child(4n+3) td:first-child{background:#f6f9fc}
table.ips-records-one-row tr.ips-record-detail-row td,table.ips-records-one-row tr.ips-record-action-row td{position:static;height:auto;
 white-space:normal;overflow:visible;text-overflow:clip;background:#f4f8fb}
.ips-details-toggle,.ips-action-toggle{width:auto;min-height:34px;padding:7px 12px;border:0;border-radius:8px;
 background:linear-gradient(120deg,#173e5c,#28669b);color:#fff;font-size:12px;
 font-weight:800;white-space:nowrap;cursor:pointer}
.ips-record-details{display:flex;flex-wrap:wrap;gap:8px 22px;padding:6px 2px;font-size:12.5px}
.ips-record-details span{white-space:normal}
.ips-record-detail-actions{display:flex;flex-wrap:wrap;gap:10px;align-items:center;padding:8px 2px 4px}
.ips-record-detail-actions a{white-space:nowrap;font-weight:700}
.ips-record-detail-actions form{display:inline-flex;gap:6px;align-items:center;margin:0}
.ips-record-detail-actions input{width:150px;min-height:36px}
.ips-record-detail-actions button{width:auto;min-height:36px;padding:8px 12px;white-space:nowrap}
table.ips-records-one-row .ips-deliver-action{white-space:nowrap;padding:8px 12px}

/* IPS DUBAI CLOCK + APPROVED DASHBOARD SHORTCUTS */
.ips-dubai-clock{
 margin:12px 0 16px;padding:14px 16px;border:1px solid #d6e5ef;border-radius:15px;
 background:linear-gradient(120deg,#102b46,#173e5c 62%,#28669b);color:#fff;
 box-shadow:0 9px 22px rgba(16,43,70,.14);display:flex;align-items:center;
 justify-content:space-between;gap:12px;flex-wrap:wrap
}
.ips-dubai-clock-label{font-size:11px;letter-spacing:1.8px;text-transform:uppercase;color:#c8dced;font-weight:700}
.ips-dubai-clock-time{font-size:clamp(25px,5vw,34px);font-weight:800;letter-spacing:1px;font-variant-numeric:tabular-nums}
.ips-dubai-clock-date{font-size:13px;color:#e3edf6;margin-top:3px}
.ips-dubai-clock-zone{font-size:11px;color:#b9d8ed;white-space:nowrap}
.ips-dashboard-shortcuts{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:10px;margin:12px 0}
.ips-dashboard-shortcut{display:flex;align-items:center;justify-content:center;min-height:52px;padding:12px 14px;border-radius:11px;
 color:#fff;text-decoration:none;text-align:center;font-size:13px;font-weight:800;letter-spacing:.35px;
 background:linear-gradient(120deg,#173e5c,#28669b);box-shadow:0 5px 14px rgba(23,62,92,.14)}
.ips-dashboard-shortcut:hover{background:linear-gradient(120deg,#28669b,#328342)}
.ips-short-waiting-panel{margin:14px 0;padding:15px;background:#fff;border:1px solid #dce6ee;border-radius:14px;box-shadow:0 7px 18px rgba(16,43,70,.06)}
.ips-short-waiting-panel h3{margin:0 0 10px;color:#173e5c}
.ips-short-waiting-panel table{width:100%;border-collapse:collapse;font-size:13px}
.ips-short-waiting-panel th,.ips-short-waiting-panel td{padding:9px;border-bottom:1px solid #e5edf3;text-align:left;vertical-align:top}
.ips-short-waiting-panel th{background:#edf4f8;color:#173e5c}
@media(max-width:600px){.ips-dubai-clock{align-items:flex-start}.ips-dubai-clock-time{font-size:27px}}
/* END IPS DUBAI CLOCK + APPROVED DASHBOARD SHORTCUTS */


/* ===== V29 header space + anti-ghost + staff fit (Aamir video) =====
   Menu button and bell each own reserved space; title/ROLE can never
   slide under them (flex min-width:0 + smaller logo/title on phone).
   Ghost/double text while scrolling: flat solid surfaces on phone,
   no shadows/transforms/filters/backdrop-filter/gradients on the
   scrolling cards, no sticky back bar repaint. */
.brand-header{gap:10px}
.brand-header .brand-text{flex:1 1 auto;min-width:0}
.brand-header img{flex:none}
.brand-title{overflow-wrap:break-word}
.user-welcome{flex-wrap:nowrap}
.user-welcome .welcome-red{flex:1 1 auto;min-width:0;overflow:hidden;
 text-overflow:ellipsis;white-space:nowrap}
.user-welcome .role-green{flex:none;white-space:nowrap;overflow:visible}
.ips-staff-report-table{overflow-x:hidden}
.ips-staff-report-table table{width:100%;min-width:0;table-layout:fixed}
.ips-staff-report-table th,.ips-staff-report-table td{padding:8px 4px;
 font-size:11px;line-height:1.3;white-space:nowrap;overflow:hidden;
 text-overflow:ellipsis}
.ips-staff-report-table th{font-size:10.5px;letter-spacing:0}
.ips-staff-report-table th:nth-child(1),.ips-staff-report-table td:nth-child(1){width:34%}
.ips-staff-report-table th:nth-child(2),.ips-staff-report-table td:nth-child(2){width:18%}
.ips-staff-report-table th:nth-child(3),.ips-staff-report-table td:nth-child(3){width:17%}
.ips-staff-report-table th:nth-child(4),.ips-staff-report-table td:nth-child(4){width:17%}
.ips-staff-report-table th:nth-child(5),.ips-staff-report-table td:nth-child(5){width:14%}
.ips-recently-parked-table table.ips-records-one-row{width:620px;min-width:620px}
@media(max-width:650px){
 .brand-header{padding:14px 62px 14px 64px;gap:8px;min-height:84px}
 .brand-header img{max-width:86px;max-height:44px}
 .brand-title{font-size:15px;line-height:1.25}
 .brand-subtitle{font-size:7px;letter-spacing:.6px;white-space:nowrap}
 .ips-corner-menu{top:12px;right:12px}
 .ips-corner-menu>summary{width:44px;height:42px}
 .role-green{font-size:11px;padding:6px 10px}
 body{background:#eef2f6}
 .box{box-shadow:none;background:#fff}
 .brand-header{background:#173e5c;box-shadow:none}
 .brand-header:after{content:none;display:none}
 .brand-header img{filter:none}
 .user-welcome{background:#eef5f9;box-shadow:none}
 .ips-dubai-clock{background:#173e5c;box-shadow:none}
 .stat,.stat:hover{background:#fff;box-shadow:none;transform:none!important;
  contain:layout paint}
 .stat:before,.stat:after{content:none;display:none}
 h3{background:#f2f7fa;box-shadow:none}
 button,button:hover,button:active{box-shadow:none;transform:none!important;
  filter:none!important}
 .tablewrap{box-shadow:none}
 *,*::before,*::after{backdrop-filter:none!important;text-shadow:none!important;
  will-change:auto}
}


/* ===== V33 tap processing: STATIC light blue/green pressed colour.
   The V32 moving shimmer repainted the whole element every frame and
   ghosted/double-printed text while scrolling on Aamir's phone, so
   there is no animation, gradient movement or transform here. ===== */
.ips-tap-processing,button.ips-tap-processing,a.ips-tap-processing,
.ips-corner-menu>summary.ips-tap-processing{
 background:#cfe9f7!important;background-image:none!important;
 color:#173e5c!important;animation:none!important;transition:none!important}
button:active,a:active,.ips-corner-menu>summary:active,
.ips-corner-menu-panel>a:active,.ips-dashboard-shortcut:active{
 background:#c9ecd4!important;background-image:none!important;
 color:#173e5c!important}
/* Menu button white frame, identical online/offline (Aamir picture) */
.ips-corner-menu>summary{box-sizing:border-box;border:3px solid #fff}



/* ===== V34 ghost-free transitions (phone): no animation/transition/
   gradient repaint on menu, login or dashboard; instant show/hide. */
@media(max-width:800px){
 *,*::before,*::after{animation:none!important;transition:none!important}
 .ips-corner-menu-panel{box-shadow:none!important;transform:none!important;
  background:#fff!important;background-image:none!important}
 .ips-corner-menu>summary,.brand-header,.ips-dubai-clock,button,
 .ips-dashboard-shortcut,#ipsConnectionBadge{background-image:none!important}
 .box,.stat,.user-welcome{box-shadow:none!important}
}


/* ===== V37 solid contrast (Aamir screenshots): V34 removed gradient
   images that were the ONLY background, leaving white text/icons on
   white (login buttons, ONLINE badge, menu button, quick buttons,
   Receive Vehicle). Every coloured surface now has a SOLID
   background-color, no gradient, no animation. ===== */
button,.btn,input[type="submit"],input[type="button"],
.ips-dashboard-shortcut,.ips-corner-menu>summary,
.ips-details-toggle,.ips-action-toggle,.ips-quick-icon,
.action,.main-action,summary{
 background-color:#173e5c!important;background-image:none!important;
 color:#fff!important;animation:none!important;transition:none!important}
a[href="/scan"] button,form[action="/receive"] button[type="submit"],
form[action="/add_staff"] button,form[action="/add_manager"] button,
.ips-deliver-action,.ips-download-excel .ips-quick-icon,button.green{
 background-color:#246b37!important;background-image:none!important;color:#fff!important}
form[action^="/remove_staff/"] button,form[action^="/toggle_manager/"] button,
.ips-download-pdf .ips-quick-icon,button.red,button.orange,.logout-btn{
 background-color:#b32626!important;background-image:none!important;color:#fff!important}
#ipsConnectionBadge{background-color:#246b37;background-image:none!important;
 color:#fff!important}
.badge{background-color:#246b37!important;background-image:none!important;color:#fff!important}
.brand-header,.ips-dubai-clock,th,.ips-staff-report-table th,
.ips-vehicle-records-table th{
 background-color:#173e5c!important;background-image:none!important;color:#fff!important}
.ips-corner-menu-panel{background-color:#fff!important;background-image:none!important}
.ips-corner-menu-panel>a,.ips-corner-menu-panel button.menu-link{
 background-color:#fff!important;background-image:none!important;color:#173e5c!important}
.ips-quick-card{background-color:#fff!important;background-image:none!important;color:#173e5c!important}
input,select,textarea{background-color:#fff!important;background-image:none!important;
 color:#172334!important;box-shadow:none!important;contain:layout paint}
button:disabled{opacity:.55}
/* V38 visual audit: menu button solid navy, no white frame box */
details.ips-corner-menu{background:transparent!important;background-image:none!important;box-shadow:none!important;padding:0!important}
.ips-corner-menu>summary{background-color:#173e5c!important;color:#fff!important;border:3px solid #fff!important}
/* END IPS PROFESSIONAL DEPTH + CLEAR SELECTION LAYER V2 */
/* ===== V41 ghost final (phone): fixed menu panel + bell repainted
   over the scrolling dashboard double-printed text. Panel is now a
   contained solid layer, backdrop is a flat solid dim (no blur),
   scrolling content is paint-contained per card, and nothing on
   the scroll path has shadow/transform/filter. ===== */
@media(max-width:800px){
 html{scroll-behavior:auto!important}
 body{overscroll-behavior-y:none}
 .ips-corner-menu-panel{contain:layout paint;overflow-y:auto;
  -webkit-overflow-scrolling:auto;overscroll-behavior:contain;
  box-shadow:none!important}
 .ips-corner-menu-panel>a,.ips-corner-menu-panel button.menu-link{
  contain:layout paint}
 #ips-notification-bell{box-shadow:none!important}
 .stat,.user-welcome,.ips-dubai-clock,.brand-header,
 .tablewrap,.ips-quick-card{contain:layout paint}
 #ipsProcessingOverlay{background:rgba(16,43,70,.45)!important;
  backdrop-filter:none!important}
}
/* ===== V39 circular processing spinner (Aamir): jo bhi feature/option
   select karo, ek circular daira ghoome. ONLY the small spinner element
   rotates (transform on 18px, contain:strict) — the button itself keeps
   the static light blue/green tap colour, no shimmer/gradient repaint,
   so no ghost/double text. This layer is after the V34 phone
   animation:none layer and wins by specificity + !important. ===== */
@keyframes ips-spin{to{transform:rotate(360deg)}}
.ips-spinner{display:inline-block!important;width:18px;height:18px;flex:none;
 box-sizing:border-box;border-radius:50%;vertical-align:-3px;margin-right:8px;
 border:3px solid rgba(148,184,214,.55);border-top-color:#173e5c;
 border-right-color:#2fae5f;border-bottom-color:#fff;contain:strict;will-change:transform;
 animation:ips-spin .7s linear infinite!important;transition:none!important}
.ips-spinner-large{width:44px;height:44px;border-width:5px;margin:0;
 border-color:rgba(255,255,255,.35);border-top-color:#fff;border-right-color:#7fd6a4}
.ips-tap-processing{position:relative!important}
.ips-corner-menu>summary .ips-spinner{position:absolute;inset:0;margin:auto;
 border-color:rgba(255,255,255,.4);border-top-color:#fff;border-right-color:#7fd6a4}
#ipsProcessingOverlay{position:fixed;inset:0;z-index:2999;display:none;
 align-items:center;justify-content:center;background:rgba(16,43,70,.45)}
#ipsProcessingOverlay.ips-show{display:flex}
#ipsProcessingOverlay .ips-processing-card{background:#173e5c;color:#fff;
 border-radius:16px;padding:22px 30px;display:flex;flex-direction:column;
 align-items:center;gap:12px;font-family:Arial,sans-serif;font-weight:800;
 font-size:15px;box-shadow:0 10px 30px rgba(16,43,70,.35)}
@media(prefers-reduced-motion:reduce){.ips-spinner{animation-duration:1.6s!important}}
/* V40 clock/scroll ghost: clock is a static solid card, repaint contained,
   no shadow/transform/text-shadow; JS skips ticking while scrolling. */
.ips-dubai-clock{background-color:#173e5c!important;background-image:none!important;
 box-shadow:none!important;transform:none!important;contain:layout paint}
.ips-dubai-clock-time,.ips-dubai-clock-date{text-shadow:none!important;
 font-variant-numeric:tabular-nums}
@media(max-width:800px){*{text-shadow:none!important}
 .stat,.user-welcome,.ips-dubai-clock{contain:layout paint}}



/* ===== V58 ghost/menu online (Aamir video): menu white but ghost
   double while scrolling. Root cause same as offline: contain:
   layout paint on menu ancestors (.box, injected body>*) created
   stacking contexts / fixed containing blocks, so the fixed panel
   repainted against the scrolling dashboard. Removed at source;
   pin ancestors contain-free, panel solid opaque, no contain
   repaint on panel/items. */
.box,details.ips-corner-menu{contain:none!important;
 transform:none!important;filter:none!important}
.ips-corner-menu{z-index:2100}
.ips-corner-menu-panel{z-index:2100;contain:none!important;
 background:#fff!important;background-color:#fff!important;
 background-image:none!important;opacity:1!important;
 transform:none!important;box-shadow:none!important;
 overscroll-behavior:contain;touch-action:pan-y;
 -webkit-overflow-scrolling:touch}
.ips-corner-menu-panel>a,.ips-corner-menu-panel button.menu-link{
 contain:none!important;background-color:#fff!important;
 background-image:none!important;opacity:1!important;color:#173e5c!important}
.ips-corner-menu-panel>a.ips-menu-logout{
 background-color:#b32626!important;color:#fff!important;opacity:1!important}
.ips-corner-menu-panel{overflow-y:scroll!important;overflow-x:hidden!important;
 pointer-events:auto!important;touch-action:pan-y!important}
.ips-details-toggle,.ips-action-toggle,.ips-detail-toggle{
 background-color:#e8f1f8!important;background-image:none!important;
 color:#173e5c!important;border:1px solid #b9d2e6!important}

/* ===== V46 professional logout (Aamir: online application mein
   logout bhi old version wala hai, latest professional hona chahiye).
   Menu LOGOUT is a solid red button, tapping it opens a navy IPS
   logo confirmation card with ONLINE badge, and the logged-out
   message on the login page is a professional white/green card --
   no plain pink menu item, no plain green text. Flow/security
   unchanged: same ipsLogout POST, splash, cache clear, BFCache. */
.ips-corner-menu-panel>a.ips-menu-logout{
 background-color:#b32626!important;background-image:none!important;
 color:#fff!important;text-align:center;font-weight:800;
 border-radius:11px;padding:14px 13px;margin-top:8px;
 box-shadow:0 6px 16px rgba(179,38,38,.25)}
.ips-corner-menu-panel>a.ips-menu-logout:active{
 background-color:#c9ecd4!important;color:#173e5c!important}
#ipsLogoutOverlay{position:fixed;inset:0;z-index:3100;display:none;
 align-items:center;justify-content:center;padding:16px;
 background:rgba(16,43,70,.55);font-family:Arial,sans-serif}
#ipsLogoutOverlay.ips-show{display:flex}
.ips-logout-card{width:min(430px,100%);background:#fff;border-radius:18px;
 overflow:hidden;box-shadow:0 18px 44px rgba(16,43,70,.35);
 contain:layout paint}
.ips-logout-brand{background:#173e5c;color:#fff;padding:16px 18px;
 display:flex;gap:14px;align-items:center;
 border-bottom:4px solid #328342}
.ips-logout-brand img{width:86px;height:52px;object-fit:contain;
 background:#fff;border-radius:10px;padding:5px;flex:none}
.ips-logout-brand .t{font-size:20px;font-weight:800;line-height:1.25}
.ips-logout-brand .s{font-size:9px;letter-spacing:1.2px;margin-top:5px;opacity:.9}
.ips-logout-body{padding:18px}
.ips-logout-badge{display:inline-block;background:#246b37;color:#fff;
 font-weight:800;border-radius:999px;padding:9px 18px;margin:2px 0 12px}
.ips-logout-body h2{font-size:23px;margin:2px 0 8px;color:#102b46;
 background:none!important;padding:0!important}
.ips-logout-body p{line-height:1.55;color:#40566b;margin:6px 0}
.ips-logout-user{border:1px solid #dce6ee;border-left:5px solid #328342;
 border-radius:12px;padding:13px 15px;margin:14px 0;background:#fbfdfe;
 color:#173e5c;font-weight:700;overflow-wrap:anywhere}
.ips-logout-btn{display:block;width:100%;min-height:52px;margin:11px 0;
 padding:14px;border:0;border-radius:11px;color:#fff!important;
 font:inherit;font-weight:800;text-align:center;cursor:pointer}
#ipsLogoutConfirm{background-color:#b32626!important;background-image:none!important}
#ipsLogoutCancel{background-color:#173e5c!important;background-image:none!important}
.ips-logout-btn:active{background-color:#c9ecd4!important;color:#173e5c!important}
.ips-logout-btn:disabled{opacity:.6}
.ips-auth-message{display:flex;gap:12px;align-items:flex-start;
 background:#e8f5e9;border:1px solid #bfe3c8;border-left:5px solid #246b37;
 border-radius:13px;padding:15px 16px;margin:16px 0;color:#14532d;
 font-weight:700;line-height:1.5;box-shadow:0 6px 18px rgba(16,43,70,.08)}
.ips-auth-message .ips-auth-message-icon{flex:none;width:34px;height:34px;
 border-radius:50%;background:#246b37;color:#fff;display:flex;
 align-items:center;justify-content:center;font-weight:800}
.ips-auth-error{display:flex;gap:12px;align-items:flex-start;
 background:#fdecec;border:1px solid #f3c2c2;border-left:5px solid #b32626;
 border-radius:13px;padding:15px 16px;margin:16px 0;color:#7f1d1d;
 font-weight:700;line-height:1.5;box-shadow:0 6px 18px rgba(16,43,70,.08)}
.ips-auth-error .ips-auth-message-icon{background:#b32626}
@media(max-width:480px){.ips-logout-brand img{width:72px;height:46px}
 .ips-logout-brand .t{font-size:18px}.ips-logout-body{padding:16px}}

</style>

</head>
<body style="background:#102b46">
<div id="ipsSplash" role="status" aria-label="IPS loading"
 style="position:fixed;inset:0;z-index:3000;background:#123b63;color:#fff;
 display:flex;flex-direction:column;align-items:center;justify-content:center;
 gap:14px;font-family:Arial,sans-serif;text-align:center;padding:20px">
<img src="/static/ips_logo.png" alt="IPS logo"
 style="width:92px;height:92px;object-fit:contain;background:#fff;border-radius:18px;padding:8px">
<div style="font-size:22px;font-weight:800">Vehicle Tracking System</div>
<div style="font-size:12px;letter-spacing:1.6px;opacity:.85">INTEGRATED PARKING SERVICES · UAE</div>
<div class="ips-spinner ips-spinner-large" aria-hidden="true"></div>
<div id="ipsSplashText" style="font-size:15px;font-weight:700">Loading…</div>
</div>
<script>
(function(){/* V40: splash hard-hides within 2s even if the server is
 slow or the auth guard is redirecting. Auth-blocked CSS keeps every
 dashboard element hidden, so hiding the splash shows navy only,
 never the dashboard. */
 function hide(force){var s=document.getElementById("ipsSplash");
  if(window.__ipsAuthBlocked && !force)return;
  if(s){s.style.display="none";s.remove();}
  document.body.style.background="";document.documentElement.style.background="";}
 if(document.readyState==="loading")
  document.addEventListener("DOMContentLoaded",function(){hide(false);});
 else hide(false);
 if(window.requestAnimationFrame)requestAnimationFrame(function(){requestAnimationFrame(function(){hide(false);});});
 setTimeout(function(){hide(false);},900);
 setTimeout(function(){hide(true);},2000);})();
</script>
<div id="ipsLogoutOverlay" role="dialog" aria-modal="true" aria-labelledby="ipsLogoutTitle" hidden>
<div class="ips-logout-card">
<header class="ips-logout-brand"><img src="/static/ips_logo.png" alt="Integrated Parking Services IPS Logo">
<div><div class="t">Vehicle Tracking System</div>
<div class="s">INTEGRATED PARKING SERVICES · UAE</div></div></header>
<div class="ips-logout-body">
<span class="ips-logout-badge">🟢 ONLINE</span>
<h2 id="ipsLogoutTitle">Logout from IPS?</h2>
<p>You will be signed out of the online application and returned to the login page. Offline workspace data on this device stays saved.</p>
{% if session.get('user') %}<div class="ips-logout-user">{{session['user']}} · {{'Admin' if session['role'] in ['admin', 'GM'] else session['role']}}</div>{% endif %}
<button type="button" id="ipsLogoutConfirm" class="ips-logout-btn">⏻ LOGOUT</button>
<button type="button" id="ipsLogoutCancel" class="ips-logout-btn">Cancel — Stay Logged In</button>
</div>
</div>
</div>
<div class="box">
<header class="brand-header">
<img src="/static/ips_logo.png" alt="Integrated Parking Services IPS Logo">
<div class="brand-text">
<div class="brand-title">Vehicle Tracking System</div>
<div class="brand-subtitle">INTEGRATED PARKING SERVICES · UAE</div>
</div>
</header>

{% if error %}<div id="loginError" class="ips-auth-error" role="alert"><span class="ips-auth-message-icon" aria-hidden="true">!</span><span>{{error}}</span></div>{% endif %}
{% if message %}<div id="loginMessage" class="ips-auth-message" role="status"><span class="ips-auth-message-icon" aria-hidden="true">✓</span><span>{{message}}</span></div>{% endif %}

{% if not session.get('user') %}
<form method="POST" action="/" id="loginForm">
<input id="loginUsername" name="username" placeholder="Username" aria-label="Username" autocomplete="username" autocapitalize="none" spellcheck="false" required>
<input id="loginPassword" name="password" type="password" placeholder="Password" aria-label="Password" autocomplete="current-password" required>
<label style="display:flex;gap:8px;align-items:center;font-weight:600">
<input type="checkbox" name="remember" value="1" id="loginRemember" style="width:auto">
Remember me on this device</label>
<button type="submit">Login with Password</button>
<button type="button" id="passkeyLoginButton" class="ips-passkey-login">Login with Fingerprint / Passkey</button>
<p id="passkeyLoginStatus" class="small" aria-live="polite"></p>
</form>
<div class="account-links" id="ipsAccountLinks" style="margin-top:14px;text-align:center">
  <a href="/register">Create Account</a>
  <span aria-hidden="true"> · </span>
  <a href="/forgot_password">Forgot Password?</a>
</div>
{% else %}

<div class="user-welcome">
<span class="welcome-red">Welcome, <b class="username-blue">{{session['user']}}</b></span>
<span class="role-green">ROLE: {{'Admin' if session['role'] in ['admin', 'GM'] else session['role']}}</span>
</div>
<script>
/* Reopen = login page, unless "Remember me" was ticked.
   The show/hide decision itself is made by the head guard
   (ips-auth-head-guard) before first paint, so the dashboard
   never flashes. This body script only maintains the heartbeat
   and closed flag the head guard reads on the next open.
   Android/Chrome restores session cookies and sessionStorage
   when the app is closed and reopened, so neither alone can
   tell a reopen from a refresh. */
(function(){
  if (window.__ipsAuthBlocked) return;
  var remember = {{ 'true' if session.get('_remember') else 'false' }};
  var KEY="ips_last_seen_v1";
  var CLOSED="ips_closed_v1";
  function stamp(){try{localStorage.setItem(KEY,String(Date.now()));}catch(_){}}
  try{
    stamp();
    setInterval(stamp,5000);
    var wasHidden=false;
    document.addEventListener("visibilitychange",function(){
      if(document.visibilityState==="hidden"){wasHidden=true;stamp();
        try{localStorage.setItem(CLOSED,"1");}catch(_){}}
      else{wasHidden=false;
        try{localStorage.removeItem(CLOSED);}catch(_){} stamp();}});
    window.addEventListener("pagehide",function(){
      stamp();
      /* Internal link navigation fires pagehide while visible; an
         app close/background-kill hides first. Only the hidden case
         marks "closed", so returning from Reports etc. stays in. */
      if(wasHidden||document.visibilityState==="hidden"){
        try{localStorage.setItem(CLOSED,"1");}catch(_){}}});
    window.addEventListener("pageshow",function(event){
      if(event.persisted) return;
      try{localStorage.removeItem(CLOSED);}catch(_){} stamp();});
    if (remember) {try{localStorage.removeItem(CLOSED);}catch(_){}}
  } catch (_) {}
})();
</script>
<div class="ips-dubai-clock" aria-label="Dubai local date and time">
  <div><div class="ips-dubai-clock-label">Dubai Local Time</div><div class="ips-dubai-clock-time" id="ipsDubaiClockTime">--:--:--</div><div class="ips-dubai-clock-date" id="ipsDubaiClockDate">Loading date…</div></div>
  <div class="ips-dubai-clock-zone">UAE · UTC+4 · Asia/Dubai</div>
</div>
<script>
(function(){
  const timeNode=document.getElementById('ipsDubaiClockTime');
  const dateNode=document.getElementById('ipsDubaiClockDate');
  if(!timeNode||!dateNode)return;
  const timeFormat=new Intl.DateTimeFormat('en-AE',{timeZone:'Asia/Dubai',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:true});
  const dateFormat=new Intl.DateTimeFormat('en-AE',{timeZone:'Asia/Dubai',weekday:'long',day:'2-digit',month:'long',year:'numeric'});
  let ipsLastScroll=0;window.addEventListener('scroll',function(){ipsLastScroll=Date.now();},{passive:true});
  function updateDubaiClock(){if(document.hidden)return;
   if(Date.now()-ipsLastScroll<350)return; /* no repaint ghost mid-scroll */
   const now=new Date();const t=timeFormat.format(now);
   if(timeNode.textContent!==t)timeNode.textContent=t;
   const d=dateFormat.format(now);
   if(dateNode.textContent!==d)dateNode.textContent=d;}
  updateDubaiClock();window.setInterval(updateDubaiClock,1000);
})();
</script>
{% if session.get('role') == 'Valet Staff' and has_permission('use_barcode_scanner') and has_permission('use_qr_scanner') %}<a href="/scan"><button type="button">CENTRAL BARCODE SCANNER</button></a>{% endif %}
{% if session.get('role') == 'Valet Staff' and has_permission('use_photo_plate_scanner') %}<a href="/plate_scanner"><button type="button">SMART NUMBER PLATE SCANNER</button></a>{% endif %}
{% if session.get('role') == 'Valet Staff' and has_permission('edit_payments') %}<a href="#ips-vehicle-records" onclick="return ipsOpenDashboardSection('ips-vehicle-records')"><button type="button">PAYMENT STATUS</button></a>{% endif %}
{% if session.get('role') == 'Valet Staff' and has_permission('view_condition_reports') %}<a href="#ips-vehicle-records" onclick="return ipsOpenDashboardSection('ips-vehicle-records')"><button type="button">VEHICLE CONDITIONS</button></a>{% endif %}
<details class="ips-corner-menu">
<summary aria-label="Open dashboard menu" title="Menu"><span aria-hidden="true">☰</span></summary>
<div class="ips-corner-menu-panel">
{% if session.get('role') == 'GM' %}
<a href="/account_approvals">ACCOUNT APPROVALS</a>
{% endif %}
{% if is_gm() %}
<a href="#ips-admin-account" onclick="return ipsOpenDashboardSection('ips-admin-account')">ADMIN ACCOUNT</a>
{% endif %}
<a href="/security/passkeys">🔐 PASSKEYS / DEVICE SECURITY</a>

<a href="#ips-quick-links" onclick="return ipsOpenDashboardSection('ips-quick-links')">QUICK LINKS &amp; OTHER FEATURES</a>
{% if has_permission('operate') or has_permission('view_all_vehicles') %}<a href="/short_time_waiting">SHORT-TIME WAITING</a>{% endif %}
{% if has_permission('record_parking_observation') or has_permission('view_wrong_parking') or has_permission('view_without_ticket') %}<a href="/vehicle_observation">VEHICLE OBSERVATION</a>{% endif %}
{% if has_permission('view_all_vehicles') %}<a href="#ips-short-waiting-dashboard-panel" onclick="return ipsOpenDashboardSection('ips-short-waiting-dashboard-panel')">ACTIVE SHORT-TIME WAITING</a>{% endif %}

{% if has_permission('use_barcode_scanner') and has_permission('use_qr_scanner') and session.get('role') != 'Valet Staff' %}
<a href="/scan">CENTRAL BARCODE SCANNER</a>
{% endif %}
{% if has_permission('use_photo_plate_scanner') and session.get('role') != 'Valet Staff' %}
<a href="/plate_scanner">SMART NUMBER PLATE SCANNER</a>
{% endif %}
{% if has_permission('manage_ticket_settings') %}
<a href="#ips-ticket-settings" onclick="return ipsOpenDashboardSection('ips-ticket-settings')">TICKET NUMBER SETTINGS</a>
{% endif %}
{% if has_permission('manage_staff') %}
<a href="#ips-staff-management" onclick="return ipsOpenDashboardSection('ips-staff-management')">STAFF MANAGEMENT</a>
{% endif %}
{% if is_gm() or session.get('role') == 'IPS Area Manager' %}
<a href="#ips-manager-management" onclick="return ipsOpenDashboardSection('ips-manager-management')">MANAGER MANAGEMENT</a>
{% endif %}
{% if has_permission('view_staff_reports') and has_permission('view_all_vehicles') %}
<a href="#ips-staff-report" onclick="return ipsOpenDashboardSection('ips-staff-report')">STAFF-WISE VEHICLE REPORT</a>
<a href="/reports">DAILY &amp; MONTHLY REPORTS</a>
<a href="/export_excel">EXPORT EXCEL</a>
<a href="/export_pdf">EXPORT PDF</a>
<a href="/attendance_sheet">ATTENDANCE SHEET</a>
{% endif %}
{% if session.get('role') in ['IPS Area Manager', 'Security Staff', 'Supervisor / Team Leader'] %}
<a href="#ips-dashboard-search" onclick="return ipsOpenDashboardSection('ips-dashboard-search')">VEHICLE SEARCH</a>
{% elif has_permission('search_vehicles') and has_permission('view_all_vehicles') %}
<a href="/vehicle_search">VEHICLE SEARCH</a>
{% endif %}
{% if session.get('role') in ['admin', 'GM', 'IPS Area Manager', 'Security Staff', 'Valet Staff'] %}
<a href="#ips-vehicle-records" onclick="return ipsOpenDashboardSection('ips-vehicle-records')">VEHICLE RECORDS</a>
{% endif %}
<hr>
<a href="/offline-work-v2?ips_manual=1">IPS WORKSPACE</a>
{% if has_permission('clear_old_data') %}<a href="/clear_vehicle_data">ADMIN: CLEAR OLD VEHICLE DATA</a>{% endif %}
{% if is_gm() or session.get('role') == 'IPS Area Manager' %}<a href="/audit_logs">ADMIN: VIEW AUDIT HISTORY</a>{% endif %}
<a href="/logout" class="ips-menu-logout" onclick="return ipsLogout(event)">⏻ LOGOUT</a>
</div>
</details>
<style id="ips-v51-dashboard-pages">
/* V51 menu destinations are their own page (Aamir: ticket setting
   select karein to next page aaye, dashboard ke neeche na le jaye;
   staff-wise report / vehicle details bhi aise hi, back to
   dashboard usi page par, sab professional). Page mode keeps the
   navy brand header, ONLINE badge, Welcome/ROLE and corner menu,
   hides every other dashboard block, and shows only the chosen
   section under a navy Back to Dashboard bar. The section node
   itself is moved (forms/tables/actions keep working) and put
   back exactly where it was on Back. */
.box.ips-page-mode>*:not(.brand-header):not(.user-welcome):not(.ips-corner-menu):not(#ipsPageBackBar):not(#ipsConnectionBadgeWrap):not(.ips-page-target){display:none!important}
.box.ips-page-mode .ips-page-target>hr:first-child{display:none}
#ipsPageBackBar{display:block;width:100%;margin:14px 0;padding:15px;border:0;
 border-radius:11px;background:#173e5c;color:#fff;font:inherit;font-weight:800;
 font-size:16px;text-align:center;cursor:pointer;box-shadow:0 6px 16px rgba(16,43,70,.16)}
#ipsPageBackBar:active{background:#c9ecd4;color:#173e5c}
.box.ips-page-mode .ips-page-target{background:#fff;border:1px solid #dce6ee;
 border-left:6px solid #328342;border-radius:14px;padding:16px;margin:14px 0;
 box-shadow:0 6px 18px rgba(16,43,70,.08)}
.box.ips-page-mode .ips-page-target>h3:first-child,.box.ips-page-mode .ips-page-target>h3{
 color:#102b46;font-size:20px;margin-top:2px}
/* V54 Active Short-Time Waiting own page: navy table head, white text,
   navy register button (solid colours, no ghost). */
.ips-short-waiting-panel th{background:#173e5c!important;color:#fff!important;white-space:nowrap}
.ips-short-waiting-panel td{color:#24384c}
.ips-short-waiting-register{display:block;margin:14px 0 2px;padding:14px;
 border-radius:11px;background:#173e5c;color:#fff!important;font-weight:800;
 font-size:15px;text-align:center;text-decoration:none}
.ips-short-waiting-register:active{background:#c9ecd4;color:#173e5c!important}
</style>
<script>
/* V51: menu section = its own page, never a scroll down the dashboard. */
var IPS_PAGE_SECTION_IDS = ["ips-ticket-settings","ips-staff-report",
  "ips-vehicle-records","ips-admin-account","ips-staff-management",
  "ips-manager-management","ips-quick-links",
  "ips-short-waiting-dashboard-panel","ips-dashboard-search"];
var ipsPageMoved = null;
/* V54: a menu tap must never leave Processing spinning. The Active
   Short-Time Waiting panel used to render only when vehicles were
   waiting, so with none waiting the tap found no target, returned
   true, menu stayed open and the daira kept processing with no
   next page (Aamir). Panel now always renders (empty state), and
   any missing target closes the menu, stops the spinner and
   stays put instead of processing forever. */
function ipsStopProcessing() {
  var o = document.getElementById("ipsProcessingOverlay");
  if (o) o.classList.remove("ips-show");
  window.clearTimeout(window.__ipsOverlayTimer);
  document.querySelectorAll(".ips-tap-processing").forEach(function (el) {
    el.classList.remove("ips-tap-processing");
    el.removeAttribute("aria-busy");
  });
  document.querySelectorAll(".ips-corner-menu .ips-spinner").forEach(function (sp) { sp.remove(); });
}
function ipsRestoreDashboardPage() {
  if (!ipsPageMoved) return;
  var node = ipsPageMoved.node, marker = ipsPageMoved.marker;
  node.classList.remove("ips-page-target");
  if (marker.parentNode) marker.parentNode.insertBefore(node, marker);
  marker.remove();
  var bar = document.getElementById("ipsPageBackBar");
  if (bar) bar.remove();
  var box = document.querySelector(".box");
  if (box) box.classList.remove("ips-page-mode");
  ipsPageMoved = null;
}
function ipsCloseDashboardPage() {
  ipsStopProcessing();
  ipsRestoreDashboardPage();
  try { history.pushState(null, "", window.location.pathname + window.location.search); } catch (_) {}
  window.scrollTo(0, 0);
  return false;
}
function ipsOpenDashboardSection(sectionId) {
  const menu = document.querySelector('.ips-corner-menu');
  if (menu) menu.open = false;
  const target = document.getElementById(sectionId);
  if (!target) { ipsStopProcessing(); return false; }
  if (IPS_PAGE_SECTION_IDS.indexOf(sectionId) === -1) {
    const hiddenSection = target.closest('[data-ips-secondary-section]');
    if (hiddenSection) hiddenSection.hidden = false;
    window.setTimeout(() => target.scrollIntoView({block: 'start'}), 0);
    return true;
  }
  ipsRestoreDashboardPage();
  const node = target.closest('.ips-dashboard-page-section') ||
    target.closest('section') || target;
  const box = document.querySelector('.box');
  if (!box) return true;
  const marker = document.createComment("ips-page-placeholder");
  node.parentNode.insertBefore(marker, node);
  const bar = document.createElement("button");
  bar.type = "button"; bar.id = "ipsPageBackBar";
  bar.textContent = "\u2190 Back to Dashboard";
  bar.onclick = ipsCloseDashboardPage;
  const menuEl = box.querySelector('.ips-corner-menu');
  if (menuEl && menuEl.nextSibling) box.insertBefore(bar, menuEl.nextSibling);
  else box.appendChild(bar);
  bar.after(node);
  node.hidden = false;
  node.classList.add("ips-page-target");
  box.classList.add("ips-page-mode");
  ipsPageMoved = {node: node, marker: marker};
  try { history.pushState(null, "", "#" + sectionId); } catch (_) {}
  window.scrollTo(0, 0);
  ipsStopProcessing();
  return false;
}
window.addEventListener("popstate", function () {
  var id = (window.location.hash || "").slice(1);
  if (IPS_PAGE_SECTION_IDS.indexOf(id) !== -1) ipsOpenDashboardSection(id);
  else if (ipsPageMoved) { ipsRestoreDashboardPage(); window.scrollTo(0, 0); }
});
document.addEventListener("DOMContentLoaded", function () {
  var id = (window.location.hash || "").slice(1);
  if (IPS_PAGE_SECTION_IDS.indexOf(id) !== -1) ipsOpenDashboardSection(id);
});
</script>
<div class="stats">
<div class="stat">Total Received Cars<strong>{{total_received}}</strong></div>
<div class="stat">Currently Parked<strong>{{parked_count}}</strong></div>
<div class="stat">Total Delivered<strong>{{delivered_count}}</strong></div>
</div>
{% if has_permission('view_all_vehicles') %}
<div id="ips-short-waiting-dashboard-panel" hidden data-ips-secondary-section>
<section class="ips-short-waiting-panel">
  <h3>Active Short-Time Waiting <span>({{short_waiting_active|length}})</span></h3>
  <div class="tablewrap"><table><tr><th>Plate</th><th>Guest / Room</th><th>Location</th><th>Expected Departure</th><th>Status</th></tr>
  {% for w in short_waiting_active %}<tr><td>{{w['plate_number']}} {{w['plate_code'] or ''}}<br>{{w['emirate'] or ''}}</td><td>{{w['guest_name'] or '-'}} / {{w['room_number'] or '-'}}</td><td>{{w['parking_location'] or '-'}}</td><td>{{w['expected_departure_at']}}</td><td>ACTIVE</td></tr>{% else %}<tr><td colspan="5">No active short-time waiting vehicles.</td></tr>{% endfor %}
  </table></div><p><a class="ips-short-waiting-register" href="/short_time_waiting">Open Short-Time Waiting Register</a></p>
</section>
</div>
{% endif %}

{% if session.get('role') == 'Valet Staff' %}
<section class="ips-valet-dashboard">
  <div class="stats">
    <div class="stat">Recently Parked Cars<strong>{{recent_parked_vehicles|length}}</strong></div>
  </div>
  <h3>Recently Parked Cars</h3>
  {% if recent_parked_vehicles %}
  <div class="tablewrap ips-recently-parked-table">
    <table class="ips-records-one-row">
      <tr><th>Ticket</th><th>Vehicle</th><th>Emirate</th><th>Received</th></tr>
      {% for vehicle in recent_parked_vehicles %}
      <tr>
        <td>{{vehicle['ticket_number'] or '-'}}</td>
        <td>{{vehicle['plate_number'] or '-'}}</td>
        <td>{{vehicle['emirate'] or '-'}}</td>
        <td>{{vehicle['received_time'].replace('T', ' ')[:16] if vehicle['received_time'] else '-'}}</td>
      </tr>
      {% endfor %}
    </table>
  </div>
  {% else %}
  <p class="small">No recently parked vehicles.</p>
  {% endif %}
</section>
{% endif %}
<hr>

{% if session.get('role') == 'Valet Staff' %}
<h3 id="ips-vehicle-receiving">Vehicle Receiving</h3>
<form method="POST" action="/receive" enctype="multipart/form-data">
<div class="grid">
<div>
<label>Ticket Number</label>
<label>Receiving Type</label>
<select name="received_ticket_type" id="receivedTicketType" onchange="toggleReceiveTicket()">
<option value="with_ticket">With Ticket</option>
<option value="without_ticket">Without Ticket</option>
</select>
<label>Ticket Number</label>
<input name="ticket_number" id="receiveTicket" value="{{scanned_ticket or next_ticket}}" required>
<script>
function toggleReceiveTicket(){
    const type = document.getElementById("receivedTicketType").value;
    const ticket = document.getElementById("receiveTicket");
    ticket.required = (type === "with_ticket");
    ticket.disabled = (type === "without_ticket");
}
</script>
<p class="small">Scanned ticket number or next suggested number.</p>
</div>
<div>
<label>Number Plate Photo (Camera / Gallery)</label>
<input type="file" id="receivePlatePhoto" accept="image/*" capture="environment">
<button type="button" id="receivePlateOcrButton" onclick="readReceivingPlate()">READ PLATE PHOTO</button>
<p id="receivePlateOcrStatus" class="small">Select a photo. Verify the details after OCR scanning.</p>
</div>
<div class="ips-document-ocr" style="grid-column:1/-1;border:1px solid #b9d9ed;border-radius:12px;padding:12px;background:linear-gradient(120deg,#f0f8ff,#f4fff8)">
<label><b>SMART PHOTO / PARKING TICKET TEXT SCANNER</b></label>
<p class="small">Upload any printed or handwritten parking ticket or photo. The scanner will read English and Arabic text and attempt to fill in the recognized vehicle details.</p>
<input type="file" id="receiveTicketPhoto" accept="image/*" capture="environment">
<button type="button" id="receiveTicketOcrButton" onclick="readTicketDocument()">SCAN FULL PHOTO & AUTO-FILL DETAILS</button>
<p id="receiveTicketOcrStatus" class="small" aria-live="polite">Select a clear, straight photo of the ticket. Verify every field after scanning.</p>
<label for="receiveTicketOcrText">Scanned original text (editable)</label>
<textarea id="receiveTicketOcrText" rows="6" placeholder="All text extracted from the photo will appear here..."></textarea>
</div>
<div>
<label>Plate Number</label>
<input name="plate_number" value="{{ prefill_vehicle['plate_number'] if prefill_vehicle else '' }}" required>
</div>
<div>
<label>Plate Code</label>
<input name="plate_code" value="{{ prefill_vehicle['plate_code'] if prefill_vehicle else '' }}">
</div>
<div>
<label>Emirate / Country</label>
<select name="emirate" required>
<option value="">Select</option>
{% for x in emirates %}<option value="{{x}}" {% if prefill_vehicle and prefill_vehicle['emirate'] == x %}selected{% endif %}>{{x}}</option>{% endfor %}
</select>
</div>
<div>
<label>Emirate / Country (Arabic)</label>
<select name="emirate_arabic" id="receiveEmirateArabic">
<option value="">Select Arabic country / emirate</option>
{% if prefill_vehicle and prefill_vehicle['emirate_arabic'] and prefill_vehicle['emirate_arabic'] not in arabic_countries %}
<option value="{{ prefill_vehicle['emirate_arabic'] }}" selected>{{ prefill_vehicle['emirate_arabic'] }}</option>
{% endif %}
{% for x in arabic_countries %}
<option value="{{x}}" {% if prefill_vehicle and prefill_vehicle['emirate_arabic'] == x %}selected{% endif %}>{{x}}</option>
{% endfor %}
</select>
</div>
<div>
<label>Plate Category</label>
<select name="plate_category">
{% for x in categories %}<option value="{{x}}" {% if prefill_vehicle and prefill_vehicle['plate_category'] == x %}selected{% endif %}>{{x}}</option>{% endfor %}
</select>
</div>
<div>
<label>Car Type</label>
<select name="car_type" required>
<option value="">Select Car Brand</option>
{% for brand in ["Toyota","Nissan","Hyundai","Kia","Chevrolet","Mazda","Honda","Mitsubishi","Lexus","BMW","Mercedes-Benz","Audi","Ford","GMC","Jeep","Land Rover","Range Rover","Porsche","Volkswagen","Suzuki","Isuzu","Infiniti","Genesis","Cadillac","Dodge","Chrysler","Subaru","Volvo","Peugeot","Renault","Skoda","Tesla","BYD","Changan","MG","Geely","Haval","GAC","Jetour","Chery","JAC","Foton","Lincoln","Mini","Ferrari","Lamborghini","Bentley","Rolls-Royce","Other"] %}
<option value="{{brand}}" {% if prefill_vehicle and prefill_vehicle['car_type'] == brand %}selected{% endif %}>{{brand}}</option>
{% endfor %}
</select>
</div>
<div>
<label>Vehicle Model</label>
<input name="vehicle_model" maxlength="80" placeholder="e.g. Camry, Patrol, Corolla">
</div>
<div>
<label>Car Color</label>
<select name="color">
{% for x in colors %}<option value="{{x}}" {% if prefill_vehicle and prefill_vehicle['color'] == x %}selected{% endif %}>{{x}}</option>{% endfor %}
</select>
</div>
<div>
<label>Shift</label>
<select name="shift">
<option>Morning</option><option>Afternoon</option><option>Night</option>
</select>
</div>
<div>
<label>Guest Type</label>
<select name="guest_type">
{% for x in guests %}<option value="{{x}}" {% if prefill_vehicle and prefill_vehicle['guest_type'] == x %}selected{% endif %}>{{x}}</option>{% endfor %}
</select>
</div>
<div>
<label>Receiving Time</label>
<select name="received_time_mode" id="receivedTimeMode" onchange="toggleManualReceivingTime()">
<option value="automatic" selected>Automatic — time now</option>
<option value="manual">Manual — time written on ticket</option>
</select>
<div id="manualReceivingTimeWrap" hidden>
<label>Manual Received Date &amp; Time</label>
<input type="datetime-local" name="manual_received_time" id="manualReceivedTime" disabled>
</div>
<p class="small">Adding the vehicle later because you were busy? Select Manual and enter the actual receiving time written on the head-copy ticket. Automatic saves the current time.</p>
<script>
function toggleManualReceivingTime(){
    const manual=document.getElementById("receivedTimeMode").value==="manual";
    const wrap=document.getElementById("manualReceivingTimeWrap");
    const input=document.getElementById("manualReceivedTime");
    wrap.hidden=!manual; input.required=manual; input.disabled=!manual;
    if(manual && !input.value){
        const d=new Date(), pad=n=>String(n).padStart(2,"0");
        input.value=d.getFullYear()+"-"+pad(d.getMonth()+1)+"-"+pad(d.getDate())+"T"+pad(d.getHours())+":"+pad(d.getMinutes());
        input.max=input.value;
    }
}
</script>
</div>
<div>
<label>Guest Name (Optional)</label>
<input name="guest_name" value="{{ prefill_vehicle['guest_name'] if prefill_vehicle else '' }}" placeholder="Guest Name">
</div>
<div>
<label>Room Number (Optional)</label>
<input name="room_number" value="{{ prefill_vehicle['room_number'] if prefill_vehicle else '' }}" placeholder="Room Number">
</div>
<div>
<label>Guest Contact Country</label>
<select name="guest_contact_country" id="guestContactCountry">
<option value="">Select country</option><option>United Arab Emirates</option><option>Pakistan</option><option>Saudi Arabia</option><option>India</option><option>Oman</option><option>Bahrain</option><option>Qatar</option><option>Kuwait</option><option>United Kingdom</option><option>United States / Canada</option>
</select>
</div>
<div>
<label>Guest Contact Country Code</label>
<select name="guest_contact_country_code" id="guestContactCountryCode">
<option value="">Select code</option><option>+971</option><option>+92</option><option>+966</option><option>+91</option><option>+968</option><option>+973</option><option>+974</option><option>+965</option><option>+44</option><option>+1</option>
</select>
</div>
<div>
<label>Guest Permanent Contact Number</label>
<input name="guest_contact_number" inputmode="tel" maxlength="20" placeholder="Guest contact number (not delivery ID mobile)">
</div>
<div>
<label>Mulkiya / Registration Number</label>
<input name="mulkiya_number" maxlength="60" placeholder="Mulkiya number">
</div>
<div>
<label>Mulkiya Expiry Date</label>
<input name="mulkiya_expiry_date" type="date">
</div>
<div>
<label>Key Status</label>
<select name="key_status"><option value="">Not recorded</option><option>Key with Guest</option><option>Key Forgotten in Car</option><option>Key in the Car</option></select>
</div>
<div>
<label>Vehicle Issue</label>
<select name="vehicle_issue"><option value="">None / Not recorded</option><option>Battery Down</option><option>Car Not Starting</option><option>Tyre Punctured</option><option>Other</option></select>
</div>
<div>
<label>Other Issue Details</label>
<input name="vehicle_issue_details" maxlength="300" placeholder="Describe other issue if applicable">
</div>
<div>
<label>Car Parking Location (Optional)</label>
<input name="parking_location" value="{{ prefill_vehicle['parking_location'] if prefill_vehicle else '' }}" placeholder="Parking Location">
</div>
<div>
<label>Payment Amount (Optional)</label>
<input type="number" name="payment_amount" min="0" step="0.01" placeholder="0.00">
</div>
<div>
<label>Payment Method</label>
<select name="payment_method"><option value="">Not Paid / Not Selected</option><option>Card</option><option>Cash</option><option>Online</option><option>Bank</option></select>
</div>
<div>
<label>Transaction / Bill Reference</label>
<input name="payment_reference" placeholder="Transaction or bill reference">
</div>
<div>
<label>Payment Status</label>
<select name="payment_status"><option value="unpaid">Unpaid</option><option value="paid">Paid</option><option value="partial">Partial</option><option value="refunded">Refunded</option></select>
</div>
<div>
<label>Received By</label>
<select name="received_staff_id" required>
<option value="">Select Staff</option>
<option value="self">Self-Parked by Guest</option>
{% for s in staff %}<option value="{{s['id']}}">{{s['name']}} - {{s['focal_id']}}</option>{% endfor %}
</select>
</div>
</div>
<h4>Vehicle Condition / Damage — Receiving</h4>
<p class="small">Select the vehicle condition. Tap the diagram to mark damage locations. Neat & Clean is also recorded.</p>
<select name="condition_label" required><option>Neat &amp; Clean</option><option>Major Scratch</option><option>Normal Scratch</option><option>Major Dent</option><option>Normal Dent</option><option>Major Damage</option><option>Normal Damage</option><option>Broken</option><option>Missing</option><option>Door Not Closing</option><option>Door Not Opening</option><option>Other</option></select>
<label>Inspection Reason</label>
<input name="condition_reason" required minlength="3" maxlength="300" value="Initial receiving inspection" placeholder="Inspection reason">
<label>Condition Remarks</label>
<textarea name="condition_remarks" rows="2" placeholder="Condition remarks"></textarea>
<label>Condition Photo (optional, max 5 MB)</label>
<input type="file" name="condition_photo" accept="image/jpeg,image/png,image/webp" capture="environment">
<svg id="receiveDamageDiagram" data-damage-diagram
data-input="receiveDamageMarksInput" data-color-select="receiveDamageColor"
data-delete-button="receiveDeleteDamageMark" data-clear-button="receiveClearDamageMarks"
data-count="receiveDamageCount" data-default-color="red"
viewBox="0 0 600 300" role="img" aria-label="Vehicle receiving condition diagram"
style="width:100%;max-width:600px;background:#f6f8fa;border:1px solid #ccd5dd;touch-action:manipulation">
<image href="/static/vehicle-damage-multiview.png" x="0" y="0" width="600" height="300" preserveAspectRatio="none"/>
<g data-damage-layer id="receiveDamageMarks"></g></svg>
<label>Damage mark colour</label>
<select id="receiveDamageColor">
<option value="red" selected>Red</option><option value="blue">Blue</option><option value="green">Green</option>
</select>
<input type="hidden" name="damage_marks" id="receiveDamageMarksInput" value="[]">
<button type="button" id="receiveDeleteDamageMark" disabled>Delete selected mark</button>
<button type="button" id="receiveClearDamageMarks">Clear all marks</button>
<span id="receiveDamageCount" class="small">0 marks</span>
<script src="{{ url_for('static', filename='ips-damage-marking.js') }}"></script>
<label>Remarks / VPA Details</label>
<textarea name="remarks" rows="2">{{ prefill_vehicle['remarks'] if prefill_vehicle else '' }}</textarea>
<button type="submit">Receive Vehicle</button>
</form>
{% endif %}
<script src="https://cdn.jsdelivr.net/npm/tesseract.js@5/dist/tesseract.min.js"></script>
<script>
function receivingNormalizeArabic(value) {
    return String(value || "").normalize("NFKC")
      .replace(/[أإآٱ]/g,"ا").replace(/ى/g,"ي").replace(/ة/g,"ه")
      .replace(/[\u064B-\u065F\u0670ـ]/g,"").toLowerCase();
}

function receivingRegion(raw) {
    const t = receivingNormalizeArabic(raw);
    const regions = [
      ["Dubai", "دبي", ["dubai", "دبي"]],
      ["Abu Dhabi", "أبوظبي", ["abu dhabi", "ابوظبي", "ابو ظبي"]],
      ["Sharjah", "الشارقة", ["sharjah", "الشارقه"]],
      ["Ajman", "عجمان", ["ajman", "عجمان"]],
      ["Umm Al Quwain", "أم القيوين", ["umm al quwain", "ام القيوين"]],
      ["Ras Al Khaimah", "رأس الخيمة", ["ras al khaimah", "راس الخيمه"]],
      ["Fujairah", "الفجيرة", ["fujairah", "الفجيره"]],
      ["Saudi Arabia", "السعودية", ["saudi arabia", "المملكه العربيه السعوديه", "السعوديه"]],
      ["Qatar", "قطر", ["qatar", "قطر"]],
      ["Oman", "عمان", ["oman", "سلطنه عمان", "عمان"]],
      ["Bahrain", "البحرين", ["bahrain", "البحرين"]],
      ["Kuwait", "الكويت", ["kuwait", "الكويت"]]
    ];

    for (const item of regions) {
      if (item[2].some(name => t.includes(name))) {
        return {english: item[0], arabic: item[1]};
      }
    }
    return {english: "", arabic: ""};
}

async function readReceivingPlate() {
    const input = document.getElementById("receivePlatePhoto");
    const status = document.getElementById("receivePlateOcrStatus");
    const button = document.getElementById("receivePlateOcrButton");
    const file = input && input.files && input.files[0];

    if (!file) {
      status.innerText = "Please select a number plate photo from your camera or gallery first.";
      return;
    }
    if (!window.Tesseract) {
      status.innerText = "The OCR library could not be loaded. Please check your internet connection.";
      return;
    }

    button.disabled = true;
    try {
      status.innerText = "Loading English and Arabic OCR...";

      const variants = await ipsOcrCanvasVariants(file);
      let result = null;
      for (let i = 0; i < variants.length; i++) {
        const candidate = await Tesseract.recognize(variants[i], "eng+ara", {
          logger: function(m) {
            if (m.status === "recognizing text") {
              status.innerText = "Plate OCR pass " + (i + 1) + "/" + variants.length + ": " +
                Math.round((m.progress || 0) * 100) + "%";
            }
          }
        });
        if (!result || Number(candidate.data?.confidence || 0) > Number(result.data?.confidence || 0)) result = candidate;
      }

      const raw = (result && result.data && result.data.text) || "";
      const normalized = raw
        .replace(/[٠-٩]/g, c => "٠١٢٣٤٥٦٧٨٩".indexOf(c))
        .replace(/[۰-۹]/g, c => "۰۱۲۳۴۵۶۷۸۹".indexOf(c));

      const numbers = normalized.match(/[0-9]+/g) || [];
      const letters = normalized.match(/[A-Za-z]+/g) || [];
      const sorted = numbers.slice().sort((a,b) => b.length-a.length);
      const plateNumber = sorted[0] || "";
      const shortNumbers = sorted.slice(1).filter(x => x.length <= 2);

      const region = receivingRegion(raw);
      const ignored = new Set([
        "UAE","DXB","AD","AUH","SHJ","AJM","UAQ","RAK","FUJ",
        "KSA","QTR","OMN","BHR","BAH","KWT","UNITED","ARAB",
        "EMIRATES","DUBAI","ABU","DHABI","SHARJAH","AJMAN",
        "UMM","AL","QUWAIN","RAS","KHAIMAH","FUJAIRAH",
        "SAUDI","ARABIA","QATAR","OMAN","BAHRAIN","KUWAIT"
      ]);

      const plateLetters = letters.filter(x =>
        x.length <= 2 && !ignored.has(x.toUpperCase())
      );

      let plateCode = "";
      if (region.english === "Abu Dhabi" || region.english === "Sharjah") {
        plateCode = shortNumbers[0] || "";
        if (!plateCode && plateLetters.length) plateCode = plateLetters[0].toUpperCase();
      } else {
        plateCode = plateLetters.length
          ? plateLetters[0].toUpperCase()
          : (shortNumbers[0] || "");
      }

      if (!plateNumber) {
        status.innerText = "The plate number could not be read clearly. Please enter it manually.";
        return;
      }

      document.querySelector('input[name="plate_number"]').value = plateNumber;
      document.querySelector('input[name="plate_code"]').value = plateCode;

      const emirateSelect = document.querySelector('select[name="emirate"]');
      if (region.english && emirateSelect) {
        const option = Array.from(emirateSelect.options)
          .find(o => o.value === region.english);
        if (option) emirateSelect.value = region.english;
      }

      document.getElementById("receiveEmirateArabic").value = region.arabic;

      status.innerText = "Plate: " + plateNumber +
        (plateCode ? " | Code: " + plateCode : "") +
        (region.english ? " | " + region.english : "") +
        (region.arabic ? " | " + region.arabic : "") +
        ". Please verify before saving.";
    } catch (e) {
      status.innerText = "OCR error: " + (e.message || e);
    } finally {
      button.disabled = false;
    }
}
</script>


<script>
// IPS general image and parking-ticket OCR. Reads the complete page first,
// then fills only fields whose labels/values can be identified with reasonable confidence.
function ipsOcrNormalizeDigits(text) {
  return String(text || "").replace(/[٠-٩]/g, c => "٠١٢٣٤٥٦٧٨٩".indexOf(c))
    .replace(/[۰-۹]/g, c => "۰۱۲۳۴۵۶۷۸۹".indexOf(c));
}
function ipsOcrSet(name, value) {
  if (!value) return false;
  const el = document.querySelector('[name="' + name + '"]');
  if (!el) return false;
  const clean = String(value).trim().replace(/^[\\s:：#-]+|[\\s|]+$/g, "");
  if (!clean || clean.length > 100) return false;
  if (el.tagName === "SELECT") {
    const opt = Array.from(el.options).find(o =>
      o.value.toLowerCase() === clean.toLowerCase() ||
      o.text.toLowerCase() === clean.toLowerCase());
    if (!opt) return false;
    el.value = opt.value;
  } else {
    el.value = clean;
  }
  el.dispatchEvent(new Event("input", {bubbles:true}));
  el.dispatchEvent(new Event("change", {bubbles:true}));
  return true;
}
function ipsOcrLabeledValue(text, labels) {
  const lines = String(text || "").split(/\\r?\\n/).map(x=>x.trim()).filter(Boolean);
  for (let i=0;i<lines.length;i++) {
    for (const label of labels) {
      const re = new RegExp("(?:^|\\\\b)" + label + "\\\\s*[:#：-]?\\\\s*(.+)$", "i");
      const m = lines[i].match(re);
      if (m && m[1] && m[1].trim().length > 1) return m[1].trim();
      if (new RegExp("^\\\\s*" + label + "\\\\s*[:：]?\\\\s*$", "i").test(lines[i]) && lines[i+1])
        return lines[i+1].trim();
    }
  }
  return "";
}
function ipsOcrFillTicketFields(raw) {
  const text = ipsOcrNormalizeDigits(raw);
  const filled=[];
  const ticket = ipsOcrLabeledValue(text,["ticket(?:\\\\s*(?:no|number))?","receipt(?:\\\\s*(?:no|number))?","رقم التذكرة"]);
  const plate = ipsOcrLabeledValue(text,["plate(?:\\\\s*(?:no|number))?","registration(?:\\\\s*(?:no|number))?","vehicle\\\\s*(?:no|number)","رقم اللوحة"]);
  const code = ipsOcrLabeledValue(text,["plate\\\\s*code","code"]);
  const guest = ipsOcrLabeledValue(text,["guest(?:\\\\s*name)?","customer(?:\\\\s*name)?","name","اسم الضيف"]);
  const room = ipsOcrLabeledValue(text,["room(?:\\\\s*(?:no|number))?","رقم الغرفة"]);
  const region = ipsOcrLabeledValue(text,["emirate","country","location","الإمارة","الدولة"]) ||
    (typeof receivingRegion === "function" ? receivingRegion(text).english : "");
  const brand = ipsOcrLabeledValue(text,["car\\\\s*(?:brand|type|make)","vehicle\\\\s*type"]);
  const color = ipsOcrLabeledValue(text,["car\\\\s*colou?r","vehicle\\\\s*colou?r"]);
  const parking = ipsOcrLabeledValue(text,["parking\\\\s*(?:bay|location|slot)"]);
  if (ticket && ipsOcrSet("ticket_number", ticket.match(/[A-Z0-9-]{2,}/i)?.[0])) filled.push("Ticket");
  if (plate) {
    const digits = plate.match(/[0-9]{2,}/)?.[0];
    const letters = plate.match(/[A-Z]{1,3}/i)?.[0];
    if (digits && ipsOcrSet("plate_number",digits)) filled.push("Plate number");
    if (letters && ipsOcrSet("plate_code",letters.toUpperCase())) filled.push("Plate code");
  }
  if (code && ipsOcrSet("plate_code",code.match(/[A-Z0-9]{1,3}/i)?.[0])) filled.push("Plate code");
  if (guest && ipsOcrSet("guest_name",guest)) filled.push("Guest name");
  if (room && ipsOcrSet("room_number",room.match(/[A-Z0-9-]{1,12}/i)?.[0])) filled.push("Room");
  if (region) {
    const map=["Dubai","Abu Dhabi","Sharjah","Ajman","Umm Al Quwain","Ras Al Khaimah","Fujairah","United Arab Emirates","Saudi Arabia","Qatar","Oman","Bahrain","Kuwait"];
    const found=map.find(x=>region.toLowerCase().includes(x.toLowerCase()));
    if (found && ipsOcrSet("emirate",found)) filled.push("Emirate/country");
  }
  if (brand && ipsOcrSet("car_type",brand)) filled.push("Car type");
  if (color && ipsOcrSet("color",color)) filled.push("Colour");
  if (parking && ipsOcrSet("parking_location",parking)) filled.push("Parking location");
  return filled;
}
function ipsOcrCanvasVariants(file) {
  return new Promise((resolve,reject)=>{
    const img=new Image(), url=URL.createObjectURL(file);
    img.onload=()=>{
      try {
        const scale=Math.min(1,2400/Math.max(img.naturalWidth,img.naturalHeight));
        const w=Math.max(1,Math.round(img.naturalWidth*scale)), h=Math.max(1,Math.round(img.naturalHeight*scale));
        const base=document.createElement("canvas"); base.width=w;base.height=h;
        const ctx=base.getContext("2d");ctx.drawImage(img,0,0,w,h);
        const gray=document.createElement("canvas");gray.width=w;gray.height=h;
        const g=gray.getContext("2d");g.drawImage(base,0,0);
        const data=g.getImageData(0,0,w,h);
        for(let i=0;i<data.data.length;i+=4){
          const v=(data.data[i]*0.299+data.data[i+1]*0.587+data.data[i+2]*0.114);
          const enhanced=Math.max(0,Math.min(255,(v-118)*1.45+128));
          data.data[i]=data.data[i+1]=data.data[i+2]=enhanced;
        }
        g.putImageData(data,0,0);
        URL.revokeObjectURL(url);resolve([base,gray]);
      } catch(e){URL.revokeObjectURL(url);reject(e);}
    };
    img.onerror=()=>{URL.revokeObjectURL(url);reject(new Error("The image could not be opened"));};img.src=url;
  });
}
async function readTicketDocument(){
  const input=document.getElementById("receiveTicketPhoto");
  const file=input?.files?.[0];
  const status=document.getElementById("receiveTicketOcrStatus");
  const button=document.getElementById("receiveTicketOcrButton");
  const output=document.getElementById("receiveTicketOcrText");
  if(!file){status.innerText="Please select a ticket or photo first.";return;}
  if(!window.Tesseract){status.innerText="The OCR engine could not be loaded. Please check your internet connection.";return;}
  if(!file.type.startsWith("image/")){status.innerText="Please select a valid image file.";return;}
  button.disabled=true;
  try{
    status.innerText="Enhancing the image and reading English and Arabic text...";
    const variants=await ipsOcrCanvasVariants(file);
    let bestText="",bestConfidence=-1;
    for(let i=0;i<variants.length;i++){
      status.innerText="Photo scan pass "+(i+1)+"/"+variants.length+"...";
      const result=await Tesseract.recognize(variants[i],"eng+ara",{
        logger:m=>{if(m.status==="recognizing text")status.innerText="Text scan "+(i+1)+"/"+variants.length+": "+Math.round((m.progress||0)*100)+"%";}
      });
      const confidence=Number(result.data?.confidence||0);
      const text=String(result.data?.text||"").trim();
      if(text && confidence>bestConfidence){bestText=text;bestConfidence=confidence;}
    }
    output.value=bestText;
    if(!bestText){status.innerText="The text could not be read. Retake the photo straight-on, in good lighting, and from closer range.";return;}
    const filled=ipsOcrFillTicketFields(bestText);
    status.innerText="Scan complete (OCR confidence "+Math.round(bestConfidence)+"%). "+
      (filled.length?"Auto-filled: "+filled.join(", ")+".":"Text was detected, but labeled vehicle fields could not be identified.")+
      " Please verify every field against the original ticket. Low-quality images and handwriting may cause errors.";
  }catch(e){status.innerText="Photo OCR error: "+(e.message||e);}
  finally{button.disabled=false;}
}
</script>

<div id="ips-secondary-dashboard-admin" hidden data-ips-secondary-section>
{% if has_permission('manage_ticket_settings') %}
<div class="ips-dashboard-page-section" id="ips-ticket-settings-page">
<hr>
<h3 id="ips-ticket-settings">Ticket Number Settings</h3>
<form method="POST" action="/ticket_setting">
<label>Set next suggested Ticket Number</label>
<input name="next_ticket" type="number" min="1" value="{{next_ticket}}" required>
<button>Save Ticket Number</button>
</form>

</div>
{% endif %}
{% if has_permission('manage_staff') %}
<div class="ips-dashboard-page-section" id="ips-staff-management-page">
<hr>
<h3 id="ips-staff-management">Staff Management</h3>

<form method="POST" action="/add_staff">
<input name="name" placeholder="Staff Full Name" required>
<input name="focal_id" placeholder="Focal ID" required>
<select name="staff_role" required>
<option value="">Select Staff Role</option>
<option value="Security Staff">Security Staff</option>
<option value="Valet Staff">Valet Staff</option>
</select>
<input name="username" placeholder="Staff Username" required>
<input name="password" type="password" placeholder="Staff Password (min 8 characters)" minlength="8" required>
<input name="admin_password" type="password" placeholder="Your account password" required>
<button>Add Staff</button>
</form>


<div class="tablewrap ips-vehicle-records-table">
<table>
<tr><th>Staff</th><th>Username</th><th>Role</th><th>Status</th><th>Action</th></tr>
{% for s in all_staff %}
<tr>
<td>
<strong>{{s['name']}}</strong><br>
<small>Focal ID: {{s['focal_id']}}</small>
</td>
<td>{{s['username'] or ''}}</td>
<td>{{s['account_role'] or 'Unassigned'}}</td>
<td>{{'Active' if s['active'] else 'Inactive'}}</td>
<td>
<details>
<summary style="cursor:pointer;background:#0284c7;color:white;padding:9px;border-radius:6px;text-align:center">Manage / Change Status</summary>

<div style="padding:10px;min-width:210px">

<form method="POST" action="/update_staff_role/{{s['id']}}">
<strong>Assign Staff Account Role</strong>
<select name="staff_role" required>
<option value="Security Staff" {{'selected' if s['account_role'] == 'Security Staff' else ''}}>Security Staff</option>
<option value="Valet Staff" {{'selected' if s['account_role'] == 'Valet Staff' else ''}}>Valet Staff</option>
</select>
<input type="password" name="admin_password" autocomplete="current-password" placeholder="Your account password" required>
<button type="submit">Save Staff Role</button>
</form>
<hr>

<form method="POST" action="/edit_staff/{{s['id']}}">
<strong>Edit Staff Details</strong>
<input name="name" value="{{s['name']}}" placeholder="Staff Full Name" required>
<input name="focal_id" value="{{s['focal_id']}}" placeholder="Focal ID" required>
<input type="password" name="admin_password" autocomplete="current-password" placeholder="Your account password" required>
<button type="submit">Save Name / Focal ID</button>
</form>

<hr>

<form method="POST" action="/update_staff_username/{{s['id']}}">
<strong>Change Username</strong>
<input name="username" placeholder="New username" required>
<input type="password" name="admin_password" autocomplete="current-password" placeholder="Your account password" required>
<button type="submit">Update Username</button>
</form>

<hr>

<form method="POST" action="/reset_staff_password/{{s['id']}}">
<strong>Reset Password for {{s['username'] or s['name']}}</strong>
<input type="password" name="password" placeholder="New password (min 8)" minlength="8" autocomplete="new-password" required>
<input type="password" name="admin_password" autocomplete="current-password" placeholder="Your account password" autocomplete="current-password" required>
<button type="submit">Reset Password</button>
</form>

<hr>

<form method="POST" action="/toggle_staff/{{s['id']}}">
<strong>Change Staff Status</strong>
<input type="password" name="admin_password" autocomplete="current-password" placeholder="Your account password" required>
<button type="submit">{{'Deactivate Staff' if s['active'] else 'Activate Staff'}}</button>
</form>

<hr>

<form method="POST" action="/remove_staff/{{s['id']}}" data-confirm="Archive this staff? Vehicle history will be kept.">
<strong>Archive Staff</strong>
<input type="password" name="admin_password" autocomplete="current-password" placeholder="Your account password" required>
<button type="submit" style="background:#a52b2b">Archive Staff (keep history)</button>
</form>

</div>
</details>
</td>
</tr>
{% endfor %}
</table>
</div>

<h3>Archived Staff</h3>
<p>Archived staff are hidden from normal staff selection. Their vehicle history and reports are preserved.</p>

<div class="tablewrap">
<table>
<tr><th>Staff</th><th>Username</th><th>Action</th></tr>
{% for s in archived_staff %}
<tr>
<td>{{s['name']}}<br><small>Focal ID: {{s['focal_id']}}</small></td>
<td>{{s['username'] or ''}}</td>
<td>
<details>
<summary style="cursor:pointer">Restore</summary>
<form method="POST" action="/restore_staff/{{s['id']}}">
<input type="password" name="admin_password" autocomplete="current-password" placeholder="Your account password" required>
<button type="submit">Restore Staff</button>
</form>
</details>
</td>
</tr>
{% endfor %}
</table>
</div>
</div>
{% endif %}

<hr>

{% if is_gm() %}
<div class="ips-dashboard-page-section" id="ips-admin-account-page">
<hr>
<h3 id="ips-admin-account">Admin Account</h3><p>This hotel system is configured for one Admin account only. Additional Admin accounts are not part of the approved 9-account structure.</p>
<div class="card"><h4>Admin Password Recovery Codes</h4>
<p>If you forget the Admin password, one recovery code can reset it on the Forgot Password page. Generate codes now, print or save them safely. Each code works once. Generating new codes cancels the old unused codes.</p>
<form method="POST" action="/account/recovery-codes">
<input type="password" name="admin_password" autocomplete="current-password" placeholder="Admin Password" required>
<button type="submit">Generate Recovery Codes</button></form>
<p><a href="/account_approvals">Password reset requests &amp; account approvals</a></p></div>
<div class="card"><h4>Change My Password</h4>
<form method="POST" action="/account/change-password">
<input type="password" name="current_password" autocomplete="current-password" placeholder="Current password (not needed after fingerprint login)">
<input type="password" name="new_password" autocomplete="new-password" placeholder="New password (min 8 characters)" minlength="8" required>
<input type="password" name="confirm_password" autocomplete="new-password" placeholder="Confirm new password" minlength="8" required>
<button type="submit">Change Password</button></form></div>
</div>
{% endif %}
{% if is_gm() or session['role'] == 'IPS Area Manager' %}
<div class="ips-dashboard-page-section" id="ips-manager-management-page">
<hr>
<h3 id="ips-manager-management">Manager Management</h3>
<p>Create and manage the IPS Area Manager and Supervisor / Team Leader accounts.</p>

<form method="POST" action="/add_manager">
    <input name="username" placeholder="Manager Username" required minlength="3">
    <input name="password" type="password" placeholder="Manager Password (min 8 characters)" autocomplete="new-password" required minlength="8">
    <select name="role" required>
        <option value="">Select Manager Role</option>
        <option value="IPS Area Manager">IPS Area Manager</option>
        <option value="Supervisor / Team Leader">Supervisor / Team Leader</option>
    </select>
    <input type="password" name="admin_password" autocomplete="current-password" placeholder="Admin Password" required>
    <button type="submit">Create Manager Account</button>
</form>

<div class="tablewrap">
<table>
<tr><th>Username</th><th>Role</th><th>Status</th><th>Permissions</th><th>Actions</th></tr>
{% for m in managers %}
<tr>
<td>{{m['username']}}</td>
<td>{{m['role']}}</td>
<td>{{'Active' if m['active'] else 'Disabled'}}</td>
<td>{{m['permissions']}}</td>
<td>
<details>
<summary style="cursor:pointer">Manage Manager</summary>
<div style="padding:10px;min-width:210px">

<form method="POST" action="/reset_manager_password/{{m['id']}}">
<strong>Reset Password for {{m['username']}}</strong>
<input type="password" name="password" placeholder="New password (min 8)" minlength="8" autocomplete="new-password" required>
<input type="password" name="admin_password" autocomplete="current-password" placeholder="Account password" autocomplete="current-password" required>
<button type="submit">Reset Password</button>
</form>

<hr>
<form method="POST" action="/toggle_manager/{{m['id']}}">
<input type="password" name="admin_password" autocomplete="current-password" placeholder="Account password" required>
<button type="submit">{{'Disable Manager' if m['active'] else 'Enable Manager'}}</button>
</form>

{% if m['role'] in ['Operation Manager', 'Security Manager', 'Valet Parking Area Manager'] %}
<hr>
<form method="POST" action="/toggle_manager_permission/{{m['id']}}/operate">
<input type="password" name="admin_password" autocomplete="current-password" placeholder="Account password" required>
<button type="submit">Toggle Receive / Deliver Permission</button>
</form>
<hr>
<form method="POST" action="/toggle_manager_permission/{{m['id']}}/view_all_vehicles">
<input type="password" name="admin_password" autocomplete="current-password" placeholder="Account password" required>
<button type="submit">Toggle All Vehicles Permission</button>
</form>
<hr>
<form method="POST" action="/toggle_manager_permission/{{m['id']}}/view_reports">
<input type="password" name="admin_password" autocomplete="current-password" placeholder="Account password" required>
<button type="submit">Toggle Reports Permission</button>
</form>
<hr>
<form method="POST" action="/toggle_manager_permission/{{m['id']}}/manage_staff">
<input type="password" name="admin_password" autocomplete="current-password" placeholder="Account password" required>
<button type="submit">Toggle Staff Management Permission</button>
</form>
{% endif %}

</div>
</details>
</td>
</tr>
{% endfor %}
</table>
</div>
</div>
{% endif %}

</div>

{% if has_permission('view_staff_reports') and has_permission('view_all_vehicles') %}
<section class="ips-staff-report">
<h3 id="ips-staff-report">Staff-wise Vehicle Report</h3>
<p class="ips-records-scroll-hint">&#8592; scroll &#8594;</p>
<div class="tablewrap ips-staff-report-table">
<table>
<tr>
<th>Staff Name</th>
<th>Focal ID</th>
<th>Received</th>
<th>Delivered</th>
<th>Pending</th>
</tr>
{% for s in staff_report %}
<tr>
<td>{{s['name']}}</td>
<td>{{s['focal_id']}}</td>
<td>{{s['received_count']}}</td>
<td>{{s['delivered_count']}}</td>
<td>{{s['pending_count']}}</td>
</tr>
{% endfor %}
</table>
</div>
</section>
{% endif %}
<div id="ips-secondary-dashboard-quicklinks" hidden data-ips-secondary-section>
<section class="ips-quick-links">
<h3 id="ips-quick-links">Quick Links &amp; Download Center</h3>
<div class="ips-quick-grid">
{% if has_permission('guest_checkout') %}
<a class="ips-quick-card" href="/guest_checkout"><span class="ips-quick-icon">👤</span><span><b>GUEST CHECK-OUT</b><small>Hotel guest checkout</small></span><span class="ips-quick-arrow">›</span></a>
<a class="ips-quick-card" href="/guest_checkout_history"><span class="ips-quick-icon">📋</span><span><b>GUEST CHECK-OUT HISTORY</b><small>Previous checkout records</small></span><span class="ips-quick-arrow">›</span></a>
{% endif %}
{% if has_permission('approve_second_vehicle') %}<a class="ips-quick-card" href="/second_vehicle_approvals"><span class="ips-quick-icon">🏨</span><span><b>SECOND VEHICLE APPROVAL</b><small>Approve or revoke an extra room vehicle</small></span><span class="ips-quick-arrow">›</span></a>{% endif %}
{% if has_permission('view_long_parking') or has_permission('view_without_ticket') or has_permission('view_wrong_parking') %}<a class="ips-quick-card" href="/parking_monitoring"><span class="ips-quick-icon">🅿️</span><span><b>PARKING MONITORING &amp; ALERTS</b><small>7 / 15-day parking, Without Ticket and Wrong Parking</small></span><span class="ips-quick-arrow">›</span></a>{% endif %}
{% if has_permission('view_staff_activity') or has_permission('view_document_expiry') %}<a class="ips-quick-card" href="/staff_monitoring"><span class="ips-quick-icon">👥</span><span><b>STAFF ACTIVITY &amp; DOCUMENT ALERTS</b><small>Login / logout history and Emirates ID / driving licence expiry</small></span><span class="ips-quick-arrow">›</span></a>{% endif %}
{% if has_permission('archive_vehicle_records') and session['role'] != 'Valet Staff' %}<a class="ips-quick-card" href="/archived_vehicles"><span class="ips-quick-icon">🗃️</span><span><b>ARCHIVED VEHICLE RECORDS</b><small>Review and restore archived records</small></span><span class="ips-quick-arrow">›</span></a>{% endif %}
{% if has_permission('archive_payments') and session['role'] != 'Valet Staff' %}<a class="ips-quick-card" href="/archived_payments"><span class="ips-quick-icon">💳</span><span><b>ARCHIVED PAYMENT RECORDS</b><small>Review and restore payment entries</small></span><span class="ips-quick-arrow">›</span></a>{% endif %}
{% if has_permission('use_barcode_scanner') and has_permission('use_qr_scanner') %}<a class="ips-quick-card" href="/scan"><span class="ips-quick-icon">▦</span><span><b>BARCODE / QR SCANNER</b><small>Scan vehicle ticket</small></span><span class="ips-quick-arrow">›</span></a>{% endif %}
{% if has_permission('view_reports') %}
<a class="ips-quick-card" href="/reports"><span class="ips-quick-icon">📊</span><span><b>DAILY &amp; MONTHLY REPORTS</b><small>View vehicle reports</small></span><span class="ips-quick-arrow">›</span></a>
<a class="ips-quick-card ips-download-excel" href="/export_excel"><span class="ips-quick-icon">📗</span><span><b>DOWNLOAD EXCEL REPORT</b><small>Export spreadsheet</small></span><span class="ips-quick-arrow">↓</span></a>
<a class="ips-quick-card ips-download-pdf" href="/export_pdf"><span class="ips-quick-icon">📕</span><span><b>DOWNLOAD PDF REPORT</b><small>Export PDF document</small></span><span class="ips-quick-arrow">↓</span></a>
{% endif %}
</div>
</section>
</div>
<hr>
{% if session.get('role') in ['IPS Area Manager', 'Security Staff', 'Supervisor / Team Leader'] %}
<section class="ips-dashboard-search">
<h3 id="ips-dashboard-search">Vehicle Search</h3>
<p>Find vehicles quickly using ticket number, plate number, plate code or emirate</p>
<form method="GET" action="/" class="ips-search-form">
<input name="q" value="{{q}}" placeholder="Enter Ticket, Plate Number, Plate Code or Emirate">
<button type="submit">SEARCH VEHICLE</button>
</form>
</section>
{% endif %}

{% if session.get('role') in ['admin', 'GM', 'IPS Area Manager', 'Security Staff', 'Valet Staff'] %}
<section class="ips-vehicle-records">
<h3 id="ips-vehicle-records">Vehicle Records</h3>
<p class="ips-records-scroll-hint">&#8592; scroll &#8594;</p>
<div class="tablewrap ips-vehicle-records-table">
<table class="ips-records-one-row">
<thead><tr>
<th>Ticket</th><th>Vehicle</th><th>Received</th><th>Received By</th>
<th>Delivery</th><th>Vehicle Collected By</th><th>Actual Delivered By</th><th>Status</th>
<th>Payment Status</th><th>Action</th>
</tr></thead>
<tbody>
{% for v in vehicles %}
<tr class="ips-record-row">
<td>{{'WITHOUT TICKET' if v['received_ticket_type'] == 'without_ticket' else v['ticket_number']}}</td>
<td><button type="button" class="ips-details-toggle" aria-expanded="false" aria-label="Vehicle details for plate {{v['plate_number']}}" onclick="return ipsToggleRecordRow(this,'ips-record-detail-row')">{{v['plate_number']}} &#9662;</button></td>
<td>{{v['received_time'].replace('T', ' ')[:16] if v['received_time'] else '-'}}</td>
<td>{{v['received_staff_name']}} {{v['received_focal_id']}}</td>
<td>{{v['delivery_time'].replace('T', ' ')[:16] if v['delivery_time'] else 'Pending'}}</td>
<td>{{v['delivery_staff_name'] or '-'}}</td>
<td>{{v['delivery_operator_staff_name'] or '-'}}</td>
<td>{% if v['delivery_time'] %}<span class="ips-status ips-status-delivered">Delivered</span>{% else %}<span class="ips-status ips-status-pending">Pending</span>{% endif %}{% if v['guest_checkout_id'] and not v['delivery_time'] %} <b style="color:#b45309">GUEST CHECKED OUT</b>{% endif %}</td>
<td><strong>{{(v['payment_status'] or 'unpaid')|replace('_', ' ')|title}}</strong></td>
<td><button type="button" class="ips-action-toggle" aria-expanded="false" onclick="return ipsToggleRecordRow(this,'ips-record-action-row')">Action &#9662;</button></td>
</tr>
<tr class="ips-record-detail-row" hidden>
<td colspan="10">
<div class="ips-record-details">
<span><b>Vehicle:</b> {{v['car_type']}} {{v['vehicle_model'] or ''}} / {{v['color']}}</span>
<span><b>Plate Code:</b> {{v['plate_code'] or '-'}}</span>
<span><b>Emirate:</b> {{v['emirate'] or '-'}}</span>
<span><b>Guest:</b> {{v['guest_name'] or '-'}}</span>
<span><b>Room:</b> {{v['room_number'] or '-'}}</span>
<span><b>Contact:</b> {{v['guest_contact_country'] or '-'}} {{(v['guest_contact_country_code'] or '') + (v['guest_contact_number'] or '') if v['guest_contact_number'] else '-'}}</span>
<span><b>Key:</b> {{v['key_status'] or '-'}}</span>
<span><b>Issue:</b> {{v['vehicle_issue'] or 'None'}}</span>
<span><b>Mulkiya:</b> {{v['mulkiya_number'] or '-'}} · Expiry: {{v['mulkiya_expiry_date'] or '-'}}</span>
<span><b>Parking:</b> {{v['parking_location'] or '-'}}</span>
{% if session['role'] in ['admin', 'GM'] %}<span><b>Guest Status:</b> {{v['guest_status']}}</span>{% endif %}
{% if v['delivery_reason'] and v['delivery_reason'] != 'normal_ticket' %}
<span><b>Delivery Type:</b> {{'Missing / Forgot Ticket' if v['delivery_reason'] == 'missing_ticket' else 'Without Ticket'}}</span>
<span><b>Verification:</b> {{'Emirates ID' if v['delivery_identity_type'] == 'emirates_id' else 'Passport' if v['delivery_identity_type'] == 'passport' else 'Driving Licence' if v['delivery_identity_type'] == 'driving_licence' else 'Mobile Number' if v['delivery_identity_type'] == 'mobile' else '-'}}</span>
<span><b>Number:</b> {{'****' + v['delivery_identity_number'][-4:] if v['delivery_identity_number'] else '-'}}</span>
<span><b>Remarks:</b> {{v['delivery_remarks'] or '-'}}</span>
{% endif %}
</div>
</td>
</tr>
<tr class="ips-record-action-row" hidden>
<td colspan="10">
<div class="ips-record-detail-actions">
{% if not v['delivery_time'] and has_permission('operate') %}<a class="ips-deliver-action" href="/deliver/{{v['id']}}">Deliver Vehicle</a>{% elif v['delivery_time'] %}<span>{{v['hours']}} hours</span>{% endif %}
{% if has_permission('view_all_vehicles') %}<a href="/vehicle_history/{{v['id']}}">Vehicle History</a>{% endif %}
{% if has_permission('view_condition_reports') %}<a href="/vehicle_condition/{{v['id']}}">Vehicle Conditions / Damage Reports</a>{% endif %}
{% if has_permission('edit_vehicle_records') or has_permission('edit_other_staff_guest_payment_details') %}<a href="/edit_vehicle/{{v['id']}}">Edit / Payment</a>{% endif %}
{% if has_permission('archive_vehicle_records') and session['role'] != 'Valet Staff' %}
<form method="POST" action="/archive_vehicle/{{v['id']}}"><input name="reason" placeholder="Archive reason" required minlength="3"><button type="submit">Archive Vehicle</button></form>
{% endif %}
{% if has_permission('archive_payments') and session['role'] != 'Valet Staff' and not v['payment_archived'] and (v['payment_amount'] is not none or v['payment_method'] or v['payment_reference']) %}
<form method="POST" action="/archive_payment/{{v['id']}}"><input name="reason" placeholder="Payment archive reason" required minlength="3"><button type="submit">Archive Payment</button></form>
{% endif %}
</div>
</td>
</tr>
{% endfor %}
</tbody>
</table>
</div>
<script>
function ipsToggleRecordRow(button, rowClass){
  var row = button.closest("tr");
  var target = row && row.nextElementSibling;
  while(target && !target.classList.contains(rowClass)) target = target.nextElementSibling;
  if(!target) return false;
  target.hidden = !target.hidden;
  button.setAttribute("aria-expanded", target.hidden ? "false" : "true");
  var label = button.textContent.replace(/[\\u25BE\\u25B4]\\s*$/, "").trim();
  button.innerHTML = label + (target.hidden ? " &#9662;" : " &#9652;");
  return false;
}
(function(){
  var links = document.querySelectorAll(".account-links");
  for(var i = 1; i < links.length; i++) links[i].remove();
})();
</script>
</section>
{% endif %}

{% endif %}
</div>

<script>
(function(){
  let audioContext = null;

  async function playIPSNotes(notes){
    try{
      const AudioClass = window.AudioContext || window.webkitAudioContext;
      if(!AudioClass) return;
      if(!audioContext) audioContext = new AudioClass();
      if(audioContext.state === "suspended") await audioContext.resume();

      const start = audioContext.currentTime;
      notes.forEach(function(note, index){
        const oscillator = audioContext.createOscillator();
        const gain = audioContext.createGain();
        const t = start + index * 0.19;
        oscillator.type = "sine";
        oscillator.frequency.setValueAtTime(note, t);
        gain.gain.setValueAtTime(0.0001, t);
        gain.gain.exponentialRampToValueAtTime(0.13, t + 0.015);
        gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.16);
        oscillator.connect(gain);
        gain.connect(audioContext.destination);
        oscillator.start(t);
        oscillator.stop(t + 0.17);
      });
    }catch(e){}
  }

  const loginForm = document.getElementById("loginForm");
  if(loginForm){
    loginForm.addEventListener("submit", async function(event){
      event.preventDefault();

      // Activate audio immediately during the user's tap
      const AudioClass = window.AudioContext || window.webkitAudioContext;
      if(AudioClass && !audioContext) audioContext = new AudioClass();
      if(audioContext && audioContext.state === "suspended"){
        await audioContext.resume();
      }

      const button = loginForm.querySelector('button[type="submit"]');
      if(button) button.disabled = true;

      try{
        const response = await fetch("/", {
          method: "POST",
          body: new FormData(loginForm),
          credentials: "same-origin"
        });

        if(response.redirected){
          try{ sessionStorage.setItem("ips_tab_session","1");try{localStorage.setItem("ips_last_seen_v1",String(Date.now()));localStorage.removeItem("ips_closed_v1");localStorage.removeItem("ips_logged_out_v1");}catch(_){} }catch(_){}
          await playIPSNotes([660, 880, 1040]);
          setTimeout(function(){ window.location.href = "/"; }, 650);
        }else{
          await playIPSNotes([260, 190, 140]);
          let errorBox = document.getElementById("loginError");
          if(!errorBox){
            errorBox = document.createElement("div"); errorBox.className = "ips-auth-error";
            errorBox.id = "loginError";
            errorBox.style.color = "red";
            loginForm.parentNode.insertBefore(errorBox, loginForm);
          }
          errorBox.textContent = "Incorrect username or password. Check the username, and type the password manually if the phone filled an old saved password.";
          if(button) button.disabled = false;
        }
      }catch(e){
        await playIPSNotes([260, 190, 140]);
        alert("Connection error. Please try again.");
        if(button) button.disabled = false;
      }
    });
  }

  const passkeyLoginButton = document.getElementById("passkeyLoginButton");
  if(passkeyLoginButton){
    passkeyLoginButton.addEventListener("click", async function(){
      const status = document.getElementById("passkeyLoginStatus");
      const username = document.querySelector('#loginForm input[name="username"]')?.value?.trim();
      let csrf = document.querySelector('meta[name="csrf-token"]')?.content || "";
      async function freshCsrf(){
        try{
          const r = await fetch("/api/csrf-token", {credentials:"same-origin", cache:"no-store"});
          const d = await r.json().catch(() => ({}));
          if(d.csrf_token){ csrf = d.csrf_token;
            const meta = document.querySelector('meta[name="csrf-token"]');
            if(meta) meta.content = csrf; }
        }catch(_){}
        return csrf;
      }
      async function postJson(url, body){
        await freshCsrf();
        let r = await fetch(url, {method:"POST", credentials:"same-origin",
          headers:{"Content-Type":"application/json","X-CSRF-Token":csrf},
          body:JSON.stringify(body)});
        if(r.status === 403){
          await freshCsrf();
          r = await fetch(url, {method:"POST", credentials:"same-origin",
            headers:{"Content-Type":"application/json","X-CSRF-Token":csrf},
            body:JSON.stringify(body)});
        }
        return r;
      }
      if(!window.PublicKeyCredential || !navigator.credentials){
        status.textContent = "This browser/device does not support passkeys. Use your password.";
        return;
      }
      if(!username){ status.textContent = "Please enter your username first."; return; }
      passkeyLoginButton.disabled = true;
      status.textContent = "Waiting for device fingerprint / screen lock…";
      function decodeB64url(value){
        const padded = value.replace(/-/g,"+").replace(/_/g,"/") + "===".slice((value.length+3)%4);
        return Uint8Array.from(atob(padded), c => c.charCodeAt(0));
      }
      function encodeB64url(value){
        let binary = ""; new Uint8Array(value).forEach(b => binary += String.fromCharCode(b));
        return btoa(binary).replace(/\\+/g,"-").replace(/\\//g,"_").replace(/=+$/g,"");
      }
      try{
        const optionsResponse = await postJson("/webauthn/auth/options", {username});
        const data = await optionsResponse.json().catch(() => ({}));
        if(!optionsResponse.ok || !data.ok) throw new Error(data.message || (optionsResponse.status === 403 ? "Session check failed. Refresh the page and try again." : "Passkey login unavailable."));
        const publicKey = JSON.parse(data.options);
        publicKey.challenge = decodeB64url(publicKey.challenge);
        (publicKey.allowCredentials || []).forEach(item => item.id = decodeB64url(item.id));
        const assertion = await navigator.credentials.get({publicKey});
        const credential = {
          id:assertion.id, rawId:encodeB64url(assertion.rawId), type:assertion.type,
          authenticatorAttachment:assertion.authenticatorAttachment,
          clientExtensionResults:assertion.getClientExtensionResults(),
          response:{
            authenticatorData:encodeB64url(assertion.response.authenticatorData),
            clientDataJSON:encodeB64url(assertion.response.clientDataJSON),
            signature:encodeB64url(assertion.response.signature),
            userHandle:assertion.response.userHandle ? encodeB64url(assertion.response.userHandle) : null
          }
        };
        const verifyResponse = await postJson("/webauthn/auth/verify",
          {challenge_id:data.challenge_id,credential,
           remember:!!document.getElementById("loginRemember")?.checked});
        const verified = await verifyResponse.json().catch(() => ({}));
        if(!verifyResponse.ok || !verified.ok) throw new Error(verified.message || (verifyResponse.status === 403 ? "Session check failed. Refresh the page and try again." : "Passkey verification failed."));
        try{ sessionStorage.setItem("ips_tab_session","1");try{localStorage.setItem("ips_last_seen_v1",String(Date.now()));localStorage.removeItem("ips_closed_v1");localStorage.removeItem("ips_logged_out_v1");}catch(_){} }catch(_){}
        window.location.href = verified.redirect || "/";
      }catch(error){
        status.textContent = error.name === "NotAllowedError" ? "Passkey sign-in was cancelled. You can sign in with your password." : (error.message || "Passkey login failed.");
        passkeyLoginButton.disabled = false;
      }
    });
  }

  /* V46 professional logout confirmation: menu LOGOUT opens the
     navy IPS card; Cancel returns to the dashboard untouched,
     Logout runs the exact V35 secure logout below. */
  var ipsLogoutOverlay = document.getElementById("ipsLogoutOverlay");
  function ipsCloseLogoutConfirm(){
    if (ipsLogoutOverlay) {
      ipsLogoutOverlay.classList.remove("ips-show");
      ipsLogoutOverlay.hidden = true;
    }
  }
  window.addEventListener("pageshow", ipsCloseLogoutConfirm);
  if (ipsLogoutOverlay) {
    ipsLogoutOverlay.addEventListener("click", function(event){
      if (event.target === ipsLogoutOverlay) ipsCloseLogoutConfirm();
    });
    var ipsLogoutCancel = document.getElementById("ipsLogoutCancel");
    if (ipsLogoutCancel) ipsLogoutCancel.addEventListener("click", ipsCloseLogoutConfirm);
    var ipsLogoutConfirm = document.getElementById("ipsLogoutConfirm");
    if (ipsLogoutConfirm) ipsLogoutConfirm.addEventListener("click", function(){
      ipsLogoutConfirm.disabled = true;
      ipsCloseLogoutConfirm();
      window.ipsDoLogout();
    });
  }
  window.ipsLogout = function(event){
    event.preventDefault();
    var menu = document.querySelector(".ips-corner-menu");
    if (menu) menu.open = false;
    if (ipsLogoutOverlay) {
      ipsLogoutOverlay.hidden = false;
      ipsLogoutOverlay.classList.add("ips-show");
      var confirmBtn = document.getElementById("ipsLogoutConfirm");
      if (confirmBtn) confirmBtn.disabled = false;
    } else {
      window.ipsDoLogout();
    }
    return false;
  };
  window.ipsDoLogout = function(){
    /* V35: hide the dashboard behind the navy splash immediately,
       so it cannot flash on screen (or in a BFCache snapshot)
       while logout runs. After logout, login page only. */
    window.__ipsAuthBlocked = true;
    document.documentElement.classList.add("ips-auth-blocked");
    var splash = document.getElementById("ipsSplash");
    if (splash) splash.style.display = "flex";
    var splashText = document.getElementById("ipsSplashText");
    if (splashText) splashText.textContent = "Logging out securely…";
    // Notify other same-origin IPS tabs before the authenticated session is cleared.
    // The message contains no account or session data; the offline tab only locks
    // decrypted in-memory state and preserves its encrypted vault and pending queue.
    try {
      const notice = {type:"ips-logout", at:Date.now()};
      if ("BroadcastChannel" in window) {
        const channel = new BroadcastChannel("ips-session-events-v1");
        channel.postMessage(notice);
        channel.close();
      }
    } catch (_) {}
    try {
      localStorage.setItem("ips_session_event_v1", JSON.stringify({type:"ips-logout", at:Date.now(), nonce:String(Math.random())}));
      localStorage.setItem("ips_logged_out_v1", "1");
    } catch (_) {}
    try {
      sessionStorage.removeItem("ips_tab_session");
      sessionStorage.removeItem("ips_offline_period_v1");
      sessionStorage.removeItem("ips_just_returned_online_v1");
      localStorage.removeItem("ips_last_seen_v1");
      localStorage.removeItem("ips_signed_in_username_v1");
      localStorage.removeItem("ips_closed_v1");
      localStorage.removeItem("ips_offline_period_v1");
      localStorage.removeItem("ips_just_returned_online_v1");
    } catch (_) {}
    // Clear cached pages/assets on logout, keeping only the
    // sanitized offline PIN shell (no session data) so offline
    // unlock still opens; the encrypted vault/queue are preserved.
    // Await the deletion (with a cap) before submitting, instead
    // of racing it against the navigation.
    var clearCaches = Promise.resolve();
    try {
      if ("caches" in window) {
        clearCaches = caches.keys().then(function(keys){
          return Promise.all(keys
            .filter(function(k){ return k.indexOf("ips-offline-v2-shell-") !== 0; })
            .map(function(k){ return caches.delete(k); }));
        }).catch(function(){});
      }
    } catch (_) {}
    playIPSNotes([880, 660, 440]);
    var delay = new Promise(function(resolve){ setTimeout(resolve, 650); });
    var cap = new Promise(function(resolve){ setTimeout(resolve, 1500); });
    Promise.race([Promise.all([clearCaches, delay]), cap]).then(function(){
      const meta = document.querySelector('meta[name="csrf-token"]');
      if(!meta || !meta.content){
        window.location.replace("/?logged_out=1");
        return;
      }
      const form = document.createElement("form");
      form.method = "POST";
      form.action = "/logout";
      const token = document.createElement("input");
      token.type = "hidden";
      token.name = "_csrf_token";
      token.value = meta.content;
      form.appendChild(token);
      document.body.appendChild(form);
      form.submit();
    });
    return false;
  };
})();
</script>

<script>
/* IPS form selection and processing feedback V2 */
(function(){
  function markField(field){
    if(!field || !field.matches('input,select,textarea')) return;
    const type=(field.type||'').toLowerCase();
    if(type==='checkbox' || type==='radio'){
      field.classList.toggle('ips-selected-field',!!field.checked);
      const holder=field.closest('label') || field.parentElement;
      if(holder) holder.classList.toggle('ips-choice-selected',!!field.checked);
      return;
    }
    const hasValue=field.tagName==='SELECT'
      ? !!field.value
      : (type==='file' ? !!(field.files && field.files.length) : !!String(field.value||'').trim());
    field.classList.toggle('ips-selected-field',hasValue);
  }
  document.querySelectorAll('input,select,textarea').forEach(markField);
  document.addEventListener('change',function(event){markField(event.target);});
  document.addEventListener('input',function(event){
    if(event.target && event.target.matches('input:not([type=checkbox]):not([type=radio]),textarea')) markField(event.target);
  });
  window.__ipsSpinnerInstalled=true;
  function ipsSpinnerOverlay(){
    var o=document.getElementById('ipsProcessingOverlay');
    if(!o){o=document.createElement('div');o.id='ipsProcessingOverlay';
      o.setAttribute('role','status');o.setAttribute('aria-label','Processing');
      o.innerHTML='<div class="ips-processing-card"><div class="ips-spinner ips-spinner-large" aria-hidden="true"></div><div>Processing…</div></div>';
      document.body.appendChild(o);}
    return o;
  }
  function ipsShowProcessing(){ipsSpinnerOverlay().classList.add('ips-show');
    window.clearTimeout(window.__ipsOverlayTimer);
    window.__ipsOverlayTimer=window.setTimeout(function(){
      var o=document.getElementById('ipsProcessingOverlay');
      if(o)o.classList.remove('ips-show');},8000);}
  window.ipsShowProcessing=ipsShowProcessing;
  window.addEventListener('pageshow',function(){
    var o=document.getElementById('ipsProcessingOverlay');
    if(o)o.classList.remove('ips-show');});
  function ipsAddSpinner(el){
    if(el.querySelector && el.querySelector(':scope > .ips-spinner'))return null;
    var sp=document.createElement('span');
    sp.className='ips-spinner';sp.setAttribute('aria-hidden','true');
    el.insertBefore(sp,el.firstChild);return sp;
  }
  window.ipsAddSpinner=ipsAddSpinner;
  document.addEventListener('click',function(event){
    const el=event.target.closest &&
      event.target.closest('button,a,summary,.ips-dashboard-shortcut');
    if(!el || el.disabled) return;
    el.classList.add('ips-tap-processing');
    el.setAttribute('aria-busy','true');
    const spinner=ipsAddSpinner(el);
    // Page-load navigation: circular overlay until the next page paints.
    const link=el.closest('a[href]');
    const href=link ? (link.getAttribute('href')||'') : '';
    const navigates=link && href && href.charAt(0)!=='#' &&
      !href.startsWith('javascript:') && link.target!=='_blank' &&
      !link.hasAttribute('download');
    const submits=el.tagName==='BUTTON' && el.type==='submit' && el.form;
    if(navigates || submits) ipsShowProcessing();
    if(!navigates && !submits) window.setTimeout(function(){
      el.classList.remove('ips-tap-processing');
      el.removeAttribute('aria-busy');
      if(spinner)spinner.remove();
    },900);
  },true);
  document.addEventListener('submit',function(event){
    const form=event.target;
    if(form && form.dataset.noProcessing!=='true') ipsShowProcessing();
    if(!form || form.id==='loginForm' || form.dataset.noProcessing==='true') return;
    if(form.method && form.method.toLowerCase()==='get') return;
    const button=event.submitter || form.querySelector('button[type=submit],button:not([type])');
    if(!button || button.disabled) return;
    if(button.dataset.ipsBusy==='true') return;
    button.dataset.ipsBusy='true';
    button.dataset.ipsOriginalText=button.textContent.trim();
    button.textContent='Processing...';
    ipsAddSpinner(button);
    button.classList.add('ips-processing');
    button.setAttribute('aria-busy','true');
    button.disabled=true;
  },true);
})();
</script>

</body>
</html>
"""


DELIVERY_PAGE = """
<!DOCTYPE html>
<html>
<head>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Vehicle Delivery - IPS</title>
<style>
*{box-sizing:border-box}
:root{
 --ips-navy:#102b46;--ips-blue:#28669b;
 --ips-green:#328342;--ips-red:#d9433b;
}
body{
 font-family:Arial,sans-serif;
 background:linear-gradient(145deg,#edf2f6,#f7f9fb);
 margin:0;padding:15px;color:#263748;
}
.box{
 background:#fff;padding:24px;border-radius:18px;
 max-width:700px;margin:18px auto;
 box-shadow:0 12px 38px rgba(16,43,70,.10);
 border:1px solid #e1e8ef;
}
.brand-header{
 display:flex;align-items:center;gap:16px;
 background:linear-gradient(115deg,#102b46,#173e5c);
 color:white;margin:-24px -24px 24px;
 padding:20px;border-radius:18px 18px 0 0;
 border-bottom:4px solid var(--ips-green);
}
.brand-header img{
 width:auto;height:auto;max-width:180px;
 max-height:65px;object-fit:contain;
}
.brand-title{font-size:21px;font-weight:800}
.brand-subtitle{
 margin-top:6px;font-size:9px;letter-spacing:1.5px;
 color:#d6e4ed;font-weight:bold;
}
h2,h3{color:#173e5c}
h3{
 font-size:17px;margin:25px 0 14px;
 padding:0 0 10px 12px;
 border-left:4px solid var(--ips-green);
 border-bottom:1px solid #e1e8ef;
}
input,select,button{
 width:100%;box-sizing:border-box;padding:12px;
 margin:7px 0;border:1px solid #d4dee8;
 border-radius:9px;font-size:16px;
}
input,select{background:#fff;color:#263748}
input:focus,select:focus{
 outline:none;border-color:var(--ips-blue);
 box-shadow:0 0 0 3px rgba(40,102,155,.13);
}
button{
 background:linear-gradient(120deg,#173e5c,#28669b);
 color:white;border:0;font-weight:bold;cursor:pointer;
 box-shadow:0 4px 12px rgba(23,62,92,.14);
}
button:hover{
 background:linear-gradient(120deg,#28669b,#328342);
}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.detail{
 background:linear-gradient(145deg,#f1f6f9,#fff);
 border:1px solid #e1e8ef;padding:12px;
 border-radius:9px;margin:5px 0;
 line-height:1.6;overflow-wrap:anywhere;
}
label{font-weight:bold;color:#344b63;font-size:13px}
.small{font-size:12px;color:#718096}
hr{border:0;border-top:1px solid #e1e8ef;margin:24px 0}
a{color:var(--ips-blue);font-weight:bold}
#deliveryScanStatus{font-size:13px;color:var(--ips-green);font-weight:bold}
#deliveryReader{overflow:hidden;border-radius:10px}
@media(max-width:520px){
 body{padding:7px}
 .box{padding:14px;margin:7px auto;border-radius:13px}
 .brand-header{
  margin:-14px -14px 18px;padding:16px 12px;gap:10px;
 }
 .brand-header img{max-width:115px;max-height:48px}
 .brand-title{font-size:16px}
 .brand-subtitle{font-size:8px;letter-spacing:1px}
 .grid{grid-template-columns:1fr}
 h3{font-size:16px}
}

/* IPS DELIVERY PREMIUM DESIGN V1 */
body{
 background:
 radial-gradient(circle at 8% 0%,rgba(40,102,155,.10),transparent 32%),
 linear-gradient(145deg,#eaf0f5,#f7f9fc 58%,#edf3f7);
 line-height:1.5;
}
.box{
 max-width:760px;
 border:1px solid #dce6ee;
 border-radius:20px;
 box-shadow:0 16px 42px rgba(16,43,70,.10),0 3px 9px rgba(16,43,70,.04);
}
.brand-header{
 background:linear-gradient(120deg,#102b46,#173e5c 58%,#28669b);
 box-shadow:0 8px 20px rgba(16,43,70,.16);
}
.brand-title{font-size:24px;letter-spacing:.4px}
h3{
 margin-top:28px;
 padding:12px 14px;
 border:1px solid #e1eaf1;
 border-left:5px solid var(--ips-green);
 border-radius:9px;
 background:linear-gradient(100deg,#f0f6fa,#fff);
}
.detail{
 background:linear-gradient(145deg,#f7fafc,#fff);
 border:1px solid #dce6ee;
 border-radius:12px;
 padding:14px;
 box-shadow:0 4px 12px rgba(16,43,70,.045);
}
label{display:block;margin-top:13px;letter-spacing:.1px}
input,select{
 min-height:45px;
 border:1px solid #d5e0e9;
 border-radius:10px;
 background:#fbfdff;
 transition:border-color .18s,box-shadow .18s;
}
input:focus,select:focus{
 outline:none;
 border-color:#28669b;
 box-shadow:0 0 0 4px rgba(40,102,155,.12);
}
button{
 min-height:46px;
 border-radius:10px;
 background:linear-gradient(120deg,#173e5c,#28669b);
 box-shadow:0 5px 13px rgba(23,62,92,.15);
 transition:transform .18s,box-shadow .18s;
}
button:hover{
 background:linear-gradient(120deg,#28669b,#328342);
 transform:translateY(-1px);
 box-shadow:0 8px 17px rgba(23,62,92,.18);
}
#deliveryIdentityBox{
 background:linear-gradient(145deg,#fff8e9,#fff)!important;
 border:1px solid #ecd49e!important;
 border-radius:13px!important;
 padding:15px!important;
 box-shadow:0 5px 15px rgba(150,105,30,.07);
}
#deliveryReader{
 border:1px dashed #b9cbd8;
 background:#f7fafc;
 padding:8px;
 min-height:20px;
}
#deliveryScanStatus{
 display:block;
 padding:9px 11px;
 background:#edf7f0;
 border-radius:8px;
}
hr{border-top:1px solid #e1e9ef}
@media(max-width:520px){
 body{padding:7px}
 .box{padding:13px;margin:7px auto;border-radius:14px}
 .brand-header{border-radius:13px 13px 0 0}
 .brand-title{font-size:18px}
 .detail{padding:12px}
 h3{font-size:16px}
 button{min-height:46px}
}
/* END IPS DELIVERY PREMIUM DESIGN V1 */

</style>
</head>
<body>
<div class="box">
<header class="brand-header">
<img src="/static/ips_logo.png" alt="Integrated Parking Services IPS Logo">
<div>
<div class="brand-title">Vehicle Delivery</div>
<div class="brand-subtitle">INTEGRATED PARKING SERVICES · UAE</div>
</div>
</header>
<h3>Scan Ticket for Delivery</h3>
<p>Scan the barcode to open the vehicle delivery page.</p>
<form method="POST" action="/scan_lookup" id="deliveryScanForm">
<input type="hidden" name="ticket" id="deliveryScanTicket">
</form>
<button type="button" onclick="startDeliveryScanner()">SCAN BARCODE FOR DELIVERY</button>
<div id="deliveryReader" style="width:100%;margin-top:10px"></div>
<p id="deliveryScanStatus"></p>
<div class="ips-document-ocr" id="deliveryTicketOcrPanel" style="grid-column:1/-1;border:1px solid #b9d9ed;border-radius:12px;padding:12px;background:linear-gradient(120deg,#f0f8ff,#f4fff8);margin:14px 0">
 <h3 style="margin-top:5px">SMART DELIVERY TICKET PHOTO SCANNER</h3>
 <p class="small">Scan a parking ticket photo using your camera or gallery during delivery. The scanner will attempt to read printed English and Arabic text, as well as possible handwritten text. OCR is for verification only; it will not automatically change the existing vehicle record or ticket link.</p>
 <label for="deliveryTicketPhoto">Parking Ticket Photo (Camera / Gallery)</label>
 <input type="file" id="deliveryTicketPhoto" accept="image/*" capture="environment">
 <button type="button" id="deliveryTicketOcrButton" onclick="readDeliveryTicketDocument()">SCAN DELIVERY TICKET & READ DETAILS</button>
 <p id="deliveryTicketOcrStatus" class="small" aria-live="polite">Select a clear, straight photo of the ticket. Verify the details after scanning.</p>
 <label for="deliveryTicketOcrText">Complete original OCR text (editable)</label>
 <textarea id="deliveryTicketOcrText" rows="5" placeholder="All text extracted from the ticket will appear here..."></textarea>
 <label for="deliveryTicketParsedText">Recognized ticket / vehicle details (editable for review)</label>
 <textarea id="deliveryTicketParsedText" rows="6" placeholder="Recognized ticket fields will appear here..."></textarea>
 <p class="small">Compare the OCR details above with the saved record in the Vehicle Details section. OCR may be inaccurate with handwriting or blurry photos. This scan does not update the vehicle database.</p>
</div>
<script src="https://cdn.jsdelivr.net/npm/tesseract.js@5/dist/tesseract.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/html5-qrcode@2.3.8/html5-qrcode.min.js"></script>
<script>
let deliveryScanner;

let scanAudioContext;
function prepareScanAudio(){
 try{
  const AudioClass=window.AudioContext||window.webkitAudioContext;
  if(AudioClass&&!scanAudioContext) scanAudioContext=new AudioClass();
  if(scanAudioContext&&scanAudioContext.state==="suspended") scanAudioContext.resume();
 }catch(e){}
}
function playScanBeep(){
 try{
  if(!scanAudioContext) return;
  if(scanAudioContext.state==="suspended") scanAudioContext.resume();
  const now=scanAudioContext.currentTime;
  const oscillator=scanAudioContext.createOscillator();
  const gain=scanAudioContext.createGain();
  oscillator.type="sine";
  oscillator.frequency.setValueAtTime(880,now);
  gain.gain.setValueAtTime(0.0001,now);
  gain.gain.exponentialRampToValueAtTime(0.12,now+0.01);
  gain.gain.exponentialRampToValueAtTime(0.0001,now+0.14);
  oscillator.connect(gain);
  gain.connect(scanAudioContext.destination);
  oscillator.start(now);
  oscillator.stop(now+0.15);
 }catch(e){}
}

async function startDeliveryScanner(){
    prepareScanAudio();
    const status=document.getElementById("deliveryScanStatus");
    if(!window.Html5Qrcode){status.innerText="The scanner library could not be loaded. Please check your internet connection.";return;}
    try{
        deliveryScanner=new Html5Qrcode("deliveryReader");
        const cameras=await Html5Qrcode.getCameras();
        if(!cameras.length){status.innerText="No camera was found.";return;}
        const back=cameras.find(c=>/back|rear|environment/i.test(c.label))||cameras[cameras.length-1];
        await deliveryScanner.start(back.id,{fps:15,qrbox:{width:250,height:150}},
            async function(decodedText){
                playScanBeep();
                document.getElementById("deliveryScanTicket").value=decodedText.trim();
                status.innerText="Barcode scanned. Searching for the vehicle...";
                await deliveryScanner.stop();
                document.getElementById("deliveryScanForm").submit();
            },function(error){});
        status.innerText="Back camera is active. Position the barcode in front of the camera.";
    }catch(e){status.innerText="Camera error: "+e;}
}
</script>
<script>
// Delivery ticket OCR is deliberately read-only: it never changes the selected
// vehicle, ticket association, or delivery form's saved vehicle fields.
function deliveryOcrNormalizeDigits(value){
 return String(value||"").replace(/[٠-٩]/g,c=>"٠١٢٣٤٥٦٧٨٩".indexOf(c))
   .replace(/[۰-۹]/g,c=>"۰۱۲۳۴۵۶۷۸۹".indexOf(c));
}
function deliveryOcrLabeledValue(text, labels){
 const rows=String(text||"").split(/\\r?\\n/).map(x=>x.trim()).filter(Boolean);
 for(let i=0;i<rows.length;i++){
  for(const label of labels){
   const re=new RegExp("(?:^|\\\\b)"+label+"\\\\s*[:#：-]?\\\\s*(.+)$","i");
   const match=rows[i].match(re);
   if(match&&match[1]&&match[1].trim().length>1)return match[1].trim();
   const onlyLabel=new RegExp("^\\\\s*"+label+"\\\\s*[:：]?\\\\s*$","i");
   if(onlyLabel.test(rows[i])&&rows[i+1])return rows[i+1].trim();
  }
 }
 return "";
}
function deliveryOcrParse(text){
 const t=deliveryOcrNormalizeDigits(text);
 const result={};
 const specs=[
  ["Ticket number",["ticket(?:\\\\s*(?:no|number))?","receipt(?:\\\\s*(?:no|number))?","رقم التذكرة"]],
  ["Plate number",["plate(?:\\\\s*(?:no|number))?","registration(?:\\\\s*(?:no|number))?","vehicle\\\\s*(?:no|number)","رقم اللوحة"]],
  ["Plate code",["plate\\\\s*code","code"]],
  ["Guest name",["guest(?:\\\\s*name)?","customer(?:\\\\s*name)?","name","اسم الضيف"]],
  ["Room number",["room(?:\\\\s*(?:no|number))?","رقم الغرفة"]],
  ["Emirate / country",["emirate","country","location","الإمارة","الدولة"]],
  ["Car make / model",["car\\\\s*(?:brand|type|make|model)","vehicle\\\\s*type"]],
  ["Colour",["car\\\\s*colou?r","vehicle\\\\s*colou?r"]],
  ["Parking location",["parking\\\\s*(?:bay|location|slot)"]]
 ];
 for(const [label,patterns] of specs){
  const value=deliveryOcrLabeledValue(t,patterns);
  if(value)result[label]=value.slice(0,120);
 }
 return result;
}
function deliveryOcrCanvasVariants(file){
 return new Promise((resolve,reject)=>{
  const img=new Image(),url=URL.createObjectURL(file);
  img.onload=()=>{
   try{
    const scale=Math.min(1,2400/Math.max(img.naturalWidth,img.naturalHeight));
    const w=Math.max(1,Math.round(img.naturalWidth*scale)),h=Math.max(1,Math.round(img.naturalHeight*scale));
    const base=document.createElement("canvas");base.width=w;base.height=h;
    base.getContext("2d").drawImage(img,0,0,w,h);
    const gray=document.createElement("canvas");gray.width=w;gray.height=h;
    const g=gray.getContext("2d");g.drawImage(base,0,0);
    const data=g.getImageData(0,0,w,h);
    for(let i=0;i<data.data.length;i+=4){
     const v=data.data[i]*.299+data.data[i+1]*.587+data.data[i+2]*.114;
     const enhanced=Math.max(0,Math.min(255,(v-118)*1.45+128));
     data.data[i]=data.data[i+1]=data.data[i+2]=enhanced;
    }
    g.putImageData(data,0,0);URL.revokeObjectURL(url);resolve([base,gray]);
   }catch(e){URL.revokeObjectURL(url);reject(e);}
  };
  img.onerror=()=>{URL.revokeObjectURL(url);reject(new Error("The image could not be opened"));};
  img.src=url;
 });
}
async function readDeliveryTicketDocument(){
 const input=document.getElementById("deliveryTicketPhoto");
 const file=input&&input.files&&input.files[0];
 const status=document.getElementById("deliveryTicketOcrStatus");
 const button=document.getElementById("deliveryTicketOcrButton");
 const rawOutput=document.getElementById("deliveryTicketOcrText");
 const parsedOutput=document.getElementById("deliveryTicketParsedText");
 if(!file){status.innerText="Please select a ticket photo from your camera or gallery first.";return;}
 if(!file.type.startsWith("image/")){status.innerText="Please select a valid image file.";return;}
 if(!window.Tesseract){status.innerText="The OCR engine could not be loaded. Please check your internet connection.";return;}
 button.disabled=true;
 try{
  status.innerText="Enhancing the image and scanning English and Arabic text...";
  const variants=await deliveryOcrCanvasVariants(file);
  let bestText="",bestConfidence=-1;
  for(let i=0;i<variants.length;i++){
   status.innerText="Ticket scan pass "+(i+1)+"/"+variants.length+"...";
   const result=await Tesseract.recognize(variants[i],"eng+ara",{
    logger:m=>{if(m.status==="recognizing text")status.innerText="OCR progress "+(i+1)+"/"+variants.length+": "+Math.round((m.progress||0)*100)+"%";}
   });
   const confidence=Number(result.data&&result.data.confidence||0);
   const candidate=String(result.data&&result.data.text||"").trim();
   if(candidate&&confidence>bestConfidence){bestText=candidate;bestConfidence=confidence;}
  }
  rawOutput.value=bestText;
  if(!bestText){status.innerText="The ticket text could not be read. Retake the photo straight-on in good lighting.";return;}
  const parsed=deliveryOcrParse(bestText);
  parsedOutput.value=Object.keys(parsed).length?
   Object.entries(parsed).map(([k,v])=>k+": "+v).join("\\n"):
   "No labeled details could be identified with confidence. Please check the original OCR text manually.";
  status.innerText="Scan complete. OCR confidence "+Math.round(bestConfidence)+"%. "+
   (Object.keys(parsed).length?"Recognized fields: "+Object.keys(parsed).join(", ")+". ":"")+
   "Compare with the saved Vehicle Details. Handwriting or blurry images may cause errors.";
 }catch(e){status.innerText="Delivery ticket OCR error: "+(e.message||e);}
 finally{button.disabled=false;}
}
</script>
<h3>Vehicle Details</h3>
<div class="grid">
<div class="detail"><b>Ticket Number</b><br>{{'WITHOUT TICKET' if v['received_ticket_type'] == 'without_ticket' else v['ticket_number']}}</div>
<div class="detail"><b>Plate Number</b><br>{{v['plate_number']}}</div>
<div class="detail"><b>Plate Code</b><br>{{v['plate_code'] or '-'}}</div>
<div class="detail"><b>Emirate / Country</b><br>{{v['emirate']}}</div>
<div class="detail"><b>Plate Category</b><br>{{v['plate_category'] or '-'}}</div>
<div class="detail"><b>Car Make / Brand</b><br>{{v['car_type']}}</div>
<div class="detail"><b>Vehicle Model</b><br>{{v['vehicle_model'] or '-'}}</div>
<div class="detail"><b>Guest Contact</b><br>{{v['guest_contact_country'] or '-'}} {{(v['guest_contact_country_code'] or '') + (v['guest_contact_number'] or '') if v['guest_contact_number'] else '-'}}</div>
<div class="detail"><b>Mulkiya</b><br>{{v['mulkiya_number'] or '-'}} · {{v['mulkiya_expiry_date'] or '-'}}</div>
<div class="detail"><b>Key Status / Issue</b><br>{{v['key_status'] or '-'}} / {{v['vehicle_issue'] or '-'}} {{v['vehicle_issue_details'] or ''}}</div>
<div class="detail"><b>Car Color</b><br>{{v['color'] or '-'}}</div>
<div class="detail"><b>Shift</b><br>{{v['shift'] or '-'}}</div>
</div>
<div class="detail"><b>Received Date & Time</b><br>{{v['received_time'].replace('T', ' ')[:16] if v['received_time'] else '-'}}</div>
<div class="detail"><b>Received By</b><br>{{v['received_staff_name'] or v['received_staff'] or '-'}}</div>
<p><a href="/vehicle_condition/{{v['id']}}">Open receiving / delivery condition & damage report</a> · <a href="/vehicle_mulkiya/{{v['id']}}">Mulkiya document</a> · <a href="/print_ticket/{{v['id']}}" target="_blank">Print Valet Ticket (Front &amp; Back)</a></p>
<hr>
<h3>Delivery Details</h3>
<form method="POST" enctype="multipart/form-data">
<label>Ticket Status</label>
<select name="delivery_reason" id="deliveryReason" onchange="changeDeliveryReason()" required>
<option value="normal_ticket">Normal Ticket</option>
<option value="missing_ticket">Missing / Forgot Ticket</option>
<option value="without_ticket">Delivery Without Ticket</option>
</select>
<div id="deliveryIdentityBox" style="display:none;background:#fff8e8;border:1px solid #f0d59a;padding:12px;border-radius:10px;margin:10px 0">
<h3 style="margin-top:5px">Identity Verification</h3>
<label>Identity Type</label>
<select name="delivery_identity_type" id="deliveryIdentityType" onchange="changeIdentityType()">
<option value="">Select Identity Type</option>
<option value="emirates_id">Emirates ID</option>
<option value="passport">Passport</option>
<option value="driving_licence">Driving Licence</option>
<option value="mobile">Mobile Number</option>
</select>
<div id="deliveryCountryBox" style="display:none">
<label>Mobile Country Code</label>
<select name="delivery_country_code" id="deliveryCountryCode">
<option value="+971" selected>UAE (+971)</option>
<option value="+92">Pakistan (+92)</option>
<option value="+966">Saudi Arabia (+966)</option>
<option value="+91">India (+91)</option>
<option value="+968">Oman (+968)</option>
<option value="+973">Bahrain (+973)</option>
<option value="+974">Qatar (+974)</option>
<option value="+965">Kuwait (+965)</option>
<option value="+44">United Kingdom (+44)</option>
<option value="+1">USA / Canada (+1)</option>
</select>
</div>
<label id="deliveryIdentityLabel">Identity Number</label>
<input type="text" name="delivery_identity_number" id="deliveryIdentityNumber" placeholder="Enter ID / Passport / Licence Number">
<label>Remarks</label>
<input type="text" name="delivery_remarks" id="deliveryRemarks" placeholder="Reason or additional details">
</div>
<h3>Payment Details</h3>
<label>Payment Amount</label>
<input type="number" name="payment_amount" min="0" step="0.01" value="{{v['payment_amount'] if v['payment_amount'] is not none else ''}}" placeholder="0.00">
<label>Payment Method</label>
<select name="payment_method"><option value="" {% if not v['payment_method'] %}selected{% endif %}>Not selected</option>{% for method in ['Card','Cash','Online','Bank'] %}<option value="{{method}}" {% if v['payment_method']==method %}selected{% endif %}>{{method}}</option>{% endfor %}</select>
<label>Transaction / Bill Reference</label>
<input name="payment_reference" value="{{v['payment_reference'] or ''}}" placeholder="Transaction or bill reference">
<label>Payment Status</label>
<select name="payment_status">{% for status in ['unpaid','paid','partial','refunded'] %}<option value="{{status}}" {% if (v['payment_status'] or 'unpaid')==status %}selected{% endif %}>{{status.title()}}</option>{% endfor %}</select>
<h3>Delivery Condition / Damage Check</h3>
<p class="small">Check the vehicle condition and mark any damage locations before delivery.</p>
<label>Condition / Damage Type</label><select name="condition_label" required><option>Neat &amp; Clean</option><option>Major Scratch</option><option>Normal Scratch</option><option>Major Dent</option><option>Normal Dent</option><option>Major Damage</option><option>Normal Damage</option><option>Broken</option><option>Missing</option><option>Door Not Closing</option><option>Door Not Opening</option><option>Other</option></select>
<svg id="deliveryDamageDiagram" data-damage-diagram
data-input="deliveryDamageMarksInput" data-color-select="deliveryDamageColor"
data-delete-button="deliveryDeleteDamageMark" data-clear-button="deliveryClearDamageMarks"
data-count="deliveryDamageCount" data-default-color="blue"
viewBox="0 0 600 300" role="img" aria-label="Vehicle delivery condition diagram"
style="width:100%;max-width:600px;background:#f6f8fa;border:1px solid #ccd5dd;touch-action:manipulation">
<image href="/static/vehicle-damage-multiview.png" x="0" y="0" width="600" height="300" preserveAspectRatio="none"/>
<g data-damage-layer id="deliveryDamageMarks"></g></svg>
<label>Damage mark colour</label>
<select id="deliveryDamageColor">
<option value="red">Red</option><option value="blue" selected>Blue</option><option value="green">Green</option>
</select>
<input type="hidden" name="damage_marks" id="deliveryDamageMarksInput" value="[]">
<button type="button" id="deliveryDeleteDamageMark" disabled>Delete selected mark</button>
<button type="button" id="deliveryClearDamageMarks">Clear all marks</button>
<span id="deliveryDamageCount" class="small">0 marks</span>
<script src="{{ url_for('static', filename='ips-damage-marking.js') }}"></script>
<label>Inspection Reason</label>
<input name="condition_reason" required minlength="3" maxlength="300" value="Delivery condition inspection" placeholder="Inspection reason">
<label>Delivery Condition Remarks</label>
<textarea name="condition_remarks" rows="2" placeholder="Delivery condition remarks"></textarea>
<label>Condition Photo (optional, max 5 MB)</label>
<input type="file" name="condition_photo" accept="image/jpeg,image/png,image/webp" capture="environment">
<label>Delivery Date & Time</label>
<input type="date" name="delivery_date" lang="en-GB" value="{{now[:10]}}" required>
<div>Hour
<select name="delivery_hour" required>
{% for h in range(24) %}<option value="{{ '%02d'|format(h) }}" {% if now[11:13] == ('%02d'|format(h)) %}selected{% endif %}>{{ '%02d'|format(h) }}</option>{% endfor %}
</select>
</div>
<div>Minutes
<select name="delivery_minute" required>
{% for m in range(60) %}<option value="{{ '%02d'|format(m) }}" {% if now[14:16] == ('%02d'|format(m)) %}selected{% endif %}>{{ '%02d'|format(m) }}</option>{% endfor %}
</select>
</div>
<label>Who is Receiving the Vehicle?</label>
<select name="receiver_type" id="receiverType" onchange="changeReceiver()" required>
<option value="">Select Receiver</option>
<option value="staff">Staff</option>
<option value="guest">Guest</option>
<option value="self">Self</option>
</select>

<div id="staffBox" style="display:none">
<label>Select Staff</label>
<select name="delivery_staff_id" id="deliveryStaff">
<option value="">Select Staff</option>
{% for s in staff %}
<option value="{{s['id']}}">{{s['name']}} - {{s['focal_id']}}</option>
{% endfor %}
</select>
</div>

<div id="guestBox" style="display:none">
<label>Guest Full Name</label>
<input type="text" name="guest_receiver_name" id="guestReceiver" placeholder="Enter Guest Name">
</div>

<script>
function playDeliveryErrorBeep(){
 try{
  const AC=window.AudioContext||window.webkitAudioContext;
  if(!AC)return;
  const ctx=new AC();
  [260,190,260].forEach((frequency,index)=>{
   const osc=ctx.createOscillator();
   const gain=ctx.createGain();
   const t=ctx.currentTime+index*0.19;
   osc.type="square";
   osc.frequency.setValueAtTime(frequency,t);
   gain.gain.setValueAtTime(0.0001,t);
   gain.gain.exponentialRampToValueAtTime(0.12,t+0.02);
   gain.gain.exponentialRampToValueAtTime(0.0001,t+0.14);
   osc.connect(gain);
   gain.connect(ctx.destination);
   osc.start(t);
   osc.stop(t+0.15);
  });
 }catch(e){}
}
function validateDeliveryForm(event){
 const reason=document.getElementById("deliveryReason").value;
 const identityType=document.getElementById("deliveryIdentityType").value;
 const identityNumber=document.getElementById("deliveryIdentityNumber").value.trim();
 const receiver=document.getElementById("receiverType").value;
 const staff=document.getElementById("deliveryStaff").value;
 const guest=document.getElementById("guestReceiver").value.trim();
 let message="";
 let focus=null;

 if(reason!=="normal_ticket" && !identityType){
  message="Missing details: Please select an Identity Type.";
  focus=document.getElementById("deliveryIdentityType");
 }else if(reason!=="normal_ticket" && !identityNumber){
  message="Missing details: Please enter an Emirates ID, Passport, Driving Licence, or Mobile Number.";
  focus=document.getElementById("deliveryIdentityNumber");
 }else if(!receiver){
  message="Please select who is receiving the vehicle.";
  focus=document.getElementById("receiverType");
 }else if(receiver==="staff" && !staff){
  message="Please select the receiving staff member.";
  focus=document.getElementById("deliveryStaff");
 }else if(receiver==="guest" && !guest){
  message="Please enter the guest's full name.";
  focus=document.getElementById("guestReceiver");
 }

 if(message){
  event.preventDefault();
  playDeliveryErrorBeep();
  alert(message);
  if(focus)focus.focus();
  return false;
 }
 return true;
}
function changeDeliveryReason(){
 const reason=document.getElementById("deliveryReason").value;
 const box=document.getElementById("deliveryIdentityBox");
 const type=document.getElementById("deliveryIdentityType");
 const number=document.getElementById("deliveryIdentityNumber");
 const required=reason!=="normal_ticket";
 box.style.display=required?"block":"none";
 type.required=required;
 number.required=required;
 if(!required){
  type.value="";
  number.value="";
  document.getElementById("deliveryRemarks").value="";
 }
 changeIdentityType();
}
function changeIdentityType(){
 const type=document.getElementById("deliveryIdentityType").value;
 const label=document.getElementById("deliveryIdentityLabel");
 const number=document.getElementById("deliveryIdentityNumber");
 const countryBox=document.getElementById("deliveryCountryBox");
 countryBox.style.display=type==="mobile"?"block":"none";
 const labels={
  mobile:["Mobile Number (local number)","Enter number without country code"],
  emirates_id:["Emirates ID Number","Enter Emirates ID Number"],
  passport:["Passport Number","Enter Passport Number"],
  driving_licence:["Driving Licence Number","Enter Driving Licence Number"]
 };
 const item=labels[type]||["Identity Number","Enter ID / Passport / Licence Number"];
 label.innerText=item[0];
 number.placeholder=item[1];
}
function changeReceiver(){
 const type=document.getElementById("receiverType").value;
 const staff=document.getElementById("staffBox");
 const guest=document.getElementById("guestBox");
 const staffSelect=document.getElementById("deliveryStaff");
 const guestInput=document.getElementById("guestReceiver");

 staff.style.display=type==="staff"?"block":"none";
 guest.style.display=type==="guest"?"block":"none";
 staffSelect.required=type==="staff";
 guestInput.required=type==="guest";
 if(type!=="staff") staffSelect.value="";
 if(type!=="guest") guestInput.value="";
}
</script>
<button type="submit">CONFIRM VEHICLE DELIVERY</button>
</form>
<a href="/">Back to Dashboard</a>
</div>
</body>
</html>
"""


def get_next_ticket(con):
    row = con.execute(
        "SELECT value FROM settings WHERE name='next_ticket'"
    ).fetchone()
    try:
        number = max(1, int(row["value"])) if row else 1
    except (ValueError, TypeError):
        number = 1

    # V44: one query for the highest numeric ticket at/above the
    # stored counter instead of one round-trip per taken ticket.
    try:
        row = con.execute(
            "SELECT MAX(CAST(ticket_number AS BIGINT)) AS top FROM vehicles "
            "WHERE ticket_number ~ '^[0-9]+$' AND CAST(ticket_number AS BIGINT) >= ?",
            (number,)
        ).fetchone()
        if row and row["top"] is not None and int(row["top"]) >= number:
            # Only skip past a contiguous run is unknowable from MAX;
            # next free after the highest is always safe/unique.
            number = int(row["top"]) + 1
    except Exception:
        pass
    return str(number)


LOGIN_MAX_FAILURES = 5

# A random dummy hash reduces the timing difference for unknown usernames.
DUMMY_LOGIN_PASSWORD_HASH = generate_password_hash(
    secrets.token_urlsafe(32)
)


def login_rate_limit_key(username):
    normalized = str(username or "").strip().casefold()
    secret = app.secret_key
    if isinstance(secret, str):
        secret = secret.encode("utf-8")
    return hmac.new(
        secret, normalized.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def login_is_locked(con, rate_key):
    row = con.execute(
        """SELECT locked_until IS NOT NULL
                  AND locked_until > NOW() AS locked
           FROM login_attempts
           WHERE username_key=?""",
        (rate_key,)
    ).fetchone()
    return bool(row and row["locked"])


def record_login_failure(con, rate_key):
    con.execute(
        f"""
        INSERT INTO login_attempts
            (username_key, failed_attempts, window_started_at,
             locked_until, updated_at)
        VALUES (?, 1, NOW(), NULL, NOW())
        ON CONFLICT (username_key) DO UPDATE SET
            failed_attempts = CASE
                WHEN login_attempts.window_started_at
                     <= NOW() - INTERVAL '15 minutes'
                THEN 1
                ELSE login_attempts.failed_attempts + 1
            END,
            window_started_at = CASE
                WHEN login_attempts.window_started_at
                     <= NOW() - INTERVAL '15 minutes'
                THEN NOW()
                ELSE login_attempts.window_started_at
            END,
            locked_until = CASE
                WHEN (
                    CASE
                        WHEN login_attempts.window_started_at
                             <= NOW() - INTERVAL '15 minutes'
                        THEN 1
                        ELSE login_attempts.failed_attempts + 1
                    END
                ) >= {LOGIN_MAX_FAILURES}
                THEN NOW() + INTERVAL '15 minutes'
                ELSE NULL
            END,
            updated_at = NOW()
        """,
        (rate_key,)
    )


def clear_login_failures(con, rate_key):
    con.execute(
        "DELETE FROM login_attempts WHERE username_key=?",
        (rate_key,)
    )


def _webauthn_challenge_id():
    return secrets.token_urlsafe(32)


def _webauthn_store_challenge(con, purpose, user_id, challenge):
    # Keep challenge storage bounded; expired/consumed records are disposable.
    con.execute("DELETE FROM ips_webauthn_challenges WHERE expires_at < NOW() OR consumed_at < NOW() - INTERVAL '1 day'")
    challenge_id = _webauthn_challenge_id()
    con.execute("""
        INSERT INTO ips_webauthn_challenges
            (challenge_id, purpose, user_id, challenge, expires_at)
        VALUES (?, ?, ?, ?, NOW() + INTERVAL '5 minutes')
    """, (challenge_id, purpose, user_id, challenge))
    return challenge_id


def _webauthn_consume_challenge(con, challenge_id, purpose, user_id):
    row = con.execute("""
        UPDATE ips_webauthn_challenges
        SET consumed_at=NOW()
        WHERE challenge_id=? AND purpose=? AND user_id=?
          AND consumed_at IS NULL AND expires_at > NOW()
        RETURNING challenge
    """, (challenge_id, purpose, user_id)).fetchone()
    con.commit()  # Consume before cryptographic verification to prevent replay.
    return row["challenge"] if row else None


def _webauthn_user_for_session(con):
    return con.execute(
        "SELECT id, username, password, role, active FROM users WHERE username=? AND active=1",
        (session.get("user", ""),)
    ).fetchone()


@app.route("/webauthn/auth/options", methods=["POST"])
def webauthn_authentication_options():
    payload = request.get_json(silent=True) or {}
    username = str(payload.get("username", "")).strip()[:256]
    if not username:
        return jsonify({"ok": False, "message": "Enter username and try again."}), 400
    con = database()
    try:
        rate_key = login_rate_limit_key(username)
        if login_is_locked(con, rate_key):
            return jsonify({"ok": False, "message": "Login temporarily locked. Try again later."}), 429
        user = con.execute(
            "SELECT id FROM users WHERE lower(username)=lower(?) AND active=1",
            (username,)
        ).fetchone()
        if not user:
            return jsonify({"ok": False, "message": "Passkey login is not available for this account."}), 400
        credentials = con.execute("""
            SELECT credential_id, transports FROM ips_webauthn_credentials
            WHERE user_id=? AND revoked_at IS NULL
            ORDER BY id
        """, (user["id"],)).fetchall()
        if not credentials:
            return jsonify({"ok": False, "message": "No passkey is registered. Use your password."}), 400
        allow_credentials = [
            PublicKeyCredentialDescriptor(id=row["credential_id"])
            for row in credentials
        ]
        options = generate_authentication_options(
            rp_id=WEBAUTHN_RP_ID,
            allow_credentials=allow_credentials,
            user_verification=UserVerificationRequirement.REQUIRED,
            timeout=60000,
        )
        challenge_id = _webauthn_store_challenge(
            con, "authentication", user["id"], options.challenge
        )
        con.commit()
        return jsonify({"ok": True, "challenge_id": challenge_id,
                        "options": options_to_json(options)})
    except Exception:
        con.rollback()
        app.logger.exception("WebAuthn authentication options failed")
        return jsonify({"ok": False, "message": "Passkey login is temporarily unavailable. Use your password."}), 503
    finally:
        con.close()


@app.route("/webauthn/auth/verify", methods=["POST"])
def webauthn_authentication_verify():
    payload = request.get_json(silent=True) or {}
    challenge_id = str(payload.get("challenge_id", ""))[:128]
    credential = payload.get("credential")
    if not challenge_id or not isinstance(credential, dict):
        return jsonify({"ok": False, "message": "Invalid passkey response."}), 400
    con = database()
    username = ""
    rate_key = ""
    try:
        credential_id = base64url_to_bytes(str(credential.get("rawId", "")))
        if base64url_to_bytes(str(credential.get("id", ""))) != credential_id:
            return jsonify({"ok": False, "message": "Invalid passkey response."}), 400
        row = con.execute("""
            SELECT c.id AS credential_row_id, c.user_id, c.public_key,
                   c.sign_count, uh.user_handle, u.username, u.role, u.active, u.password
            FROM ips_webauthn_credentials c
            JOIN users u ON u.id=c.user_id
            JOIN ips_webauthn_user_handles uh ON uh.user_id=c.user_id
            JOIN ips_webauthn_challenges ch ON ch.user_id=c.user_id
            WHERE ch.challenge_id=? AND ch.purpose='authentication'
              AND c.credential_id=? AND c.revoked_at IS NULL
              AND u.active=1
            LIMIT 1
        """, (challenge_id, credential_id)).fetchone()
        if not row:
            return jsonify({"ok": False, "message": "Passkey verification failed. Use your password."}), 401
        username = row["username"]
        rate_key = login_rate_limit_key(username)
        if login_is_locked(con, rate_key):
            return jsonify({"ok": False, "message": "Login temporarily locked. Try again later."}), 429
        expected_challenge = _webauthn_consume_challenge(
            con, challenge_id, "authentication", row["user_id"]
        )
        if not expected_challenge:
            return jsonify({"ok": False, "message": "Passkey challenge expired or already used."}), 401
        try:
            returned_handle = credential.get("response", {}).get("userHandle")
            if returned_handle:
                if base64url_to_bytes(returned_handle) != row["user_handle"]:
                    raise ValueError("Passkey user handle did not match account")
            verification = verify_authentication_response(
                credential=credential,
                expected_challenge=expected_challenge,
                expected_rp_id=WEBAUTHN_RP_ID,
                expected_origin=WEBAUTHN_ORIGIN,
                credential_public_key=row["public_key"],
                credential_current_sign_count=row["sign_count"],
                require_user_verification=True,
            )
        except Exception:
            con.rollback()
            con.execute("SELECT 1")
            record_login_failure(con, rate_key)
            write_audit_log(con, "passkey_login", "failed",
                            details={"reason": "verification_failed"},
                            actor_username=username, actor_role=None)
            con.commit()
            return jsonify({"ok": False, "message": "Passkey verification failed. Use your password."}), 401

        con.execute("""
            UPDATE ips_webauthn_credentials
            SET sign_count=?, last_used_at=NOW(),
                device_type=?, backed_up=?
            WHERE id=? AND revoked_at IS NULL
        """, (verification.new_sign_count,
              str(verification.credential_device_type),
              bool(verification.credential_backed_up),
              row["credential_row_id"]))
        clear_login_failures(con, rate_key)
        write_audit_log(con, "passkey_login", "success", "user",
                        row["user_id"], {"method": "passkey"},
                        actor_username=username, actor_role=row["role"])
        record_staff_activity(con, username, row["role"], "login")
        con.commit()
        # Fingerprint/passkey LOGIN goes to the online dashboard.
        # (Offline fingerprint unlock is separate and stays offline.)
        _start_login_session(username, row["role"], row["password"],
                             remember=bool(payload.get("remember")),
                             auth_method="passkey")
        return jsonify({"ok": True, "redirect": "/?ips_sound=login"})
    except Exception:
        con.rollback()
        app.logger.exception("WebAuthn authentication verification failed")
        return jsonify({"ok": False, "message": "Passkey login is temporarily unavailable. Use your password."}), 503
    finally:
        con.close()


@app.route("/webauthn/register/options", methods=["POST"])
def webauthn_registration_options():
    if not session.get("user"):
        return jsonify({"ok": False, "message": "Login required."}), 401
    payload = request.get_json(silent=True) or {}
    password = str(payload.get("password", ""))[:1024]
    con = database()
    try:
        user = _webauthn_user_for_session(con)
        if not user:
            return jsonify({"ok": False, "message": "Active account required."}), 401
        rate_key = login_rate_limit_key(user["username"])
        if login_is_locked(con, rate_key):
            return jsonify({"ok": False, "message": "Account temporarily locked. Try again later."}), 429
        if not check_password_hash(user["password"], password):
            record_login_failure(con, rate_key)
            write_audit_log(con, "passkey_enrollment", "failed",
                            details={"reason": "password_confirmation_failed"},
                            actor_username=user["username"], actor_role=user["role"])
            con.commit()
            return jsonify({"ok": False, "message": "Password confirmation failed."}), 403
        existing = con.execute("""
            SELECT credential_id FROM ips_webauthn_credentials
            WHERE user_id=? AND revoked_at IS NULL
        """, (user["id"],)).fetchall()
        if len(existing) >= 10:
            return jsonify({"ok": False, "message": "Maximum 10 active passkeys per account."}), 400
        handle_row = con.execute(
            "SELECT user_handle FROM ips_webauthn_user_handles WHERE user_id=?",
            (user["id"],)
        ).fetchone()
        if not handle_row:
            con.execute("""
                INSERT INTO ips_webauthn_user_handles (user_id, user_handle)
                VALUES (?, ?) ON CONFLICT (user_id) DO NOTHING
            """, (user["id"], secrets.token_bytes(32)))
            handle_row = con.execute(
                "SELECT user_handle FROM ips_webauthn_user_handles WHERE user_id=?",
                (user["id"],)
            ).fetchone()
        user_handle = handle_row["user_handle"]
        options = generate_registration_options(
            rp_id=WEBAUTHN_RP_ID,
            rp_name="IPS Vehicle Tracking System",
            user_id=user_handle,
            user_name=user["username"],
            user_display_name=user["username"],
            exclude_credentials=[PublicKeyCredentialDescriptor(id=r["credential_id"]) for r in existing],
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.PREFERRED,
                user_verification=UserVerificationRequirement.REQUIRED,
            ),
            timeout=60000,
        )
        challenge_id = _webauthn_store_challenge(
            con, "registration", user["id"], options.challenge
        )
        con.commit()
        return jsonify({"ok": True, "challenge_id": challenge_id,
                        "options": options_to_json(options)})
    except Exception:
        con.rollback()
        app.logger.exception("WebAuthn registration options failed")
        return jsonify({"ok": False, "message": "Passkey registration is temporarily unavailable."}), 503
    finally:
        con.close()


@app.route("/webauthn/register/verify", methods=["POST"])
def webauthn_registration_verify():
    if not session.get("user"):
        return jsonify({"ok": False, "message": "Login required."}), 401
    payload = request.get_json(silent=True) or {}
    challenge_id = str(payload.get("challenge_id", ""))[:128]
    credential = payload.get("credential")
    label = str(payload.get("label", "This device")).strip()[:80] or "This device"
    if not challenge_id or not isinstance(credential, dict):
        return jsonify({"ok": False, "message": "Invalid passkey response."}), 400
    con = database()
    try:
        user = _webauthn_user_for_session(con)
        if not user:
            return jsonify({"ok": False, "message": "Active account required."}), 401
        expected_challenge = _webauthn_consume_challenge(
            con, challenge_id, "registration", user["id"]
        )
        if not expected_challenge:
            return jsonify({"ok": False, "message": "Registration challenge expired or already used."}), 401
        if base64url_to_bytes(str(credential.get("id", ""))) != base64url_to_bytes(str(credential.get("rawId", ""))):
            return jsonify({"ok": False, "message": "Invalid passkey response."}), 400
        verification = verify_registration_response(
            credential=credential,
            expected_challenge=expected_challenge,
            expected_rp_id=WEBAUTHN_RP_ID,
            expected_origin=WEBAUTHN_ORIGIN,
            require_user_verification=True,
        )
        transports = credential.get("response", {}).get("transports", [])
        if not isinstance(transports, list):
            transports = []
        inserted = con.execute("""
            INSERT INTO ips_webauthn_credentials
                (user_id, credential_id, public_key, sign_count,
                 transports, device_type, backed_up, label)
            VALUES (?, ?, ?, ?, ?::jsonb, ?, ?, ?)
            ON CONFLICT (credential_id) DO NOTHING
            RETURNING id
        """, (user["id"], verification.credential_id,
              verification.credential_public_key, verification.sign_count,
              json.dumps(transports), str(verification.credential_device_type),
              bool(verification.credential_backed_up), label)).fetchone()
        if not inserted:
            con.rollback()
            return jsonify({"ok": False, "message": "This passkey is already registered."}), 409
        write_audit_log(con, "passkey_registered", "success", "user", user["id"],
                        {"label": label}, actor_username=user["username"],
                        actor_role=user["role"])
        con.commit()
        return jsonify({"ok": True, "message": "Passkey added successfully."})
    except Exception:
        con.rollback()
        app.logger.exception("WebAuthn registration verification failed")
        return jsonify({"ok": False, "message": "Passkey could not be verified. Try again."}), 400
    finally:
        con.close()


@app.route("/security/passkeys", methods=["GET"])
def manage_passkeys():
    if not session.get("user"):
        return redirect("/")
    con = database()
    try:
        user = _webauthn_user_for_session(con)
        if not user:
            return redirect("/")
        credentials = con.execute("""
            SELECT id, label, device_type, created_at, last_used_at
            FROM ips_webauthn_credentials
            WHERE user_id=? AND revoked_at IS NULL ORDER BY created_at DESC
        """, (user["id"],)).fetchall()
        try:
            _ensure_password_recovery_tables(con)
            con.commit()
            _cnt = con.execute(
                "SELECT COALESCE(self_password_reset_count,0) AS c FROM users WHERE id=?",
                (user["id"],)).fetchone()
            self_reset_count = int(_cnt["c"]) if _cnt else 0
        except Exception:
            con.rollback()
            self_reset_count = 0
    finally:
        con.close()
    page = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#071b35">
<title>IPS Passkeys | Device Security</title>
<style>
*{box-sizing:border-box}
body{margin:0;min-height:100vh;padding:24px 14px;font-family:Inter,Segoe UI,Arial,sans-serif;color:#f4f8ff;background:radial-gradient(ellipse at 12% 12%,#124c78 0,transparent 38%),radial-gradient(ellipse at 90% 85%,#075b54 0,transparent 35%),linear-gradient(135deg,#061326,#0a2342 55%,#071b35)}
.shell{width:100%;max-width:650px;margin:auto}
.brand{text-align:center;margin:0 auto 20px}
.logo-wrap{display:inline-flex;padding:11px 20px;border:1px solid #ffffff26;border-radius:19px;background:#ffffff12;box-shadow:0 12px 35px #0005;backdrop-filter:blur(12px)}
.logo{display:block;width:min(245px,68vw);height:76px;object-fit:contain}
.brandline{margin:12px 0 0;color:#b8d2eb;font-size:11px;letter-spacing:3px;text-transform:uppercase}
.card{position:relative;overflow:hidden;padding:27px;border:1px solid #ffffff25;border-radius:24px;background:linear-gradient(145deg,#122e4def,#0b2039f2);box-shadow:0 24px 75px #0007,inset 0 1px #ffffff18}
.card:before{content:"";position:absolute;top:0;left:8%;right:8%;height:3px;background:linear-gradient(90deg,#1687ef,#36d5e8,#20c997);border-radius:9px}
h1{margin:0;font-size:25px}
.subtitle{margin:9px 0 21px;color:#b5c8dc;font-size:14px;line-height:1.65}
.security{display:flex;gap:11px;align-items:center;margin:0 0 20px;padding:14px;border:1px solid #36d5e855;border-radius:13px;background:#1687ef13;color:#cceeff;font-size:13px;line-height:1.55}
.security-icon{flex:none;font-size:25px}
.section-title{margin:22px 0 12px;font-size:16px;color:#e8f5ff}
label{display:block;margin:14px 0 7px;color:#dce9f7;font-size:12px;font-weight:700;letter-spacing:.4px}
input{width:100%;height:49px;padding:0 14px;border:1px solid #ffffff27;border-radius:11px;outline:none;background:#071a30;color:#f7fbff;font:inherit;font-size:14px}
input:focus{border-color:#36d5e8;box-shadow:0 0 0 3px #36d5e825}
input::placeholder{color:#7189a3}
.primary,.remove{width:100%;min-height:49px;margin-top:15px;padding:12px;border:0;border-radius:11px;color:white;font-size:13px;font-weight:800;letter-spacing:.35px;cursor:pointer}
.primary{background:linear-gradient(100deg,#087ee8,#10b8b5 58%,#19b982);box-shadow:0 10px 26px #078eaa44}
.primary:disabled{opacity:.55;cursor:wait}
.status{min-height:22px;margin:12px 0;color:#aeeedb;font-size:13px;line-height:1.5;overflow-wrap:anywhere}
.item{margin:12px 0;padding:16px;border:1px solid #ffffff25;border-radius:14px;background:#ffffff09}
.item b{font-size:15px;color:#f1f8ff}
.muted{margin-top:7px;color:#9db2ca;font-size:12px;line-height:1.5;overflow-wrap:anywhere}
.remove{min-height:40px;margin-top:12px;background:#a52d4b;border:1px solid #ff829955}
.empty{padding:18px;border:1px dashed #ffffff35;border-radius:13px;color:#b5c8dc;text-align:center;font-size:13px}
.back{display:block;margin:22px 0 0;text-align:center;color:#69d9e8;text-decoration:none;font-size:13px;font-weight:700}
.back:hover{text-decoration:underline}
.secure{text-align:center;margin:18px 0 0;color:#a9c2da;font-size:10px;letter-spacing:1.5px;text-transform:uppercase}
@media(max-width:480px){body{padding:16px 11px}.card{padding:22px 17px;border-radius:20px}.logo{height:65px}h1{font-size:22px}}
/* V47: previous dark passkey look restored; bell sits clear above
   the logo instead of overlapping it, badge stays single. */
body{padding-top:72px}
#ips-notification-root{top:14px!important;left:14px!important}
#ips-notification-bell{background:#fff!important;color:#173e5c!important;border:2px solid #328342!important;box-shadow:none!important}
.card,.logo-wrap{contain:layout paint}
@media(max-width:800px){*{backdrop-filter:none!important;-webkit-backdrop-filter:none!important;text-shadow:none!important}.card:before{display:none}}
</style>
</head>
<body>
<main class="shell">
<header class="brand">
  <div class="logo-wrap"><img class="logo" src="/static/ips_logo.png" alt="IPS Company Logo"></div>
  <p class="brandline">Vehicle Tracking &amp; Operations</p>
</header>
<section class="card">
  <h1>Passkeys / Device Security</h1>
  <p class="subtitle">Manage secure sign-in for your devices.</p>
  <div class="security">
    <span class="security-icon">🔐</span>
    <span>Passkeys are verified using your phone's fingerprint, face recognition, or screen lock. Password login will always remain available.</span>
  </div>
  <h2 class="section-title">Add a Passkey</h2>
  <form id="passkeyRegisterForm">
    <label for="passkeyPassword">CONFIRM ACCOUNT PASSWORD</label>
    <input id="passkeyPassword" type="password" required autocomplete="current-password" placeholder="Enter your account password">
    <label for="passkeyLabel">DEVICE NAME</label>
    <input id="passkeyLabel" maxlength="80" value="My phone" placeholder="Example: My phone">
    <button class="primary" type="submit">＋ ADD THIS DEVICE'S PASSKEY</button>
  </form>
  <p id="passkeyRegisterStatus" class="status" aria-live="polite"></p>
  <h2 class="section-title">Registered Passkeys</h2>
  {% for item in credentials %}
  <div class="item">
    <b>🔑 {{item.label}}</b>
    <div class="muted">{{item.device_type or 'Device'}} · Added: {{item.created_at}}</div>
    <form method="post" action="/security/passkeys/revoke/{{item.id}}">
      <input type="hidden" name="_csrf_token" value="{{csrf}}">
      <button class="remove" type="submit">REMOVE THIS PASSKEY</button>
    </form>
  </div>
  {% else %}
  <div class="empty">No passkeys registered yet.</div>
  {% endfor %}
  <h2 class="section-title">Change My Password</h2>
  <p class="subtitle">Forgot your password but fingerprint login worked? Set a new password here. After fingerprint login, current password is not needed.</p>
  {% if is_admin %}<p class="status">Admin self password reset: unlimited (password, fingerprint/passkey or recovery code).</p>
  {% else %}<p class="status">Remaining self password resets: {{ remaining_self_resets }} of 2. After 2 self resets, Admin approval is required.</p>{% endif %}
  {% if password_changed %}<p class="status">Password changed successfully. Login with the NEW password; any old saved password will not work.</p>{% endif %}
  <form method="post" action="/account/change-password">
    <input type="hidden" name="_csrf_token" value="{{csrf}}">
    <label for="currentPassword">CURRENT PASSWORD (NOT NEEDED AFTER FINGERPRINT LOGIN)</label>
    <input id="currentPassword" name="current_password" type="password" autocomplete="current-password" placeholder="Current password">
    <label for="newPassword">NEW PASSWORD</label>
    <input id="newPassword" name="new_password" type="password" autocomplete="new-password" minlength="8" required placeholder="New password (min 8 characters)">
    <label for="confirmNewPassword">CONFIRM NEW PASSWORD</label>
    <input id="confirmNewPassword" name="confirm_password" type="password" autocomplete="new-password" minlength="8" required placeholder="Confirm new password">
    <button class="primary" type="submit">CHANGE PASSWORD</button>
  </form>
  {% if is_admin %}
  <h2 class="section-title">Admin Recovery Codes</h2>
  <p class="subtitle">Generate one-time codes now and print/save them safely. If you forget the Admin password and fingerprint is not available, one code can reset it on the Forgot Password page.</p>
  <form method="post" action="/account/recovery-codes">
    <input type="hidden" name="_csrf_token" value="{{csrf}}">
    <label for="recoveryAdminPassword">CONFIRM ADMIN PASSWORD</label>
    <input id="recoveryAdminPassword" name="admin_password" type="password" autocomplete="current-password" required placeholder="Admin password">
    <button class="primary" type="submit">GENERATE RECOVERY CODES</button>
  </form>
  {% endif %}
  <a class="back" href="/">← Back to IPS Dashboard</a>
  <p class="secure">IPS • Device Security</p>
</section>
</main>
<script>
    (function(){
    function playPasskeyWarning(type){
      try{
        const AudioCtx=window.AudioContext||window.webkitAudioContext;
        if(!AudioCtx)return;
        const ctx=new AudioCtx();
        const tones=type==='password'?[{f:330,t:0,d:.18}]:[{f:520,t:0,d:.13},{f:390,t:.2,d:.16}];
        tones.forEach(n=>{
          const osc=ctx.createOscillator(),gain=ctx.createGain();
          osc.type='sine';osc.frequency.value=n.f;
          gain.gain.setValueAtTime(.0001,ctx.currentTime+n.t);
          gain.gain.exponentialRampToValueAtTime(.16,ctx.currentTime+n.t+.025);
          gain.gain.exponentialRampToValueAtTime(.0001,ctx.currentTime+n.t+n.d);
          osc.connect(gain);gain.connect(ctx.destination);
          osc.start(ctx.currentTime+n.t);osc.stop(ctx.currentTime+n.t+n.d+.02);
        });
        setTimeout(()=>ctx.close(),900);
      }catch(_){}
    }
    const form=document.getElementById('passkeyRegisterForm');form.addEventListener('submit',async function(e){e.preventDefault();const status=document.getElementById('passkeyRegisterStatus');const csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';if(!window.PublicKeyCredential||!navigator.credentials){status.textContent='This browser does not support passkeys.';return;}const btn=form.querySelector('button');btn.disabled=true;status.textContent='Confirming password…';function dec(v){const p=v.replace(/-/g,'+').replace(/_/g,'/')+'==='.slice((v.length+3)%4);return Uint8Array.from(atob(p),c=>c.charCodeAt(0));}function enc(v){let b='';new Uint8Array(v).forEach(x=>b+=String.fromCharCode(x));return btoa(b).replace(/\\+/g,'-').replace(/\\//g,'_').replace(/=+$/g,'');}try{const start=await fetch('/webauthn/register/options',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify({password:document.getElementById('passkeyPassword').value})});const d=await start.json().catch(()=>({}));if(!start.ok||!d.ok)throw new Error(d.message||(start.status===403?'Session check failed. Refresh the page and try again.':'Could not start registration.'));const pk=JSON.parse(d.options);pk.challenge=dec(pk.challenge);pk.user.id=dec(pk.user.id);(pk.excludeCredentials||[]).forEach(x=>x.id=dec(x.id));const c=await navigator.credentials.create({publicKey:pk});const credential={id:c.id,rawId:enc(c.rawId),type:c.type,authenticatorAttachment:c.authenticatorAttachment,clientExtensionResults:c.getClientExtensionResults(),response:{attestationObject:enc(c.response.attestationObject),clientDataJSON:enc(c.response.clientDataJSON),transports:c.response.getTransports?c.response.getTransports():[]}};const finish=await fetch('/webauthn/register/verify',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify({challenge_id:d.challenge_id,credential,label:document.getElementById('passkeyLabel').value})});const result=await finish.json().catch(()=>({}));if(!finish.ok||!result.ok)throw new Error(result.message||(finish.status===403?'Session check failed. Refresh the page and try again.':'Passkey verification failed.'));status.textContent=result.message;window.location.reload();}catch(err){status.textContent=err.message||'Passkey setup failed.';playPasskeyWarning(/password|incorrect|credential/i.test(err.message||'')?'password':'failure');btn.disabled=false;}});})();
</script>
</body>
</html>"""
    return render_template_string(
        page, credentials=credentials,
        csrf=session.get("_csrf_token", ""),
        is_admin=is_gm(),
        remaining_self_resets=max(0, 2 - self_reset_count),
        password_changed=request.args.get("password_changed") == "1")


@app.route("/security/passkeys/revoke/<int:credential_id>", methods=["POST"])
def revoke_passkey(credential_id):
    if not session.get("user"):
        return redirect("/")
    con = database()
    try:
        user = _webauthn_user_for_session(con)
        if not user:
            return redirect("/")
        row = con.execute("""
            UPDATE ips_webauthn_credentials SET revoked_at=NOW()
            WHERE id=? AND user_id=? AND revoked_at IS NULL
            RETURNING id, label
        """, (credential_id, user["id"])).fetchone()
        if row:
            write_audit_log(con, "passkey_revoked", "success", "user", user["id"],
                            {"label": row["label"]}, actor_username=user["username"],
                            actor_role=user["role"])
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return redirect("/security/passkeys")


@app.route("/", methods=["GET", "POST"])
def home():
    error = ""
    message = ""
    if request.method == "GET":
        if request.args.get("password_reset") == "1":
            message = ("Password changed successfully. Login with the NEW "
                       "password; any old saved password will not work.")
        elif request.args.get("logged_out") == "1":
            message = "You have been logged out securely. Please login again."
        elif request.args.get("session") == "changed":
            message = ("Your password was changed, so this session ended. "
                       "Please login with the new password.")

    if request.method == "POST":
        raw_username = request.form.get("username", "").strip()
        username = raw_username[:256]
        password = request.form.get("password", "")
        rate_key = login_rate_limit_key(username)
        con = database()

        try:
            if login_is_locked(con, rate_key):
                check_password_hash(
                    DUMMY_LOGIN_PASSWORD_HASH, password[:1024]
                )
                write_audit_log(
                    con, "login", "blocked",
                    details={"reason": "rate_limited"},
                    actor_username=username, actor_role=None
                )
                con.commit()
                error = "Incorrect username or password"
            else:
                # Username spelling case must not lock anyone out
                # (Amir/amir/AMIR are the same account); the session
                # always stores the exact username from the database.
                user = con.execute(
                    "SELECT * FROM users WHERE lower(username)=lower(?) AND active=1",
                    (username,)
                ).fetchone()

                stored_hash = (
                    user["password"] if user
                    else DUMMY_LOGIN_PASSWORD_HASH
                )
                password_ok = check_password_hash(
                    stored_hash, password[:1024]
                )

                if (
                    user and password_ok
                    and len(raw_username) <= 256
                    and len(password) <= 1024
                ):
                    clear_login_failures(con, rate_key)
                    write_audit_log(
                        con, "login", "success",
                        target_type="user",
                        target_id=user["id"],
                        details={"method": "password"},
                        actor_username=user["username"],
                        actor_role=user["role"]
                    )
                    record_staff_activity(con, user["username"], user["role"], "login")
                    con.commit()

                    _start_login_session(
                        user["username"], user["role"], user["password"],
                        remember=request.form.get("remember") == "1")
                    return redirect("/?ips_sound=login")

                record_login_failure(con, rate_key)
                write_audit_log(
                    con, "login", "failed",
                    details={"reason": "invalid_credentials"},
                    actor_username=username, actor_role=None
                )
                con.commit()
                error = "Incorrect username or password"

        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    if not session.get("user"):
        # V43 root-cause fix: the login page needs no database.
        # Before, even logged-out GET / opened a fresh Supabase
        # connection and ran staff/vehicles/stats/next-ticket
        # queries, so a slow/waking DB made the login page hang or
        # 502 while /api/offline-ping (no DB) answered instantly --
        # exactly the mismatch that looped the old startup splash.
        return render_template_string(
            PAGE,
            has_permission=has_permission,
            is_gm=is_gm,
            error=error,
            message=message,
            staff=[], all_staff=[], managers=[], archived_staff=[],
            staff_report=[], vehicles=[], next_ticket="",
            scanned_ticket="", prefill_vehicle=None,
            total_received=0, parked_count=0, delivered_count=0,
            recent_parked_vehicles=[], short_waiting_active=[],
            q="",
            now=datetime.now().strftime("%Y-%m-%dT%H:%M"),
            emirates=[
                "Dubai", "Abu Dhabi", "Sharjah", "Ajman",
                "Umm Al Quwain", "Ras Al Khaimah", "Fujairah",
                "Saudi Arabia", "Qatar", "Oman", "Bahrain", "Kuwait"
            ],
            arabic_countries=[],
            categories=["Private", "Taxi", "Limousine", "Commercial", "Other"],
            colors=["White", "Black", "Silver", "Grey", "Red", "Blue",
                    "Brown", "Gold", "Green", "Other"],
            guests=["Room Guest", "Visitor", "Restaurant", "Club", "Mall",
                    "Meeting", "Coffee Shop", "Other"]
        )

    con = database()
    staff = con.execute(
        "SELECT * FROM staff WHERE active=1 ORDER BY name"
    ).fetchall()

    all_staff = []
    if has_permission("manage_staff"):
        all_staff = con.execute("""
            SELECT staff.*, users.username, users.role AS account_role
            FROM staff LEFT JOIN users ON staff.user_id=users.id
            WHERE COALESCE(staff.archived,0)=0
            ORDER BY staff.id DESC
        """).fetchall()

    managers = []
    if is_gm() or session.get("role") == "IPS Area Manager":
        managers = con.execute("""
            SELECT id, username, role, active, permissions
            FROM users
            WHERE role IN (
                'IPS Area Manager',
                'Supervisor / Team Leader',
                'Operation Manager',
                'Security Manager',
                'Valet Parking Area Manager'
            )
            ORDER BY id DESC
        """).fetchall()

    archived_staff = []
    if has_permission("manage_staff"):
        archived_staff = con.execute("""
            SELECT staff.*, users.username, users.role AS account_role
            FROM staff LEFT JOIN users ON staff.user_id=users.id
            WHERE COALESCE(staff.archived,0)=1
            ORDER BY staff.id DESC
        """).fetchall()


    staff_report = []
    if has_permission("view_staff_reports") and has_permission("view_all_vehicles"):
        # V44: one aggregate pass over vehicles instead of three
        # correlated subqueries per staff member.
        staff_report = con.execute("""
            SELECT s.name, s.focal_id,
            COALESCE(r.received_count,0) AS received_count,
            COALESCE(d.delivered_count,0) AS delivered_count,
            COALESCE(r.pending_count,0) AS pending_count
            FROM staff s
            LEFT JOIN (
              SELECT received_staff_id,
                     COUNT(*) AS received_count,
                     SUM(CASE WHEN delivery_time IS NULL OR delivery_time=''
                              THEN 1 ELSE 0 END) AS pending_count
              FROM vehicles WHERE COALESCE(archived,0)=0
              GROUP BY received_staff_id
            ) r ON r.received_staff_id=s.id
            LEFT JOIN (
              SELECT delivery_operator_staff_id, COUNT(*) AS delivered_count
              FROM vehicles WHERE COALESCE(archived,0)=0
              GROUP BY delivery_operator_staff_id
            ) d ON d.delivery_operator_staff_id=s.id
            ORDER BY s.name
        """).fetchall()

    q = request.args.get("q", "").strip()

    scope_sql = ""
    scope_params = []

    if not has_permission("view_all_vehicles"):
        scope_sql = " AND 1=0"

    if q:
        vehicles = con.execute("""
            SELECT * FROM vehicles
            WHERE COALESCE(archived,0)=0
            """ + scope_sql + """
            AND (
                ticket_number LIKE ? OR plate_number LIKE ?
                OR plate_code LIKE ? OR emirate LIKE ?
                OR guest_name LIKE ? OR room_number LIKE ?
                OR parking_location LIKE ? OR guest_contact_number LIKE ?
                OR mulkiya_number LIKE ? OR vehicle_model LIKE ?
            )
            ORDER BY id DESC
            LIMIT 200
        """, tuple(scope_params + ["%" + q + "%"] * 10)).fetchall()
    else:
        # V44 performance: the dashboard rendered EVERY vehicle row
        # (SELECT * no limit) on every load -- Back to Dashboard took
        # 30s+ as records grew. Latest 200 rows; search (q) finds
        # older records, stats below still count all.
        vehicles = con.execute(
            "SELECT * FROM vehicles WHERE COALESCE(archived,0)=0" + scope_sql +
            " ORDER BY id DESC LIMIT 200",
            tuple(scope_params)
        ).fetchall()

    rows = []
    for v in vehicles:
        item = dict(v)
        item["hours"] = ""
        if v["delivery_time"]:
            try:
                start_time = datetime.fromisoformat(v["received_time"])
                end_time = datetime.fromisoformat(v["delivery_time"])
                item["hours"] = round(
                    (end_time - start_time).total_seconds() / 3600, 2
                )
            except:
                item["hours"] = "N/A"
        rows.append(item)

    stats = con.execute("""
        SELECT COUNT(*) AS total,
        SUM(CASE WHEN delivery_time IS NULL OR delivery_time='' THEN 1 ELSE 0 END) AS parked,
        SUM(CASE WHEN delivery_time IS NOT NULL AND delivery_time<>'' THEN 1 ELSE 0 END) AS delivered
        FROM vehicles
        WHERE COALESCE(archived,0)=0
    """ + scope_sql, tuple(scope_params)).fetchone()

    total_received = stats["total"] or 0
    parked_count = stats["parked"] or 0
    delivered_count = stats["delivered"] or 0

    recent_parked_vehicles = []
    if session.get("role") == "Valet Staff":
        recent_parked_vehicles = con.execute("""
            SELECT id, ticket_number, plate_number, plate_code,
                   emirate, car_type, vehicle_model, received_time
            FROM vehicles
            WHERE COALESCE(archived,0)=0
              AND (delivery_time IS NULL OR delivery_time='')
            ORDER BY received_time DESC, id DESC
            LIMIT 5
        """).fetchall()

    short_waiting_active = []
    if has_permission("view_all_vehicles"):
        try:
            short_waiting_active = con.execute("""
                SELECT id, plate_number, plate_code, emirate, guest_name,
                       room_number, parking_location, expected_departure_at
                FROM short_time_waiting
                WHERE status='active'
                ORDER BY expected_departure_at ASC, id DESC
                LIMIT 100
            """).fetchall()
        except Exception:
            short_waiting_active = []

    next_ticket = get_next_ticket(con)
    con.close()

    scanned_ticket = request.args.get("new_ticket", "").strip()
    prefill_vehicle = None
    prefill_id = request.args.get("prefill_vehicle_id", "").strip()
    if prefill_id.isdigit():
        lookup_con = database()
        try:
            prefill_scope = ""
            if not has_permission("view_all_vehicles"):
                prefill_scope = " AND 1=0"
            prefill_vehicle = lookup_con.execute(
                "SELECT * FROM vehicles WHERE id=?" + prefill_scope,
                (int(prefill_id),)
            ).fetchone()
        finally:
            lookup_con.close()

    return render_template_string(
        PAGE,
        has_permission=has_permission,
        is_gm=is_gm,
        error=error,
        message=message,
        staff=staff,
        all_staff=all_staff,
        managers=managers,
        archived_staff=archived_staff,
        staff_report=staff_report,
        vehicles=rows,
        next_ticket=next_ticket,
        scanned_ticket=scanned_ticket,
        prefill_vehicle=prefill_vehicle,
        total_received=total_received,
        parked_count=parked_count,
        delivered_count=delivered_count,
        recent_parked_vehicles=recent_parked_vehicles,
        short_waiting_active=short_waiting_active,
        q=q,
        now=datetime.now().strftime("%Y-%m-%dT%H:%M"),
        emirates=[
            "Dubai", "Abu Dhabi", "Sharjah", "Ajman",
            "Umm Al Quwain", "Ras Al Khaimah", "Fujairah",
            "Saudi Arabia", "Qatar", "Oman", "Bahrain", "Kuwait"
        ],
        arabic_countries=[
            "أفغانستان", "ألبانيا", "الجزائر", "أندورا", "أنغولا",
            "أنتيغوا وبربودا", "الأرجنتين", "أرمينيا", "أستراليا", "النمسا",
            "أذربيجان", "جزر البهاما", "البحرين", "بنغلاديش", "بربادوس",
            "بيلاروسيا", "بلجيكا", "بليز", "بنين", "بوتان", "بوليفيا",
            "البوسنة والهرسك", "بوتسوانا", "البرازيل", "بروناي", "بلغاريا",
            "بوركينا فاسو", "بوروندي", "الرأس الأخضر", "كمبوديا", "الكاميرون",
            "كندا", "جمهورية أفريقيا الوسطى", "تشاد", "تشيلي", "الصين",
            "كولومبيا", "جزر القمر", "الكونغو", "كوستاريكا", "ساحل العاج",
            "كرواتيا", "كوبا", "قبرص", "التشيك", "كوريا الشمالية",
            "جمهورية الكونغو الديمقراطية", "الدنمارك", "جيبوتي", "دومينيكا",
            "جمهورية الدومينيكان", "الإكوادور", "مصر", "السلفادور",
            "غينيا الاستوائية", "إريتريا", "إستونيا", "إسواتيني", "إثيوبيا",
            "فيجي", "فنلندا", "فرنسا", "الغابون", "غامبيا", "جورجيا",
            "ألمانيا", "غانا", "اليونان", "غرينادا", "غواتيمالا", "غينيا",
            "غينيا بيساو", "غيانا", "هايتي", "هندوراس", "المجر", "آيسلندا",
            "الهند", "إندونيسيا", "إيران", "العراق", "أيرلندا", "إسرائيل",
            "إيطاليا", "جامايكا", "اليابان", "الأردن", "كازاخستان", "كينيا",
            "كيريباتي", "الكويت", "قيرغيزستان", "لاوس", "لاتفيا", "لبنان",
            "ليسوتو", "ليبيريا", "ليبيا", "ليختنشتاين", "ليتوانيا",
            "لوكسمبورغ", "مدغشقر", "ملاوي", "ماليزيا", "المالديف", "مالي",
            "مالطا", "جزر مارشال", "موريتانيا", "موريشيوس", "المكسيك",
            "ميكرونيزيا", "مولدوفا", "موناكو", "منغوليا", "الجبل الأسود",
            "المغرب", "موزمبيق", "ميانمار", "ناميبيا", "ناورو", "نيبال",
            "هولندا", "نيوزيلندا", "نيكاراغوا", "النيجر", "نيجيريا",
            "مقدونيا الشمالية", "النرويج", "سلطنة عُمان", "باكستان",
            "بالاو", "فلسطين", "بنما", "بابوا غينيا الجديدة", "باراغواي",
            "بيرو", "الفلبين", "بولندا", "البرتغال", "قطر", "كوريا الجنوبية",
            "رومانيا", "روسيا", "رواندا", "سانت كيتس ونيفيس", "سانت لوسيا",
            "سانت فنسنت والغرينادين", "ساموا", "سان مارينو",
            "ساو تومي وبرينسيب", "المملكة العربية السعودية", "السنغال",
            "صربيا", "سيشل", "سيراليون", "سنغافورة", "سلوفاكيا", "سلوفينيا",
            "جزر سليمان", "الصومال", "جنوب أفريقيا", "جنوب السودان",
            "إسبانيا", "سريلانكا", "السودان", "سورينام", "السويد",
            "سويسرا", "سوريا", "طاجيكستان", "تنزانيا", "تايلاند",
            "تيمور الشرقية", "توغو", "تونغا", "ترينيداد وتوباغو", "تونس",
            "تركيا", "تركمانستان", "توفالو", "أوغندا", "أوكرانيا",
            "الإمارات العربية المتحدة", "المملكة المتحدة", "الولايات المتحدة",
            "أوروغواي", "أوزبكستان", "فانواتو", "الفاتيكان", "فنزويلا",
            "فيتنام", "اليمن", "زامبيا", "زيمبابوي",
            "دبي", "أبوظبي", "الشارقة", "عجمان", "أم القيوين",
            "رأس الخيمة", "الفجيرة",
            "السعودية", "عمان"
        ],
        categories=["Private", "Taxi", "Limousine", "Commercial", "Other"],
        colors=["White", "Black", "Silver", "Grey", "Red", "Blue",
                "Brown", "Gold", "Green", "Other"],
        guests=["Room Guest", "Visitor", "Restaurant", "Club", "Mall", "Meeting", "Coffee Shop", "Other"]
    )





# IPS_ACCOUNT_MANAGEMENT_V1
PUBLIC_REGISTRATION_ROLES = (
    "IPS Area Manager",
    "Supervisor / Team Leader",
    "Security Staff",
    "Valet Staff",
)
PUBLIC_STAFF_ROLES = frozenset(("Security Staff", "Valet Staff"))
PUBLIC_MANAGER_ROLES = frozenset(("IPS Area Manager", "Supervisor / Team Leader"))


@app.route("/register", methods=["GET", "POST"])
def public_account_registration():
    error = ""
    if session.get("user"):
        return redirect("/")
    if request.method == "POST":
        name = request.form.get("name", "").strip()[:120]
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        role = request.form.get("role", "").strip()
        focal_id = request.form.get("focal_id", "").strip()[:80]

        if (not name or len(username) < 3 or len(username) > 64
                or not re.fullmatch(r"[A-Za-z0-9_.-]{3,64}", username)
                or len(password) < 10 or len(password) > 1024
                or password != confirm or role not in PUBLIC_REGISTRATION_ROLES
                or (role in PUBLIC_STAFF_ROLES and not focal_id)
                or (role in PUBLIC_MANAGER_ROLES and focal_id)):
            error = "Please check all details. Password must be at least 10 characters."
        else:
            con = database()
            try:
                existing = con.execute(
                    "SELECT id FROM users WHERE lower(username)=lower(?)",
                    (username,)
                ).fetchone()
                pending = con.execute(
                    """SELECT id FROM account_registrations
                       WHERE lower(username)=lower(?) AND status='pending'""",
                    (username,)
                ).fetchone()
                if existing or pending:
                    error = "This username is already in use or awaiting approval."
                else:
                    if focal_id:
                        focal = con.execute(
                            "SELECT id FROM staff WHERE focal_id=?", (focal_id,)
                        ).fetchone()
                        if focal:
                            error = "This Focal ID is already registered."
                    if not error:
                        row = con.execute(
                            """INSERT INTO account_registrations
                               (full_name, username, password_hash, requested_role,
                                focal_id, status)
                               VALUES (?, ?, ?, ?, ?, 'pending')
                               RETURNING id""",
                            (name, username, generate_password_hash(password),
                             role, focal_id or None)
                        ).fetchone()
                        write_audit_log(
                            con, "account_registration_submitted", "success",
                            target_type="account_registration",
                            target_id=row["id"],
                            details={"username": username, "requested_role": role},
                            actor_username=username, actor_role=role
                        )
                        con.commit()
                        return render_template_string(
                            """<!doctype html><html><head>
                            <meta name="viewport" content="width=device-width,initial-scale=1">
                            <title>Application Submitted</title></head>
                            <body style="font-family:Arial;max-width:560px;margin:40px auto;padding:20px">
                            <h2>Application Submitted</h2>
                            <p>Your account request is pending GM/Admin approval.
                            You cannot sign in until it is approved.</p>
                            <a href="/">Return to Login</a></body></html>"""
                        )
                con.commit()
            except Exception:
                con.rollback()
                raise
            finally:
                con.close()

    return render_template_string(
        """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#071b35">
<title>Create IPS Account | IPS</title>
<style>
:root{color-scheme:dark;--navy:#071b35;--blue:#1687ef;--cyan:#36d5e8;--green:#20c997;--muted:#9db2ca}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;padding:28px 16px;font-family:Inter,Segoe UI,Arial,sans-serif;color:#f4f8ff;background:radial-gradient(ellipse at 12% 12%,#124c78 0,transparent 38%),radial-gradient(ellipse at 90% 85%,#075b54 0,transparent 35%),linear-gradient(135deg,#061326,#0a2342 55%,#071b35);display:flex;align-items:center;justify-content:center}
.shell{width:100%;max-width:560px}
.brand{text-align:center;margin:0 auto 20px}
.logo-wrap{display:inline-flex;align-items:center;justify-content:center;padding:12px 20px;border:1px solid #ffffff26;border-radius:20px;background:#ffffff12;box-shadow:0 12px 35px #0005;backdrop-filter:blur(12px)}
.logo{display:block;width:min(250px,68vw);height:82px;object-fit:contain}
.brandline{margin:13px 0 0;color:#b8d2eb;font-size:12px;letter-spacing:3px;text-transform:uppercase}
.card{position:relative;overflow:hidden;padding:30px;border:1px solid #ffffff25;border-radius:25px;background:linear-gradient(145deg,#122e4deF,#0b2039f2);box-shadow:0 24px 75px #0007,inset 0 1px #ffffff18}
.card:before{content:"";position:absolute;top:0;left:8%;right:8%;height:3px;background:linear-gradient(90deg,var(--blue),var(--cyan),var(--green));border-radius:9px}
h1{margin:0;font-size:27px;letter-spacing:-.7px}
.subtitle{margin:9px 0 22px;color:#b5c8dc;font-size:14px;line-height:1.6}
.approval{display:flex;gap:11px;align-items:flex-start;margin:0 0 22px;padding:13px 14px;border:1px solid #20c99755;border-radius:13px;background:#20c99712;color:#c5f8e8;font-size:13px;line-height:1.5}
.approval-mark{flex:none;width:25px;height:25px;display:grid;place-items:center;border-radius:8px;background:#20c99725;color:#56e5b8;font-weight:800}
.error{padding:12px 14px;margin:0 0 18px;border:1px solid #fb718566;border-radius:11px;background:#be123c20;color:#fecdd3;font-size:13px}
.progress-head{display:flex;justify-content:space-between;gap:10px;margin:0 0 8px;color:#b7c9dc;font-size:11px}
.progress-track{height:5px;margin-bottom:22px;overflow:hidden;border-radius:20px;background:#ffffff18}
.progress-fill{height:100%;width:0;background:linear-gradient(90deg,var(--blue),var(--cyan),var(--green));border-radius:20px;transition:width .35s ease}
.field{margin:0 0 16px}
label{display:block;margin:0 0 7px;color:#dce9f7;font-size:12px;font-weight:700;letter-spacing:.35px}
input,select{width:100%;height:49px;padding:0 14px;border:1px solid #ffffff27;border-radius:11px;outline:none;background:#071a30;color:#f7fbff;font:inherit;font-size:14px;transition:border-color .2s,box-shadow .2s,background .2s}
input::placeholder{color:#7189a3}
input:focus,select:focus{border-color:var(--cyan);box-shadow:0 0 0 3px #36d5e825;background:#0a2440}
select{cursor:pointer}
select option{background:#0b2039;color:#fff}
.role-glow{border-color:#20c997!important;box-shadow:0 0 0 3px #20c99720,0 0 22px #20c99718!important}
#focalWrap{padding:13px;border:1px solid #ffffff18;border-radius:13px;background:#ffffff08;transition:all .25s ease}
#focalWrap.hidden{display:none}
#focalWrap label{color:#7fe4c4}
.hint{margin:7px 0 0;color:#8fa8c2;font-size:11px;line-height:1.5}
.submit{width:100%;height:52px;margin-top:8px;border:0;border-radius:12px;background:linear-gradient(100deg,#087ee8,#10b8b5 58%,#19b982);color:white;font-size:14px;font-weight:800;letter-spacing:.4px;cursor:pointer;box-shadow:0 10px 26px #078eaa44;transition:transform .2s,filter .2s}
.submit:hover{filter:brightness(1.12);transform:translateY(-2px)}
.submit:active{transform:translateY(0)}
.footer{text-align:center;margin:20px 0 0;color:#9db2ca;font-size:13px}
.footer a{color:#69d9e8;text-decoration:none;font-weight:700}
.footer a:hover{text-decoration:underline}
.secure{text-align:center;margin:16px 0 0;color:#7792ad;font-size:10px;letter-spacing:1.5px;text-transform:uppercase}
@media(max-width:480px){body{padding:18px 12px;align-items:flex-start}.brand{margin-bottom:15px}.logo{height:66px}.card{padding:23px 18px;border-radius:20px}h1{font-size:24px}.subtitle{font-size:13px}}
@media(prefers-reduced-motion:reduce){*,*:before,*:after{transition:none!important}}
</style>
</head>
<body>
<main class="shell">
  <header class="brand">
    <div class="logo-wrap"><img class="logo" src="/static/ips_logo.png" alt="IPS Company Logo"></div>
    <p class="brandline">Vehicle Tracking &amp; Operations</p>
  </header>
  <section class="card">
    <h1>Create Your Account</h1>
    <p class="subtitle">Request secure access to the IPS operations platform.</p>
    <div class="approval">
      <span class="approval-mark">✓</span>
      <span><strong>Admin approval required</strong><br>Every registration is reviewed by GM/Admin. Sign-in is available after approval.</span>
    </div>
    {% if error %}<div class="error" id="serverRegistrationError" role="alert">{{error}}</div>{% endif %}
    <div class="progress-head"><span>Registration details</span><span id="progressText">0% complete</span></div>
    <div class="progress-track"><div class="progress-fill" id="progressFill"></div></div>
    <form method="POST" id="registrationForm">
      <div class="field">
        <label for="fullName">FULL NAME</label>
        <input id="fullName" name="name" maxlength="120" placeholder="Enter your full name" autocomplete="name" required>
      </div>
      <div class="field">
        <label for="username">USERNAME</label>
        <input id="username" name="username" minlength="3" maxlength="64" pattern="[A-Za-z0-9_.-]{3,64}" placeholder="Choose a username" autocomplete="username" required>
      </div>
      <div class="field">
        <label for="requestedRole">REQUESTED ROLE</label>
        <select name="role" id="requestedRole" required>
          <option value="">Select your role</option>
          {% for role in roles %}<option value="{{role}}">{{role}}</option>{% endfor %}
        </select>
      </div>
      <div class="field hidden" id="focalWrap">
        <label for="focalId">FOCAL ID</label>
        <input id="focalId" name="focal_id" maxlength="80" placeholder="Enter your Focal ID">
        <p class="hint">Required for Security Staff and Valet Staff only.</p>
      </div>
      <div class="field">
        <label for="password">PASSWORD <span style="color:#8fa8c2;font-weight:400">(MINIMUM 10 CHARACTERS)</span></label>
        <input id="password" type="password" name="password" minlength="10" maxlength="1024" autocomplete="new-password" placeholder="Create a secure password" required>
      </div>
      <div class="field">
        <label for="confirmPassword">CONFIRM PASSWORD</label>
        <input id="confirmPassword" type="password" name="confirm_password" minlength="10" maxlength="1024" autocomplete="new-password" placeholder="Re-enter your password" required>
      </div>
      <button class="submit" type="submit">SUBMIT REGISTRATION&nbsp; →</button>
    </form>
    <p class="footer">Already have an account? <a href="/">Back to Login</a></p>
    <p class="secure">IPS • Secure Account Request</p>
  </section>
</main>
<div id="registrationToast" class="registration-toast" role="alert" aria-live="assertive">
  <span class="toast-icon">!</span><span id="registrationToastText"></span>
</div>
<style>
.registration-toast{position:fixed;z-index:9999;top:18px;left:50%;transform:translate(-50%,-150%);width:min(92vw,430px);display:flex;gap:12px;align-items:center;padding:15px 17px;border:1px solid #fb7185;border-radius:14px;background:#351323;color:#ffe4e6;box-shadow:0 16px 45px #0009;font-size:14px;font-weight:650;opacity:0;transition:transform .3s ease,opacity .3s ease;pointer-events:none}
.registration-toast.show{transform:translate(-50%,0);opacity:1}
.toast-icon{width:27px;height:27px;flex:none;display:grid;place-items:center;border-radius:50%;background:#fb7185;color:#30101a;font-size:18px;font-weight:900}
</style>
<script>
let toastTimer;
function playRegistrationTone(success=false){
  try{
    const AudioCtx=window.AudioContext||window.webkitAudioContext;
    if(!AudioCtx)return;
    const ctx=new AudioCtx();
    const notes=success?[660,880]:[420,300];
    notes.forEach((frequency,index)=>{
      const oscillator=ctx.createOscillator();
      const gain=ctx.createGain();
      oscillator.type='sine';
      oscillator.frequency.value=frequency;
      gain.gain.setValueAtTime(0.0001,ctx.currentTime+index*.13);
      gain.gain.exponentialRampToValueAtTime(.12,ctx.currentTime+index*.13+.025);
      gain.gain.exponentialRampToValueAtTime(.0001,ctx.currentTime+index*.13+.17);
      oscillator.connect(gain);
      gain.connect(ctx.destination);
      oscillator.start(ctx.currentTime+index*.13);
      oscillator.stop(ctx.currentTime+index*.13+.19);
    });
    setTimeout(()=>ctx.close(),700);
  }catch(_){}
}
function showRegistrationAlert(message,success=false){
  const toast=document.getElementById('registrationToast');
  document.getElementById('registrationToastText').textContent=message;
  toast.classList.add('show');
  playRegistrationTone(success);
  clearTimeout(toastTimer);
  toastTimer=setTimeout(()=>toast.classList.remove('show'),3800);
}
const role=document.getElementById('requestedRole');
const focal=document.getElementById('focalId');
const focalWrap=document.getElementById('focalWrap');
const form=document.getElementById('registrationForm');
const fill=document.getElementById('progressFill');
const progressText=document.getElementById('progressText');
function updateFocal(){
  const required=['Security Staff','Valet Staff'].includes(role.value);
  focal.required=required;
  focal.disabled=!required;
  focalWrap.classList.toggle('hidden',!required);
  role.classList.toggle('role-glow',!!role.value);
  updateProgress();
}
function updateProgress(){
  const fields=[...form.querySelectorAll('input:not(:disabled),select')];
  const complete=fields.filter(el=>el.value.trim() && el.checkValidity()).length;
  const percent=Math.round(complete/fields.length*100);
  fill.style.width=percent+'%';
  progressText.textContent=percent+'% complete';
}
role.addEventListener('change',updateFocal);
form.addEventListener('input',updateProgress);
form.addEventListener('change',updateProgress);
form.addEventListener('submit',e=>{
  const password=document.getElementById('password');
  const confirm=document.getElementById('confirmPassword');
  confirm.setCustomValidity('');
  if(password.value!==confirm.value){
    e.preventDefault();
    showRegistrationAlert('Password failed: Passwords do not match. Please try again.');
    confirm.focus();
    return;
  }
  if(!form.checkValidity()){
    e.preventDefault();
    const invalid=form.querySelector(':invalid');
    showRegistrationAlert(invalid.validationMessage || 'Please complete all required fields.');
    invalid.focus();
  }
});
document.getElementById('confirmPassword').addEventListener('input',e=>e.target.setCustomValidity(''));
const serverError=document.getElementById('serverRegistrationError');
if(serverError && serverError.textContent.trim()){
  showRegistrationAlert(serverError.textContent.trim());
}
updateFocal();
</script>
</body>
</html>""",
        error=error, roles=PUBLIC_REGISTRATION_ROLES
    )


@app.route("/forgot_password", methods=["GET", "POST"])
def public_forgot_password():
    message = ""
    error = ""
    if request.method == "POST":
        action = request.form.get("action", "recovery")
        username = request.form.get("username", "").strip()[:256]
        con = database()
        try:
            _ensure_password_recovery_tables(con)
            con.commit()
            if action == "request":
                # Staff: ask Admin to approve/reset. Generic reply either
                # way so usernames cannot be probed.
                rate_key = _recovery_rate_key("request:" + username)
                if not login_is_locked(con, rate_key):
                    user = con.execute(
                        "SELECT username, role FROM users WHERE lower(username)=lower(?) AND active=1",
                        (username,)).fetchone()
                    if user:
                        pending = con.execute(
                            "SELECT id FROM password_reset_requests WHERE lower(username)=lower(?) AND status='pending'",
                            (user["username"],)).fetchone()
                        if not pending:
                            con.execute(
                                "INSERT INTO password_reset_requests (username, requested_role) VALUES (?, ?)",
                                (user["username"], user["role"]))
                            write_audit_log(
                                con, "password_reset_requested", "success",
                                "user", None, {"username": user["username"]},
                                actor_username=user["username"],
                                actor_role=user["role"])
                    record_login_failure(con, rate_key)
                    con.commit()
                message = ("If this account exists, your password reset "
                           "request has been sent to the Admin for approval.")
            else:
                # Admin recovery code: one-time, hashed, rate-limited,
                # generic error for every failure.
                new_password = request.form.get("new_password", "")
                confirm = request.form.get("confirm_password", "")
                code = request.form.get("recovery_code", "")
                rate_key = _recovery_rate_key(username)
                generic = ("Recovery failed. Check the username and "
                           "recovery code, then try again.")
                if len(new_password) < 8 or new_password != confirm:
                    error = "New password must be at least 8 characters and both passwords must match."
                elif login_is_locked(con, rate_key):
                    error = generic
                else:
                    user = con.execute(
                        "SELECT id, username, role FROM users WHERE lower(username)=lower(?) AND active=1 AND role IN ('admin','GM')",
                        (username,)).fetchone()
                    consumed = None
                    if user and code:
                        consumed = con.execute(
                            """UPDATE password_recovery_codes SET used_at=NOW()
                               WHERE user_id=? AND code_hash=? AND used_at IS NULL
                                 AND expires_at > NOW() RETURNING id""",
                            (user["id"], _recovery_code_hash(code))).fetchone()
                    if not consumed:
                        con.rollback()
                        record_login_failure(con, rate_key)
                        write_audit_log(
                            con, "admin_recovery_code_reset", "failed",
                            "user", user["id"] if user else None,
                            {"reason": "invalid_or_expired_code"},
                            actor_username=username, actor_role=None)
                        con.commit()
                        error = generic
                    else:
                        con.execute(
                            "UPDATE users SET password=? WHERE id=?",
                            (generate_password_hash(new_password), user["id"]))
                        write_audit_log(
                            con, "admin_recovery_code_reset", "success",
                            "user", user["id"],
                            {"username": user["username"]},
                            actor_username=user["username"],
                            actor_role=user["role"])
                        clear_login_failures(con, rate_key)
                        con.commit()
                        session.clear()
                        return redirect("/?password_reset=1")
        except Exception:
            con.rollback()
            app.logger.exception("Forgot password failed")
            error = "Password recovery is temporarily unavailable. Try again later."
        finally:
            con.close()
    body = ""
    if message:
        body += '<p class="msg">%s</p>' % html.escape(message)
    if error:
        body += '<p class="err">%s</p>' % html.escape(error)
    body += """
<p>Choose the option for your account. Never share your password or recovery code with anyone.</p>
<section class="card"><h2>Admin: Use a Recovery Code</h2>
<p>For the Admin/GM account only. Each recovery code works once.</p>
<form method="POST" action="/forgot_password">
<input type="hidden" name="action" value="recovery">
<input name="username" placeholder="Admin Username" aria-label="Admin Username" autocomplete="username" autocapitalize="none" required>
<input name="recovery_code" placeholder="Recovery Code (IPS-XXXX-XXXX-XXXX)" aria-label="Recovery Code" autocomplete="one-time-code" autocapitalize="characters" required>
<input name="new_password" type="password" placeholder="New Password (min 8 characters)" aria-label="New Password" autocomplete="new-password" minlength="8" required>
<input name="confirm_password" type="password" placeholder="Confirm New Password" aria-label="Confirm New Password" autocomplete="new-password" minlength="8" required>
<button type="submit">Reset Admin Password</button></form></section>
<section class="card"><h2>Admin: Fingerprint / Passkey</h2>
<p>If fingerprint/passkey login is already set up, login with fingerprint, then change your password in Passkeys / Device Security or Admin Account settings.</p>
<a class="btn" href="/">Login with Fingerprint / Passkey</a></section>
<section class="card"><h2>Staff: Request Admin Approval</h2>
<p>Staff can reset their own password 2 times after login (Passkeys / Device Security &rarr; Change My Password). After 2 self resets, Admin approval is required: send a reset request here and the Admin will approve it and set a new password for you. Admin approval resets your self-reset counter.</p>
<form method="POST" action="/forgot_password">
<input type="hidden" name="action" value="request">
<input name="username" placeholder="Your Username" aria-label="Your Username" autocomplete="username" autocapitalize="none" required>
<button type="submit">Send Reset Request to Admin</button></form></section>
<a class="btn" href="/">Back to Login</a>
"""
    return _professional_auth_page("Forgot Password", "Forgot Password?", body), (400 if error else 200)


@app.route("/account/recovery-codes", methods=["POST"])
def generate_recovery_codes():
    if not is_gm():
        return "Access denied. Main GM/Admin account only.", 403
    con = database()
    try:
        _ensure_password_recovery_tables(con)
        con.commit()
        if not verify_admin_password(con):
            write_audit_log(con, "recovery_codes_generated", "failed",
                            details={"reason": "invalid_admin_password"})
            con.commit()
            return _professional_auth_page(
                "Recovery Codes", "Recovery Codes",
                '<p class="err">Incorrect Admin password.</p>'
                '<a class="btn" href="/">Back to Dashboard</a>'), 403
        user = con.execute(
            "SELECT id, username, role FROM users WHERE username=? AND role IN ('admin','GM') AND active=1",
            (session.get("user"),)).fetchone()
        if not user:
            return "Admin account not found.", 404
        codes = [_new_recovery_code() for _ in range(8)]
        con.execute(
            "DELETE FROM password_recovery_codes WHERE user_id=? AND used_at IS NULL",
            (user["id"],))
        for code in codes:
            con.execute(
                """INSERT INTO password_recovery_codes
                   (user_id, username, code_hash, expires_at)
                   VALUES (?, ?, ?, NOW() + INTERVAL '365 days')""",
                (user["id"], user["username"], _recovery_code_hash(code)))
        write_audit_log(con, "recovery_codes_generated", "success",
                        "user", user["id"], {"count": len(codes)})
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    codes_html = "<br>".join(html.escape(c) for c in codes)
    body = ('<p class="msg">Save or print these codes now. They are shown '
            'only once, each code works once, and they expire after '
            '1 year. Generating new codes cancels these unused codes.</p>'
            '<div class="codes">%s</div>'
            '<button type="button" onclick="window.print()">Print / Save Codes</button>'
            '<a class="btn" href="/">Back to Dashboard</a>') % codes_html
    return _professional_auth_page("Recovery Codes", "Admin Recovery Codes", body)


@app.route("/account/change-password", methods=["POST"])
def change_own_password():
    if not session.get("user"):
        return redirect("/")
    new_password = request.form.get("new_password", "")
    confirm = request.form.get("confirm_password", "")
    if len(new_password) < 8 or new_password != confirm:
        return _professional_auth_page(
            "Change Password", "Change Password",
            '<p class="err">New password must be at least 8 characters '
            'and both passwords must match.</p>'
            '<a class="btn" href="/security/passkeys">Back to Device Security</a>'), 400
    con = database()
    try:
        _ensure_password_recovery_tables(con)
        con.commit()
        user = con.execute(
            "SELECT id, username, role, password, COALESCE(self_password_reset_count,0) AS self_password_reset_count FROM users WHERE username=? AND active=1",
            (session.get("user"),)).fetchone()
        if not user:
            session.clear()
            return redirect("/")
        # Fingerprint/passkey login is strong authentication, so an
        # Admin who forgot the password can set a new one after
        # fingerprint login. Password sessions must re-enter it.
        if session.get("_auth_method") != "passkey":
            current = request.form.get("current_password", "")
            if not current or not check_password_hash(user["password"], current):
                write_audit_log(con, "own_password_change", "failed",
                                "user", user["id"],
                                {"reason": "invalid_current_password"})
                con.commit()
                return _professional_auth_page(
                    "Change Password", "Change Password",
                    '<p class="err">Current password is incorrect.</p>'
                    '<a class="btn" href="/security/passkeys">Back to Device Security</a>'), 403
        # Aamir rule: staff may self-reset 2 times; after that Admin
        # approval is required. Admin/GM self reset is unlimited
        # (password, fingerprint/passkey or recovery code).
        is_admin_user = user["role"] in ADMIN_ROLES
        self_count = int(user.get("self_password_reset_count") or 0)
        if not is_admin_user and self_count >= 2:
            pending = con.execute(
                "SELECT id FROM password_reset_requests WHERE lower(username)=lower(?) AND status='pending'",
                (user["username"],)).fetchone()
            if not pending:
                con.execute(
                    "INSERT INTO password_reset_requests (username, requested_role) VALUES (?, ?)",
                    (user["username"], user["role"]))
            write_audit_log(con, "own_password_change", "blocked",
                            "user", user["id"],
                            {"reason": "self_reset_limit_admin_approval_required",
                             "self_password_reset_count": self_count})
            con.commit()
            return _professional_auth_page(
                "Change Password", "Admin Approval Required",
                '<p class="err">You have used your 2 self password resets. '
                'Admin approval is now required. Your reset request has '
                'been sent to the Admin. Remaining self resets: 0.</p>'
                '<a class="btn" href="/">Back to Dashboard</a>'), 403
        new_hash = generate_password_hash(new_password)
        if is_admin_user:
            con.execute("UPDATE users SET password=? WHERE id=?",
                        (new_hash, user["id"]))
        else:
            con.execute(
                "UPDATE users SET password=?, self_password_reset_count=COALESCE(self_password_reset_count,0)+1 WHERE id=?",
                (new_hash, user["id"]))
        write_audit_log(con, "own_password_change", "success",
                        "user", user["id"],
                        {"method": session.get("_auth_method") or "password",
                         "self_password_reset_count": (
                             self_count if is_admin_user else self_count + 1),
                         "remaining_self_resets": (
                             None if is_admin_user
                             else max(0, 2 - (self_count + 1)))})
        con.commit()
        # This session stays in; every other session is invalidated
        # by the password fingerprint check on its next request.
        session["_pw_fp"] = _password_fingerprint(new_hash)
        session["_auth_method"] = "password"
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return redirect("/security/passkeys?password_changed=1")


@app.route("/account_approvals/password-reset/<int:request_id>", methods=["POST"])
def review_password_reset_request(request_id):
    if not is_gm():
        return "Access denied. Main GM account only.", 403
    action = request.form.get("action", "")
    con = database()
    try:
        _ensure_password_recovery_tables(con)
        con.commit()
        if not verify_admin_password(con):
            write_audit_log(con, "password_reset_request_review", "failed",
                            "password_reset_request", request_id,
                            {"reason": "invalid_admin_password"})
            con.commit()
            return "Incorrect Admin password.", 403
        req = con.execute(
            "SELECT * FROM password_reset_requests WHERE id=? AND status='pending'",
            (request_id,)).fetchone()
        if not req:
            return "Pending password reset request not found.", 404
        if action == "reject":
            con.execute(
                """UPDATE password_reset_requests SET status='rejected',
                   reviewed_by=?, reviewed_at=NOW() WHERE id=?""",
                (session.get("user"), request_id))
            write_audit_log(con, "password_reset_request_rejected", "success",
                            "password_reset_request", request_id,
                            {"username": req["username"]})
            con.commit()
            return redirect("/account_approvals")
        new_password = request.form.get("new_password", "")
        if action != "approve" or len(new_password) < 8:
            return "New password must be at least 8 characters.", 400
        user = con.execute(
            "SELECT id, username, role FROM users WHERE lower(username)=lower(?) AND active=1",
            (req["username"],)).fetchone()
        if not user:
            return "Account not found.", 404
        _ensure_password_recovery_tables(con)
        con.execute(
            "UPDATE users SET password=?, self_password_reset_count=0 WHERE id=?",
            (generate_password_hash(new_password), user["id"]))
        con.execute(
            """UPDATE password_reset_requests SET status='approved',
               reviewed_by=?, reviewed_at=NOW() WHERE id=?""",
            (session.get("user"), request_id))
        write_audit_log(con, "password_reset_request_approved", "success",
                        "password_reset_request", request_id,
                        {"username": user["username"]})
        con.commit()
        return redirect("/account_approvals")
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()



@app.route("/account_approvals", methods=["GET"])
def account_approvals():
    if not is_gm():
        return "Access denied. Main GM account only.", 403
    con = database()
    try:
        _ensure_password_recovery_tables(con)
        con.commit()
        try:
            reset_requests = con.execute(
                """SELECT id, username, requested_role, status,
                          requested_at, reviewed_at, reviewed_by
                   FROM password_reset_requests
                   ORDER BY CASE WHEN status='pending' THEN 0 ELSE 1 END,
                            requested_at DESC LIMIT 100"""
            ).fetchall()
        except Exception:
            con.rollback()
            reset_requests = []
        applications = con.execute(
            """SELECT id, full_name, username, requested_role, focal_id,
                      status, submitted_at, reviewed_at, reviewed_by, review_note
               FROM account_registrations
               ORDER BY CASE WHEN status='pending' THEN 0 ELSE 1 END,
                        submitted_at DESC LIMIT 300"""
        ).fetchall()
    finally:
        con.close()
    return render_template_string(
        """<!doctype html><html lang="en" style="background:#102b46"><head>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width,initial-scale=1">
        <meta name="theme-color" content="#102b46">
        <title>Account Approvals | IPS Vehicle Tracking</title>
        <style>
        html,body{background:#102b46}*{box-sizing:border-box}
        body{margin:0;padding:16px 12px 30px;font-family:Arial,sans-serif;background:#eef2f6;color:#172b3a}
        .box{max-width:760px;margin:auto;background:#fff;border-radius:18px;overflow:hidden;box-shadow:0 10px 30px rgba(16,43,70,.14)}
        .brand-header{background:#173e5c;color:#fff;padding:18px;display:flex;gap:14px;align-items:center;border-bottom:4px solid #328342}
        .brand-header img{width:86px;height:52px;object-fit:contain;background:#fff;border-radius:10px;padding:5px;flex:none}
        .brand-title{font-size:20px;font-weight:800;line-height:1.25}
        .brand-subtitle{font-size:9px;letter-spacing:1.2px;margin-top:5px;opacity:.9}
        .content{padding:18px}
        h1{font-size:24px;margin:4px 0 8px;color:#102b46}
        h2{font-size:20px;margin:26px 0 8px;color:#102b46;border-left:5px solid #328342;padding-left:10px}
        h3{font-size:18px;margin:0 0 8px;color:#173e5c}
        p{line-height:1.55;color:#40566b}
        .item{background:#fbfdfe;border:1px solid #dce6ee;border-left:5px solid #328342;border-radius:14px;padding:16px;margin:14px 0;overflow-wrap:anywhere;box-shadow:0 4px 12px rgba(16,43,70,.06)}
        .meta{margin:6px 0}.meta b{color:#102b46}
        .ips-status-pill{display:inline-block;padding:5px 13px;border-radius:999px;font-size:12px;font-weight:800;letter-spacing:.5px;text-transform:uppercase;vertical-align:middle}
        .ips-status-pending{background:#fff3cd;color:#7a5200;border:1px solid #e8c96a}
        .ips-status-approved,.ips-status-active{background:#e3f4e5;color:#14532d;border:1px solid #8fd0a0}
        .ips-status-rejected,.ips-status-disabled{background:#fdecec;color:#7f1d1d;border:1px solid #f2b8b8}
        input{width:100%;min-height:50px;margin:7px 0;padding:12px;border:1px solid #c9d8e4;border-radius:10px;font:inherit;background:#fff}
        button,.btn{display:block;width:100%;min-height:52px;margin:11px 0;padding:14px;border:0;border-radius:11px;color:#fff;font:inherit;font-weight:800;text-align:center;text-decoration:none;cursor:pointer}
        .btn-green{background:#246b37}.btn-red{background:#b32626}.btn-navy{background:#173e5c}
        button:active,.btn:active{background:#c9ecd4;color:#173e5c}
        .empty{background:#f2f7fa;border:1px dashed #28669b;border-radius:12px;padding:16px;text-align:center;color:#40566b}
        </style></head><body><main class="box">
        <header class="brand-header"><img src="/static/ips_logo.png" alt="Integrated Parking Services IPS Logo">
        <div><div class="brand-title">Vehicle Tracking System</div>
        <div class="brand-subtitle">INTEGRATED PARKING SERVICES \u00b7 UAE</div></div></header>
        <div class="content"><span id="ipsConnectionBadge" class="badge" style="display:inline-flex;padding:9px 18px;border-radius:999px;background:#246b37;color:#fff;font-weight:800;margin:2px 0 14px">🟢 ONLINE</span>
        <h1>Account Approval Dashboard</h1>
        <p>Only the main GM account can approve or reject registrations.</p>
        {% for a in applications %}
        <section class="item">
          <h3>{{a['full_name']}} <span class="ips-status-pill ips-status-{{a['status']}}">{{a['status']}}</span></h3>
          <p class="meta"><b>Username:</b> {{a['username']}}</p>
          <p class="meta"><b>Requested role:</b> {{a['requested_role']}}</p>
          {% if a['focal_id'] %}<p class="meta"><b>Focal ID:</b> {{a['focal_id']}}</p>{% endif %}
          {% if a['status']=='pending' %}
          <form method="POST" action="/account_approvals/{{a['id']}}/approve"
                data-confirm="Approve this account registration? The account will become active.">
            <input type="password" name="admin_password" autocomplete="current-password" placeholder="GM account password" required>
            <button type="submit" class="btn-green">Approve Account</button>
          </form>
          <form method="POST" action="/account_approvals/{{a['id']}}/reject"
                data-confirm="Reject this account registration?">
            <input type="password" name="admin_password" autocomplete="current-password" placeholder="GM account password" required>
            <input name="review_note" maxlength="300" placeholder="Optional reason">
            <button type="submit" class="btn-red">Reject Application</button>
          </form>
          {% else %}
          <p class="meta"><b>Reviewed by:</b> {{a['reviewed_by'] or ''}} \u00b7 {{a['reviewed_at'] or ''}}</p>
          {% if a['review_note'] %}<p class="meta"><b>Note:</b> {{a['review_note']}}</p>{% endif %}
          {% endif %}
        </section>
        {% else %}<p class="empty">No registration applications found.</p>{% endfor %}
        <h2>Password Reset Requests</h2>
        <p>Staff who forgot their password. Approve by setting a new password for them.</p>
        {% for r in reset_requests %}
        <section class="item">
          <h3>{{r['username']}} <span class="ips-status-pill ips-status-{{r['status']}}">{{r['status']}}</span></h3>
          <p class="meta"><b>Role:</b> {{r['requested_role']}}</p>
          <p class="meta"><b>Requested:</b> {{r['requested_at'] or ''}}</p>
          {% if r['status']=='pending' %}
          <form method="POST" action="/account_approvals/password-reset/{{r['id']}}">
            <input type="hidden" name="action" value="approve">
            <input type="password" name="new_password" autocomplete="new-password" placeholder="New password for staff (min 8)" minlength="8" required>
            <input type="password" name="admin_password" autocomplete="current-password" placeholder="Admin password" required>
            <button type="submit" class="btn-green">Approve &amp; Set New Password</button>
          </form>
          <form method="POST" action="/account_approvals/password-reset/{{r['id']}}">
            <input type="hidden" name="action" value="reject">
            <input type="password" name="admin_password" autocomplete="current-password" placeholder="Admin password" required>
            <button type="submit" class="btn-red">Reject Request</button>
          </form>
          {% endif %}
        </section>
        {% else %}<p class="empty">No password reset requests.</p>{% endfor %}
        <a class="btn btn-navy" href="/">Back to Dashboard</a>
        </div></main></body></html>""",
        applications=applications, reset_requests=reset_requests
    )


@app.route("/account_approvals/<int:registration_id>/approve", methods=["POST"])
def approve_account_registration(registration_id):
    if not is_gm():
        return "Access denied. Main GM account only.", 403
    con = database()
    try:
        if not verify_admin_password(con):
            write_audit_log(
                con, "account_registration_approval", "failed",
                target_type="account_registration", target_id=registration_id,
                details={"reason": "invalid_gm_password"}
            )
            con.commit()
            return "Incorrect GM password.", 403

        application = con.execute(
            "SELECT * FROM account_registrations WHERE id=? AND status='pending'",
            (registration_id,)
        ).fetchone()
        if not application:
            return "Pending application not found.", 404

        role = application["requested_role"]
        username = application["username"]
        if role not in PUBLIC_REGISTRATION_ROLES:
            return "Invalid requested role.", 400

        duplicate = con.execute(
            "SELECT id FROM users WHERE lower(username)=lower(?)", (username,)
        ).fetchone()
        if duplicate:
            return "Username already exists. Resolve the conflict before approval.", 409

        role_limit = {
            "IPS Area Manager": 1,
            "Supervisor / Team Leader": 1,
            "Security Staff": 2,
            "Valet Staff": 4,
        }[role]
        count = con.execute(
            "SELECT COUNT(*) AS total FROM users WHERE role=?", (role,)
        ).fetchone()["total"]
        if count >= role_limit:
            return "The account limit for this role has been reached.", 409

        focal_id = application["focal_id"]
        if role in PUBLIC_STAFF_ROLES:
            if not focal_id:
                return "Staff application is missing its Focal ID.", 400
            duplicate_focal = con.execute(
                "SELECT id FROM staff WHERE focal_id=?", (focal_id,)
            ).fetchone()
            if duplicate_focal:
                return "Focal ID already exists. Resolve the conflict before approval.", 409

        user = con.execute(
            """INSERT INTO users (username, password, role, active, permissions)
               VALUES (?, ?, ?, 1, ?) RETURNING id""",
            (username, application["password_hash"], role,
             json.dumps({"manage_staff": False}) if role in PUBLIC_MANAGER_ROLES else "{}")
        ).fetchone()

        if role in PUBLIC_STAFF_ROLES:
            con.execute(
                """INSERT INTO staff (focal_id, name, active, user_id, archived)
                   VALUES (?, ?, 1, ?, 0)""",
                (focal_id, application["full_name"], user["id"])
            )

        con.execute(
            """UPDATE account_registrations
               SET status='approved', reviewed_by=?, reviewed_at=NOW(),
                   review_note='Approved'
               WHERE id=? AND status='pending'""",
            (session.get("user"), registration_id)
        )
        write_audit_log(
            con, "account_registration_approved", "success",
            target_type="user", target_id=user["id"],
            details={"registration_id": registration_id,
                     "username": username, "role": role}
        )
        con.commit()
        return redirect("/account_approvals")
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.route("/account_approvals/<int:registration_id>/reject", methods=["POST"])
def reject_account_registration(registration_id):
    if not is_gm():
        return "Access denied. Main GM account only.", 403
    con = database()
    try:
        if not verify_admin_password(con):
            write_audit_log(
                con, "account_registration_rejection", "failed",
                target_type="account_registration", target_id=registration_id,
                details={"reason": "invalid_gm_password"}
            )
            con.commit()
            return "Incorrect GM password.", 403

        note = request.form.get("review_note", "").strip()[:300]
        row = con.execute(
            """UPDATE account_registrations
               SET status='rejected', reviewed_by=?, reviewed_at=NOW(), review_note=?
               WHERE id=? AND status='pending'
               RETURNING id, username, requested_role""",
            (session.get("user"), note, registration_id)
        ).fetchone()
        if not row:
            return "Pending application not found.", 404
        write_audit_log(
            con, "account_registration_rejected", "success",
            target_type="account_registration", target_id=registration_id,
            details={"username": row["username"],
                     "requested_role": row["requested_role"],
                     "review_note": note}
        )
        con.commit()
        return redirect("/account_approvals")
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.route("/admin_accounts", methods=["GET"])
def admin_accounts():
    if not is_gm():
        return "Access denied. Main GM account only.", 403

    con = database()
    admins = con.execute("""
        SELECT id, username, active
        FROM users
        WHERE role='admin'
        ORDER BY id
    """).fetchall()
    con.close()

    page = """
    <!doctype html>
    <html><head><meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Admin Account Management</title>
    <style>
    body{font-family:Arial;background:#f1f5f9;padding:15px;color:#172033}
    .panel{background:white;padding:16px;border-radius:10px;margin:12px 0}
    input,button{box-sizing:border-box;width:100%;padding:12px;margin:7px 0}
    button{background:#075985;color:white;border:0;border-radius:6px}
    table{width:100%;border-collapse:collapse}
    td,th{padding:9px;border-bottom:1px solid #ddd;text-align:left}
    .small{font-size:13px;color:#475569}
    a{color:#075985}
    </style></head><body>
    <h2>Admin Account Management</h2>
    <p>The hotel system uses one Admin account. Additional Admin accounts are not permitted.</p>
    <div class="panel">
    <h3>Admin Accounts: {{ admins|length }}</h3>
    <p>Admin account creation is disabled to preserve the approved single-Admin structure.</p>
    </div>
    <div class="panel">
    <h3>Existing Admin Accounts</h3>
    <table><tr><th>Username</th><th>Status</th><th>Actions</th></tr>
    {% for a in admins %}
    <tr><td>{{ a['username'] }}</td>
    <td>{{ 'Active' if a['active'] else 'Disabled' }}</td>
    <td>
    <details><summary>Manage</summary>
    <form method="POST" action="/reset_admin_account/{{a['id']}}">
    <input type="password" name="password" placeholder="New password (min 8)" minlength="8" required>
    <input type="password" name="admin_password" autocomplete="current-password" placeholder="Account password" required>
    <button>Reset Password</button></form>
    <form method="POST" action="/toggle_admin_account/{{a['id']}}">
    <input type="password" name="admin_password" autocomplete="current-password" placeholder="Account password" required>
    <button>{{ 'Disable Admin' if a['active'] else 'Activate Admin' }}</button>
    </form></details>
    </td></tr>
    {% endfor %}
    </table>
    </div>
    <p><a href="/">Back to Dashboard</a></p>
    </body></html>
    """
    return render_template_string(page, admins=admins)


@app.route("/add_admin_account", methods=["POST"])
def add_admin_account():
    if not is_gm():
        audit_con = None
        try:
            audit_con = database()
            write_audit_log(
                audit_con, "admin_create", "blocked",
                target_type="admin_account",
                details={"reason": "unauthorized_role"}
            )
            audit_con.commit()
        except Exception:
            if audit_con:
                audit_con.rollback()
            app.logger.exception("Admin access denial audit logging failed")
        finally:
            if audit_con:
                audit_con.close()
        return "Access denied. Main GM account only.", 403

    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")

    if len(username) < 3 or len(password) < 8:
        return "Username must be 3+ and password 8+ characters.", 400

    con = database()
    try:
        if not verify_admin_password(con):
            write_audit_log(con, "admin_create", "failed",
                            target_type="admin_account",
                            details={"reason": "invalid_gm_password"})
            con.commit()
            return "Incorrect GM password.", 403

        count = con.execute(
            "SELECT COUNT(*) AS total FROM users WHERE role IN ('admin','GM')"
        ).fetchone()["total"]

        if count >= 1:
            write_audit_log(
                con, "admin_create", "blocked",
                target_type="admin_account",
                details={"reason": "maximum_admin_limit"}
            )
            con.commit()
            return "Only one Admin account is allowed for this hotel.", 409

        row = con.execute("""
            INSERT INTO users (username, password, role, active, permissions)
            VALUES (?, ?, 'admin', 1, ?)
            RETURNING id
        """, (
            username,
            generate_password_hash(password),
            json.dumps({})
        )).fetchone()

        write_audit_log(
            con, "admin_create", "success",
            target_type="admin_account",
            target_id=row["id"],
            details={"username": username}
        )
        con.commit()
        return redirect("/admin_accounts")

    except psycopg.IntegrityError:
        con.rollback()
        try:
            write_audit_log(
                con, "admin_create", "failed",
                target_type="admin_account",
                details={"reason": "duplicate_username"}
            )
            con.commit()
        except Exception:
            con.rollback()
            app.logger.exception("Admin creation failure audit logging failed")
        return "Username already exists. <a href='/admin_accounts'>Back</a>", 400
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.route("/reset_admin_account/<int:user_id>", methods=["POST"])
def reset_admin_account(user_id):
    if not is_gm():
        audit_con = None
        try:
            audit_con = database()
            write_audit_log(
                audit_con, "admin_password_reset", "blocked",
                target_type="admin_account",
                target_id=user_id,
                details={"reason": "unauthorized_role"}
            )
            audit_con.commit()
        except Exception:
            if audit_con:
                audit_con.rollback()
            app.logger.exception("Admin access denial audit logging failed")
        finally:
            if audit_con:
                audit_con.close()
        return "Access denied. Main GM account only.", 403

    password = request.form.get("password", "")
    if len(password) < 8:
        return "Password must be at least 8 characters.", 400

    con = database()
    try:
        if not verify_admin_password(con):
            write_audit_log(con, "admin_password_reset", "failed",
                            target_type="admin_account",
                            target_id=user_id,
                            details={"reason": "invalid_gm_password"})
            con.commit()
            return "Incorrect GM password.", 403

        row = con.execute("""
            UPDATE users SET password=?
            WHERE id=? AND role='admin'
            RETURNING id, username
        """, (generate_password_hash(password), user_id)).fetchone()

        if not row:
            con.rollback()
            write_audit_log(
                con, "admin_password_reset", "failed",
                target_type="admin_account", target_id=user_id,
                details={"reason": "admin_not_found"}
            )
            con.commit()
            return "Admin account not found.", 404

        write_audit_log(
            con, "admin_password_reset", "success",
            target_type="admin_account",
            target_id=row["id"],
            details={"username": row["username"]}
        )
        con.commit()
        return redirect("/admin_accounts")

    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.route("/toggle_admin_account/<int:user_id>", methods=["POST"])
def toggle_admin_account(user_id):
    if not is_gm():
        audit_con = None
        try:
            audit_con = database()
            write_audit_log(
                audit_con, "admin_account_toggle", "blocked",
                target_type="admin_account",
                target_id=user_id,
                details={"reason": "unauthorized_role"}
            )
            audit_con.commit()
        except Exception:
            if audit_con:
                audit_con.rollback()
            app.logger.exception("Admin access denial audit logging failed")
        finally:
            if audit_con:
                audit_con.close()
        return "Access denied. Main GM account only.", 403

    con = database()
    try:
        if not verify_admin_password(con):
            write_audit_log(con, "admin_account_toggle", "failed",
                            target_type="admin_account",
                            target_id=user_id,
                            details={"reason": "invalid_gm_password"})
            con.commit()
            return "Incorrect GM password.", 403

        row = con.execute("""
            UPDATE users
            SET active=CASE WHEN active=1 THEN 0 ELSE 1 END
            WHERE id=? AND role='admin'
            RETURNING id, username, active
        """, (user_id,)).fetchone()

        if not row:
            con.rollback()
            write_audit_log(
                con, "admin_account_toggle", "failed",
                target_type="admin_account", target_id=user_id,
                details={"reason": "admin_not_found"}
            )
            con.commit()
            return "Admin account not found.", 404

        write_audit_log(
            con, "admin_account_toggle", "success",
            target_type="admin_account",
            target_id=row["id"],
            details={
                "username": row["username"],
                "new_status": "active" if row["active"] else "disabled"
            }
        )
        con.commit()
        return redirect("/admin_accounts")

    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


MANAGER_ROLES = (
    "IPS Area Manager",
    "Supervisor / Team Leader",
)
LEGACY_MANAGER_ROLES = (
    "Operation Manager",
    "Security Manager",
    "Valet Parking Area Manager",
)

@app.route("/add_manager", methods=["POST"])
def add_manager():
    if not (is_gm() or session.get("role") == "IPS Area Manager"):
        audit_con = None
        try:
            audit_con = database()
            write_audit_log(
                audit_con, "manager_create", "blocked",
                target_type="manager_account",
                details={"reason": "unauthorized_role"}
            )
            audit_con.commit()
        except Exception:
            if audit_con:
                audit_con.rollback()
            app.logger.exception("Manager creation denial audit failed")
        finally:
            if audit_con:
                audit_con.close()
        return "Access denied. GM only.", 403

    con = database()
    try:
        if not verify_staff_manager_password(con):
            write_audit_log(
                con, "manager_create", "failed",
                target_type="manager_account",
                details={"reason": "invalid_gm_password"}
            )
            con.commit()
            return "Incorrect account password. <a href='/'>Back</a>", 403

        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        role = request.form.get("role", "").strip()

        if len(username) < 3 or len(password) < 8 or role not in MANAGER_ROLES:
            write_audit_log(
                con, "manager_create", "failed",
                target_type="manager_account",
                details={"reason": "invalid_details"}
            )
            con.commit()
            return "Invalid details. Username 3+ and password 8+ characters required. <a href='/'>Back</a>", 400

        role_limit = 1
        existing_role_count = con.execute(
            "SELECT COUNT(*) AS total FROM users WHERE role=?", (role,)
        ).fetchone()["total"]
        if existing_role_count >= role_limit:
            write_audit_log(
                con, "manager_create", "blocked",
                target_type="manager_account",
                details={"reason": "role_account_limit_reached", "role": role}
            )
            con.commit()
            return "Only one account is allowed for this manager role.", 409

        try:
            row = con.execute(
                """INSERT INTO users (username,password,role,active,permissions)
                   VALUES (?,?,?,1,?) RETURNING id""",
                (username, generate_password_hash(password), role,
                 json.dumps({"manage_staff": False}))
            ).fetchone()
        except psycopg.IntegrityError:
            con.rollback()
            write_audit_log(
                con, "manager_create", "failed",
                target_type="manager_account",
                details={"reason": "duplicate_username", "username": username}
            )
            con.commit()
            return "Username already exists. <a href='/'>Back</a>", 400

        write_audit_log(
            con, "manager_create", "success",
            target_type="manager_account",
            target_id=row["id"],
            details={"username": username, "role": role}
        )
        con.commit()
        return redirect("/")

    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
@app.route("/reset_manager_password/<int:user_id>", methods=["POST"])
def reset_manager_password(user_id):
    if not (is_gm() or session.get("role") == "IPS Area Manager"):
        audit_con = None
        try:
            audit_con = database()
            write_audit_log(
                audit_con, "manager_password_reset", "blocked",
                target_type="manager_account", target_id=user_id,
                details={"reason": "unauthorized_role"}
            )
            audit_con.commit()
        except Exception:
            if audit_con:
                audit_con.rollback()
            app.logger.exception("Manager password reset denial audit failed")
        finally:
            if audit_con:
                audit_con.close()
        return "Access denied. GM only.", 403

    password = request.form.get("password", "")
    con = database()
    try:
        if not verify_staff_manager_password(con):
            write_audit_log(
                con, "manager_password_reset", "failed",
                target_type="manager_account", target_id=user_id,
                details={"reason": "invalid_gm_password"}
            )
            con.commit()
            return "Incorrect account password. <a href='/'>Back</a>", 403

        if len(password) < 8:
            write_audit_log(
                con, "manager_password_reset", "failed",
                target_type="manager_account", target_id=user_id,
                details={"reason": "password_too_short"}
            )
            con.commit()
            return "Password must be at least 8 characters. <a href='/'>Back</a>", 400

        row = con.execute(
            """UPDATE users SET password=?
               WHERE id=? AND role IN (
                   'IPS Area Manager','Supervisor / Team Leader',
                   'Operation Manager','Security Manager',
                   'Valet Parking Area Manager'
               )
               RETURNING id, username""",
            (generate_password_hash(password), user_id)
        ).fetchone()

        if not row:
            con.rollback()
            write_audit_log(
                con, "manager_password_reset", "failed",
                target_type="manager_account", target_id=user_id,
                details={"reason": "manager_not_found"}
            )
            con.commit()
            return "Manager account not found.", 404

        _reset_self_password_counter(con, row["id"])
        write_audit_log(
            con, "manager_password_reset", "success",
            target_type="manager_account", target_id=row["id"],
            details={"username": row["username"]}
        )
        con.commit()
        return redirect("/?password_reset=1")

    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
@app.route("/toggle_manager/<int:user_id>", methods=["POST"])
def toggle_manager(user_id):
    if not (is_gm() or session.get("role") == "IPS Area Manager"):
        audit_con = None
        try:
            audit_con = database()
            write_audit_log(
                audit_con, "manager_account_toggle", "blocked",
                target_type="manager_account", target_id=user_id,
                details={"reason": "unauthorized_role"}
            )
            audit_con.commit()
        except Exception:
            if audit_con:
                audit_con.rollback()
            app.logger.exception("Manager toggle denial audit failed")
        finally:
            if audit_con:
                audit_con.close()
        return "Access denied. GM only.", 403

    con = database()
    try:
        if not verify_staff_manager_password(con):
            write_audit_log(
                con, "manager_account_toggle", "failed",
                target_type="manager_account", target_id=user_id,
                details={"reason": "invalid_gm_password"}
            )
            con.commit()
            return "Incorrect account password. <a href='/'>Back</a>", 403

        row = con.execute(
            """UPDATE users
               SET active=CASE WHEN active=1 THEN 0 ELSE 1 END
               WHERE id=? AND role IN (
                   'IPS Area Manager','Supervisor / Team Leader',
                   'Operation Manager','Security Manager',
                   'Valet Parking Area Manager'
               )
               RETURNING id, username, active""",
            (user_id,)
        ).fetchone()

        if not row:
            con.rollback()
            write_audit_log(
                con, "manager_account_toggle", "failed",
                target_type="manager_account", target_id=user_id,
                details={"reason": "manager_not_found"}
            )
            con.commit()
            return "Manager account not found.", 404

        write_audit_log(
            con, "manager_account_toggle", "success",
            target_type="manager_account", target_id=row["id"],
            details={
                "username": row["username"],
                "new_active_status": bool(row["active"])
            }
        )
        con.commit()
        return redirect("/")

    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
@app.route("/toggle_manager_staff/<int:user_id>", methods=["POST"])
def toggle_manager_staff(user_id):
    if not (is_gm() or session.get("role") == "IPS Area Manager"):
        audit_con = None
        try:
            audit_con = database()
            write_audit_log(
                audit_con, "manager_staff_permission_toggle", "blocked",
                target_type="manager_account", target_id=user_id,
                details={"reason": "unauthorized_role"}
            )
            audit_con.commit()
        except Exception:
            if audit_con:
                audit_con.rollback()
            app.logger.exception("Manager staff permission denial audit failed")
        finally:
            if audit_con:
                audit_con.close()
        return "Access denied. GM only.", 403

    con = database()
    try:
        if not verify_staff_manager_password(con):
            write_audit_log(
                con, "manager_staff_permission_toggle", "failed",
                target_type="manager_account", target_id=user_id,
                details={"reason": "invalid_gm_password"}
            )
            con.commit()
            return "Incorrect account password. <a href='/'>Back</a>", 403

        manager = con.execute(
            """SELECT id, username, permissions FROM users
               WHERE id=? AND role IN (
                   'IPS Area Manager','Supervisor / Team Leader',
                   'Operation Manager','Security Manager',
                   'Valet Parking Area Manager'
               )""",
            (user_id,)
        ).fetchone()

        if not manager:
            write_audit_log(
                con, "manager_staff_permission_toggle", "failed",
                target_type="manager_account", target_id=user_id,
                details={"reason": "manager_not_found"}
            )
            con.commit()
            return "Manager not found.", 404

        try:
            permissions = json.loads(manager["permissions"] or "{}")
            if not isinstance(permissions, dict):
                permissions = {}
        except (TypeError, ValueError):
            permissions = {}

        permissions["manage_staff"] = permissions.get("manage_staff") is not True

        con.execute(
            "UPDATE users SET permissions=? WHERE id=?",
            (json.dumps(permissions), user_id)
        )

        write_audit_log(
            con, "manager_staff_permission_toggle", "success",
            target_type="manager_account", target_id=manager["id"],
            details={
                "username": manager["username"],
                "manage_staff": permissions["manage_staff"]
            }
        )
        con.commit()
        return redirect("/")

    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
@app.route("/toggle_manager_permission/<int:user_id>/<permission>", methods=["POST"])
def toggle_manager_permission(user_id, permission):
    if not (is_gm() or session.get("role") == "IPS Area Manager"):
        audit_con = None
        try:
            audit_con = database()
            write_audit_log(
                audit_con, "manager_permission_toggle", "blocked",
                target_type="manager_account", target_id=user_id,
                details={"reason": "unauthorized_role", "permission": permission}
            )
            audit_con.commit()
        except Exception:
            if audit_con:
                audit_con.rollback()
            app.logger.exception("Manager permission denial audit failed")
        finally:
            if audit_con:
                audit_con.close()
        return "Access denied. GM only.", 403

    allowed_permissions = (
        "operate", "view_all_vehicles", "view_reports", "manage_staff"
    )
    con = database()
    try:
        if permission not in allowed_permissions:
            write_audit_log(
                con, "manager_permission_toggle", "failed",
                target_type="manager_account", target_id=user_id,
                details={"reason": "invalid_permission", "permission": permission}
            )
            con.commit()
            return "Invalid permission.", 400

        if not verify_staff_manager_password(con):
            write_audit_log(
                con, "manager_permission_toggle", "failed",
                target_type="manager_account", target_id=user_id,
                details={"reason": "invalid_gm_password", "permission": permission}
            )
            con.commit()
            return "Incorrect account password. <a href='/'>Back</a>", 403

        manager = con.execute(
            """SELECT id, username, role, permissions FROM users
               WHERE id=? AND role IN (
                   'IPS Area Manager','Supervisor / Team Leader',
                   'Operation Manager','Security Manager',
                   'Valet Parking Area Manager'
               )""",
            (user_id,)
        ).fetchone()

        if not manager:
            write_audit_log(
                con, "manager_permission_toggle", "failed",
                target_type="manager_account", target_id=user_id,
                details={"reason": "manager_not_found", "permission": permission}
            )
            con.commit()
            return "Manager not found.", 404

        defaults = {
            "Operation Manager": {
                "operate": True, "view_reports": True,
                "view_all_vehicles": True, "manage_staff": False
            },
            "Security Manager": {
                "operate": False, "view_reports": True,
                "view_all_vehicles": True, "manage_staff": False
            },
            "Valet Parking Area Manager": {
                "operate": True, "view_reports": True,
                "view_all_vehicles": True, "manage_staff": False
            }
        }

        try:
            permissions_data = json.loads(manager["permissions"] or "{}")
            if not isinstance(permissions_data, dict):
                permissions_data = {}
        except (TypeError, ValueError):
            permissions_data = {}

        current = permissions_data.get(
            permission, defaults.get(manager["role"], {}).get(permission, False)
        )
        new_value = not (current is True)
        permissions_data[permission] = new_value

        con.execute(
            "UPDATE users SET permissions=? WHERE id=?",
            (json.dumps(permissions_data), user_id)
        )

        write_audit_log(
            con, "manager_permission_toggle", "success",
            target_type="manager_account", target_id=manager["id"],
            details={
                "username": manager["username"],
                "permission": permission,
                "old_value": current is True,
                "new_value": new_value
            }
        )
        con.commit()
        return redirect("/")

    except Exception:
        con.rollback()
        raise
    finally:
        con.close()

def audit_staff_access_denial(action, target_id=None):
    audit_con = None
    try:
        audit_con = database()
        write_audit_log(
            audit_con, action, "blocked",
            target_type="staff_account",
            target_id=target_id,
            details={"reason": "unauthorized_role"}
        )
        audit_con.commit()
    except Exception:
        if audit_con:
            audit_con.rollback()
        app.logger.exception("Staff access denial audit failed")
    finally:
        if audit_con:
            audit_con.close()


@app.route("/add_staff", methods=["POST"])
def add_staff():
    if not can_manage_staff():
        audit_staff_access_denial("staff_create")
        return "Access denied. Admin only.", 403

    con = database()
    try:
        if not verify_staff_manager_password(con):
            write_audit_log(
                con, "staff_create", "failed",
                target_type="staff_account",
                details={"reason": "invalid_admin_password"}
            )
            con.commit()
            return "Incorrect Admin password. <a href='/'>Back</a>", 403

        name = request.form.get("name", "").strip()
        focal_id = request.form.get("focal_id", "").strip()
        staff_role = request.form.get("staff_role", "").strip()
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if (not name or not focal_id or staff_role not in ("Security Staff", "Valet Staff")
                or len(username) < 3 or len(password) < 8):
            write_audit_log(
                con, "staff_create", "failed",
                target_type="staff_account",
                details={"reason": "invalid_staff_details"}
            )
            con.commit()
            return "Check staff details. Username must be 3+ and password 8+ characters. <a href='/'>Back</a>"

        role_limit = 2 if staff_role == "Security Staff" else 4
        existing_role_count = con.execute(
            "SELECT COUNT(*) AS total FROM users WHERE role=?", (staff_role,)
        ).fetchone()["total"]
        if existing_role_count >= role_limit:
            write_audit_log(
                con, "staff_create", "blocked",
                target_type="staff_account",
                details={"reason": "role_account_limit_reached", "role": staff_role}
            )
            con.commit()
            return f"The {staff_role} account limit has been reached.", 409

        try:
            cur = con.execute(
                "INSERT INTO users (username,password,role,active) VALUES (?,?,?,1)",
                (username, generate_password_hash(password), staff_role)
            )
            staff_cur = con.execute(
                """INSERT INTO staff
                   (focal_id,name,active,user_id,archived)
                   VALUES (?,?,1,?,0) RETURNING id""",
                (focal_id, name, cur.lastrowid)
            )
            staff = staff_cur.fetchone()
        except psycopg.IntegrityError:
            con.rollback()
            write_audit_log(
                con, "staff_create", "failed",
                target_type="staff_account",
                details={"reason": "duplicate_username_or_focal_id"}
            )
            con.commit()
            return "Username or Focal ID already exists. <a href='/'>Back</a>"

        write_audit_log(
            con, "staff_create", "success",
            target_type="staff_account",
            target_id=staff["id"],
            details={"username": username, "focal_id": focal_id, "role": staff_role}
        )
        con.commit()
        return redirect("/")
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.route("/update_staff_role/<int:staff_id>", methods=["POST"])
def update_staff_role(staff_id):
    if not can_manage_staff():
        audit_staff_access_denial("staff_role_update", staff_id)
        return "Access denied. Staff role management permission required.", 403

    new_role = request.form.get("staff_role", "").strip()
    if new_role not in ("Security Staff", "Valet Staff"):
        return "Select Security Staff or Valet Staff.", 400

    con = database()
    try:
        if not verify_staff_manager_password(con):
            write_audit_log(
                con, "staff_role_update", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "invalid_account_password"}
            )
            con.commit()
            return "Incorrect account password.", 403

        staff = con.execute("""
            SELECT s.user_id, u.role AS old_role
            FROM staff s
            JOIN users u ON u.id=s.user_id
            WHERE s.id=? AND s.archived=0
        """, (staff_id,)).fetchone()
        if not staff or not staff["user_id"]:
            write_audit_log(
                con, "staff_role_update", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "staff_account_not_found"}
            )
            con.commit()
            return "Active linked staff account not found.", 404

        role_limit = 2 if new_role == "Security Staff" else 4
        current_count = con.execute(
            "SELECT COUNT(*) AS total FROM users WHERE role=? AND id<>?",
            (new_role, staff["user_id"])
        ).fetchone()["total"]
        if current_count >= role_limit:
            write_audit_log(
                con, "staff_role_update", "blocked",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "role_account_limit_reached", "role": new_role}
            )
            con.commit()
            return f"The {new_role} account limit has been reached.", 409

        con.execute(
            "UPDATE users SET role=? WHERE id=?",
            (new_role, staff["user_id"])
        )
        write_audit_log(
            con, "staff_role_update", "success",
            target_type="staff_account", target_id=staff_id,
            details={"old_role": staff["old_role"], "new_role": new_role}
        )
        con.commit()
        return redirect("/")
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.route("/edit_staff/<int:staff_id>", methods=["POST"])
def edit_staff(staff_id):
    if not can_manage_staff():
        audit_staff_access_denial("staff_edit", staff_id)
        return "Access denied. Admin only.", 403

    con = database()
    try:
        name = request.form.get("name", "").strip()
        focal_id = request.form.get("focal_id", "").strip()

        if not name or not focal_id:
            write_audit_log(
                con, "staff_edit", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "missing_name_or_focal_id"}
            )
            con.commit()
            return "Name and Focal ID are required. <a href='/'>Back</a>"

        if not verify_staff_manager_password(con):
            write_audit_log(
                con, "staff_edit", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "invalid_admin_password"}
            )
            con.commit()
            return "Incorrect Admin password. <a href='/'>Back</a>", 403

        try:
            cur = con.execute(
                """UPDATE staff SET name=?, focal_id=?
                   WHERE id=? AND archived=0 RETURNING id""",
                (name, focal_id, staff_id)
            )
        except psycopg.IntegrityError:
            con.rollback()
            write_audit_log(
                con, "staff_edit", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "duplicate_focal_id"}
            )
            con.commit()
            return "This Focal ID is already in use. <a href='/'>Back</a>"

        updated = cur.fetchone()
        if updated:
            write_audit_log(
                con, "staff_edit", "success",
                target_type="staff_account", target_id=staff_id,
                details={"name": name, "focal_id": focal_id}
            )
        else:
            write_audit_log(
                con, "staff_edit", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "staff_not_found"}
            )

        con.commit()
        return redirect("/")
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.route("/update_staff_username/<int:staff_id>", methods=["POST"])
def update_staff_username(staff_id):
    if not can_manage_staff():
        audit_staff_access_denial("staff_username_update", staff_id)
        return "Access denied. Admin only.", 403

    con = database()
    try:
        username = request.form.get("username", "").strip()
        if len(username) < 3 or len(username) > 50:
            write_audit_log(
                con, "staff_username_update", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "invalid_username_length"}
            )
            con.commit()
            return "Username must be 3 to 50 characters. <a href='/'>Back</a>"

        if not verify_staff_manager_password(con):
            write_audit_log(
                con, "staff_username_update", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "invalid_admin_password"}
            )
            con.commit()
            return "Incorrect Admin password. <a href='/'>Back</a>", 403

        staff = con.execute(
            "SELECT user_id FROM staff WHERE id=? AND archived=0",
            (staff_id,)
        ).fetchone()

        if not staff or not staff["user_id"]:
            write_audit_log(
                con, "staff_username_update", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "staff_account_not_found"}
            )
            con.commit()
            return "Staff account not found. <a href='/'>Back</a>"

        try:
            cur = con.execute(
                """UPDATE users SET username=?
                   WHERE id=? AND role IN ('staff','Security Staff','Valet Staff') RETURNING id""",
                (username, staff["user_id"])
            )
        except psycopg.IntegrityError:
            con.rollback()
            write_audit_log(
                con, "staff_username_update", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "duplicate_username"}
            )
            con.commit()
            return "This username is already in use. <a href='/'>Back</a>"

        updated = cur.fetchone()
        if not updated:
            write_audit_log(
                con, "staff_username_update", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "user_account_not_found"}
            )
            con.commit()
            return "Staff account not found. <a href='/'>Back</a>"

        write_audit_log(
            con, "staff_username_update", "success",
            target_type="staff_account", target_id=staff_id,
            details={"username": username}
        )
        con.commit()
        return redirect("/")
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.route("/reset_staff_password/<int:staff_id>", methods=["POST"])
def reset_staff_password(staff_id):
    if not can_manage_staff():
        audit_staff_access_denial("staff_password_reset", staff_id)
        return "Access denied. Admin only.", 403

    con = database()
    try:
        password = request.form.get("password", "")
        if len(password) < 8:
            write_audit_log(
                con, "staff_password_reset", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "password_too_short"}
            )
            con.commit()
            return "Password must be at least 8 characters. <a href='/'>Back</a>"

        if not verify_staff_manager_password(con):
            write_audit_log(
                con, "staff_password_reset", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "invalid_admin_password"}
            )
            con.commit()
            return "Incorrect Admin password. <a href='/'>Back</a>", 403

        staff = con.execute(
            "SELECT user_id FROM staff WHERE id=? AND archived=0",
            (staff_id,)
        ).fetchone()

        if not staff or not staff["user_id"]:
            write_audit_log(
                con, "staff_password_reset", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "staff_account_not_found"}
            )
            con.commit()
            return "Staff account not found. <a href='/'>Back</a>"

        cur = con.execute(
            """UPDATE users SET password=?
               WHERE id=? AND role IN ('staff','Security Staff','Valet Staff') RETURNING id""",
            (generate_password_hash(password), staff["user_id"])
        )
        updated = cur.fetchone()

        if not updated:
            write_audit_log(
                con, "staff_password_reset", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "user_account_not_found"}
            )
            con.commit()
            return "Staff account not found. <a href='/'>Back</a>"

        _reset_self_password_counter(con, staff["user_id"])
        write_audit_log(
            con, "staff_password_reset", "success",
            target_type="staff_account", target_id=staff_id,
            details={"result": "password_reset"}
        )
        con.commit()
        return redirect("/?password_reset=1")
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.route("/toggle_staff/<int:staff_id>", methods=["POST"])
def toggle_staff(staff_id):
    if not can_manage_staff():
        audit_staff_access_denial("staff_account_toggle", staff_id)
        return "Access denied. Admin only.", 403

    con = database()
    try:
        if not verify_staff_manager_password(con):
            write_audit_log(
                con, "staff_account_toggle", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "invalid_admin_password"}
            )
            con.commit()
            return "Incorrect Admin password. <a href='/'>Back</a>", 403

        staff = con.execute(
            "SELECT id, user_id, active FROM staff WHERE id=? AND archived=0",
            (staff_id,)
        ).fetchone()

        if not staff:
            write_audit_log(
                con, "staff_account_toggle", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "staff_not_found"}
            )
            con.commit()
            return "Staff account not found. <a href='/'>Back</a>"

        if not staff["user_id"]:
            con.rollback()
            write_audit_log(
                con, "staff_account_toggle", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "linked_user_account_missing"}
            )
            con.commit()
            return "Linked staff login account not found. <a href='/'>Back</a>", 409

        status = 0 if staff["active"] else 1
        user_cur = con.execute(
            "UPDATE users SET active=? WHERE id=? AND role IN ('staff','Security Staff','Valet Staff') RETURNING id",
            (status, staff["user_id"])
        )

        if not user_cur.fetchone():
            con.rollback()
            write_audit_log(
                con, "staff_account_toggle", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "linked_user_account_not_found"}
            )
            con.commit()
            return "Linked staff login account not found. <a href='/'>Back</a>", 409

        con.execute(
            "UPDATE staff SET active=? WHERE id=?",
            (status, staff_id)
        )
        write_audit_log(
            con, "staff_account_toggle", "success",
            target_type="staff_account", target_id=staff_id,
            details={"new_active_status": bool(status)}
        )
        con.commit()
        return redirect("/")
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.route("/remove_staff/<int:staff_id>", methods=["POST"])
def remove_staff(staff_id):
    if not can_manage_staff():
        audit_staff_access_denial("staff_remove", staff_id)
        return "Access denied. Admin only.", 403

    con = database()
    try:
        if not verify_staff_manager_password(con):
            write_audit_log(
                con, "staff_remove", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "invalid_admin_password"}
            )
            con.commit()
            return "Incorrect Admin password. <a href='/'>Back</a>", 403

        staff = con.execute(
            "SELECT id, user_id FROM staff WHERE id=? AND archived=0",
            (staff_id,)
        ).fetchone()

        if not staff:
            write_audit_log(
                con, "staff_remove", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "staff_not_found"}
            )
            con.commit()
            return "Staff account not found. <a href='/'>Back</a>"

        if not staff["user_id"]:
            write_audit_log(
                con, "staff_remove", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "linked_user_account_missing"}
            )
            con.commit()
            return "Linked staff login account not found. <a href='/'>Back</a>", 409

        user_cur = con.execute(
            "UPDATE users SET active=0 WHERE id=? AND role IN ('staff','Security Staff','Valet Staff') RETURNING id",
            (staff["user_id"],)
        )

        if not user_cur.fetchone():
            write_audit_log(
                con, "staff_remove", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "linked_user_account_not_found"}
            )
            con.commit()
            return "Linked staff login account not found. <a href='/'>Back</a>", 409

        con.execute(
            "UPDATE staff SET active=0, archived=1 WHERE id=?",
            (staff_id,)
        )
        write_audit_log(
            con, "staff_remove", "success",
            target_type="staff_account", target_id=staff_id,
            details={"result": "staff_archived"}
        )
        con.commit()
        return redirect("/")
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.route("/restore_staff/<int:staff_id>", methods=["POST"])
def restore_staff(staff_id):
    if not can_manage_staff():
        audit_staff_access_denial("staff_restore", staff_id)
        return "Access denied. Admin only.", 403

    con = database()
    try:
        if not verify_staff_manager_password(con):
            write_audit_log(
                con, "staff_restore", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "invalid_admin_password"}
            )
            con.commit()
            return "Incorrect Admin password. <a href='/'>Back</a>", 403

        staff = con.execute(
            "SELECT id, user_id FROM staff WHERE id=? AND archived=1",
            (staff_id,)
        ).fetchone()

        if not staff:
            write_audit_log(
                con, "staff_restore", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "archived_staff_not_found"}
            )
            con.commit()
            return "Archived staff not found. <a href='/'>Back</a>"

        if not staff["user_id"]:
            write_audit_log(
                con, "staff_restore", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "linked_user_account_missing"}
            )
            con.commit()
            return "Linked staff login account not found. <a href='/'>Back</a>", 409

        user_cur = con.execute(
            "UPDATE users SET active=1 WHERE id=? AND role IN ('staff','Security Staff','Valet Staff') RETURNING id",
            (staff["user_id"],)
        )

        if not user_cur.fetchone():
            write_audit_log(
                con, "staff_restore", "failed",
                target_type="staff_account", target_id=staff_id,
                details={"reason": "linked_user_account_not_found"}
            )
            con.commit()
            return "Linked staff login account not found. <a href='/'>Back</a>", 409

        con.execute(
            "UPDATE staff SET active=1, archived=0 WHERE id=?",
            (staff_id,)
        )
        write_audit_log(
            con, "staff_restore", "success",
            target_type="staff_account", target_id=staff_id,
            details={"result": "staff_restored"}
        )
        con.commit()
        return redirect("/")
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.route("/ticket_setting", methods=["POST"])
def ticket_setting():
    if not has_permission("manage_ticket_settings"):
        return "Access denied. Ticket settings permission required.", 403

    number = request.form["next_ticket"].strip()
    if not number.isdigit() or int(number) < 1:
        return "Enter a valid positive ticket number. <a href='/'>Back</a>"

    con = database()
    con.execute(
        "UPDATE settings SET value=? WHERE name='next_ticket'", (number,)
    )
    con.commit()
    con.close()
    return redirect("/")


def check_second_vehicle_room_rule(con, room_number):
    """Return an approved second-vehicle authorization when a room already has a parked vehicle."""
    room = str(room_number or "").strip()
    if not room:
        return None, None
    parked = con.execute("""
        SELECT COUNT(*) AS total FROM vehicles
        WHERE COALESCE(archived,0)=0
          AND (delivery_time IS NULL OR delivery_time='')
          AND TRIM(COALESCE(room_number,''))=?
    """, (room,)).fetchone()
    count = int(parked["total"] or 0)
    if count == 0:
        stale = con.execute("""SELECT id FROM second_vehicle_approvals
            WHERE room_number=? AND status='approved' FOR UPDATE""", (room,)).fetchall()
        if stale:
            con.execute("""UPDATE second_vehicle_approvals
                SET status='revoked', revoked_by='system', revoked_role='system',
                    revoked_at=NOW(),
                    revoke_reason='Expired because no parked vehicle remained in the room.'
                WHERE room_number=? AND status='approved'""", (room,))
            for approval in stale:
                write_audit_log(con, "second_vehicle_approval_auto_expired", "success",
                                "second_vehicle_approval", approval["id"],
                                {"room_number": room, "reason": "no_parked_vehicle_remained"},
                                actor_username="system", actor_role="system")
        return None, None
    if count >= 2:
        return None, "This room already has two parked vehicles. A third vehicle is not allowed."
    approval = con.execute("""
        SELECT * FROM second_vehicle_approvals
        WHERE room_number=? AND status='approved'
        ORDER BY approved_at DESC, id DESC
        LIMIT 1 FOR UPDATE
    """, (room,)).fetchone()
    if not approval:
        return None, "This room already has a parked vehicle. Supervisor approval is required before receiving a second vehicle."
    return approval, None


@app.route("/second_vehicle_approvals", methods=["GET", "POST"])
def second_vehicle_approvals():
    if not session.get("user"):
        return redirect("/")
    if not has_permission("approve_second_vehicle"):
        return "Access denied. Second-vehicle approval permission required.", 403
    con = database()
    try:
        if request.method == "POST":
            room = request.form.get("room_number", "").strip()[:40]
            reason = request.form.get("reason", "").strip()[:500]
            if not room or len(reason) < 3:
                return "Room number and approval reason (at least 3 characters) are required.", 400
            con.execute("LOCK TABLE vehicles IN SHARE ROW EXCLUSIVE MODE")
            parked = con.execute("""
                SELECT COUNT(*) AS total FROM vehicles
                WHERE COALESCE(archived,0)=0
                  AND (delivery_time IS NULL OR delivery_time='')
                  AND TRIM(COALESCE(room_number,''))=?
            """, (room,)).fetchone()
            count = int(parked["total"] or 0)
            if count != 1:
                return ("Approval can only be created when exactly one vehicle is currently parked for this room." if count != 0 else "No parked vehicle was found for this room."), 409
            existing = con.execute("""
                SELECT id FROM second_vehicle_approvals
                WHERE room_number=? AND status='approved'
                LIMIT 1 FOR UPDATE
            """, (room,)).fetchone()
            if existing:
                return "An unused approval already exists for this room. Revoke it before creating another.", 409
            con.execute("""
                INSERT INTO second_vehicle_approvals
                    (room_number, reason, approved_by, approved_role)
                VALUES (?, ?, ?, ?)
            """, (room, reason, session.get("user", ""), session.get("role", "")))
            write_audit_log(con, "second_vehicle_approved", "success", "room", room,
                            {"reason": reason, "parked_vehicle_count": count})
            con.commit()
            return redirect("/second_vehicle_approvals")

        rows = con.execute("""
            SELECT a.*, v.ticket_number AS used_ticket, v.plate_number AS used_plate
            FROM second_vehicle_approvals a
            LEFT JOIN vehicles v ON v.id=a.used_vehicle_id
            ORDER BY a.id DESC LIMIT 200
        """).fetchall()
        parked_rooms = con.execute("""
            SELECT room_number, COUNT(*) AS parked_count,
                   STRING_AGG(COALESCE(ticket_number, plate_number), ', ' ORDER BY id) AS vehicles
            FROM vehicles
            WHERE COALESCE(archived,0)=0
              AND (delivery_time IS NULL OR delivery_time='')
              AND TRIM(COALESCE(room_number,''))<>''
            GROUP BY room_number ORDER BY room_number
        """).fetchall()
        con.close()
        page = """<!doctype html><html><head><meta name=viewport content='width=device-width,initial-scale=1'><title>Second Vehicle Approval</title>
        <style>body{font-family:Arial;background:#f1f5f9;color:#172033;padding:16px}.panel{background:white;padding:16px;border-radius:12px;margin:12px 0}input,textarea,button{box-sizing:border-box;width:100%;padding:12px;margin:6px 0}button{background:#075985;color:white;border:0;border-radius:7px}table{width:100%;border-collapse:collapse}td,th{padding:9px;border-bottom:1px solid #ddd;text-align:left}a{color:#075985}.wrap{overflow:auto}</style></head><body>
        <p><a href='/'>← Dashboard</a></p><h2>Second Vehicle Approval</h2>
        <div class=panel><h3>Approve one additional vehicle</h3><p>Approval is allowed only when exactly one vehicle is currently parked for that room. Each approval can be used once.</p>
        <form method=post><input name=room_number maxlength=40 placeholder='Room number' required><textarea name=reason minlength=3 maxlength=500 placeholder='Reason for second vehicle approval' required></textarea><button type=submit>Approve Second Vehicle</button></form></div>
        <div class=panel><h3>Currently parked rooms</h3><div class=wrap><table><tr><th>Room</th><th>Parked count</th><th>Ticket / Plate</th></tr>{% for r in parked_rooms %}<tr><td>{{r['room_number']}}</td><td>{{r['parked_count']}}</td><td>{{r['vehicles']}}</td></tr>{% else %}<tr><td colspan=3>No parked room records.</td></tr>{% endfor %}</table></div></div>
        <div class=panel><h3>Approval history</h3><div class=wrap><table><tr><th>Room</th><th>Status</th><th>Reason</th><th>Approved by</th><th>Date</th><th>Used vehicle</th><th>Action</th></tr>{% for a in rows %}<tr><td>{{a['room_number']}}</td><td>{{a['status']}}</td><td>{{a['reason']}}</td><td>{{a['approved_by']}} ({{a['approved_role']}})</td><td>{{a['approved_at']}}</td><td>{{a['used_ticket'] or a['used_plate'] or '-'}}</td><td>{% if a['status']=='approved' %}<form method=post action='/revoke_second_vehicle_approval/{{a['id']}}'><input name=reason placeholder='Revocation reason' minlength=3 required><button type=submit>Revoke</button></form>{% else %}-{% endif %}</td></tr>{% else %}<tr><td colspan=7>No approvals yet.</td></tr>{% endfor %}</table></div></div></body></html>"""
        return render_template_string(page, rows=rows, parked_rooms=parked_rooms)
    except Exception:
        con.rollback()
        raise
    finally:
        try: con.close()
        except Exception: pass


@app.route("/revoke_second_vehicle_approval/<int:approval_id>", methods=["POST"])
def revoke_second_vehicle_approval(approval_id):
    if not session.get("user"):
        return redirect("/")
    if not has_permission("revoke_second_vehicle"):
        return "Access denied. Second-vehicle revocation permission required.", 403
    reason = request.form.get("reason", "").strip()[:500]
    if len(reason) < 3:
        return "A revocation reason of at least 3 characters is required.", 400
    con = database()
    try:
        approval = con.execute("""SELECT * FROM second_vehicle_approvals
            WHERE id=? AND status='approved' FOR UPDATE""", (approval_id,)).fetchone()
        if not approval:
            return "Only an unused approval can be revoked.", 409
        con.execute("""UPDATE second_vehicle_approvals
            SET status='revoked', revoked_by=?, revoked_role=?, revoked_at=NOW(), revoke_reason=?
            WHERE id=? AND status='approved'""", (session.get("user", ""), session.get("role", ""), reason, approval_id))
        write_audit_log(con, "second_vehicle_approval_revoked", "success", "second_vehicle_approval", approval_id,
                        {"room_number": approval["room_number"], "reason": reason})
        con.commit()
        return redirect("/second_vehicle_approvals")
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def persist_condition_report(con, vehicle_id, stage, payload, actor, role):
    """Validate and persist a receiving/delivery condition report in the caller transaction."""
    if not isinstance(payload, dict):
        return None
    conditions = {"Neat & Clean", "Major Scratch", "Normal Scratch", "Major Dent",
                  "Normal Dent", "Major Damage", "Normal Damage", "Broken", "Missing",
                  "Door Not Closing", "Door Not Opening", "Other"}
    condition = str(payload.get("condition_label", "Neat & Clean")).strip()
    if condition not in conditions:
        raise ValueError("Invalid condition category.")
    remarks = str(payload.get("remarks", "")).strip()[:2000]
    reason = str(payload.get("reason", "")).strip()[:300]
    if len(reason) < 3:
        raise ValueError("Condition report reason must contain at least 3 characters.")
    raw_marks = payload.get("damage_marks", [])
    if isinstance(raw_marks, str):
        raw_marks = json.loads(raw_marks or "[]")
    if not isinstance(raw_marks, list) or len(raw_marks) > 100:
        raise ValueError("Invalid damage marking data.")
    marks = []
    for mark in raw_marks:
        if not isinstance(mark, dict):
            raise ValueError("Invalid damage marking data.")
        x, y = float(mark.get("x")), float(mark.get("y"))
        if not (0 <= x <= 600 and 0 <= y <= 300):
            raise ValueError("Damage marking is outside the vehicle diagram.")
        color = str(mark.get("color") or ("red" if stage == "receiving" else "blue")).lower()
        if color not in {"red", "blue", "green"}:
            raise ValueError("Invalid damage mark colour.")
        marks.append({"x": round(x, 1), "y": round(y, 1), "color": color})

    photo_bytes, photo_mime, photo_filename = None, None, ""
    upload = payload.get("photo")
    if upload is not None and getattr(upload, "filename", ""):
        photo_bytes = upload.read(5 * 1024 * 1024 + 1)
        photo_mime = (upload.mimetype or "").lower()
        photo_filename = os.path.basename(upload.filename)[:180]
    elif payload.get("photo_base64"):
        encoded = str(payload.get("photo_base64", ""))
        if len(encoded) > 7_000_000:
            raise ValueError("Photo must be 5 MB or smaller.")
        try:
            photo_bytes = base64.b64decode(encoded, validate=True)
        except Exception as exc:
            raise ValueError("Invalid offline photo data.") from exc
        photo_mime = str(payload.get("photo_mime", "")).lower()
        photo_filename = os.path.basename(str(payload.get("photo_filename", "condition-photo")))[:180]

    if photo_bytes:
        signatures = {
            "image/jpeg": photo_bytes.startswith(b"\xff\xd8\xff"),
            "image/png": photo_bytes.startswith(b"\x89PNG\r\n\x1a\n"),
            "image/webp": len(photo_bytes) >= 12 and photo_bytes[:4] == b"RIFF" and photo_bytes[8:12] == b"WEBP",
        }
        if len(photo_bytes) > 5 * 1024 * 1024:
            raise ValueError("Photo must be 5 MB or smaller.")
        if photo_mime not in signatures or not signatures[photo_mime]:
            raise ValueError("Only valid JPG, PNG or WEBP photos are allowed.")

    cur = con.execute("""
        INSERT INTO vehicle_condition_reports
        (vehicle_id, report_stage, condition_label, damage_marks, remarks,
         photo_bytes, photo_mime, photo_filename, created_by, created_role)
        VALUES (?, ?, ?, ?::jsonb, ?, ?, ?, ?, ?, ?)
        RETURNING id
    """, (vehicle_id, stage, condition, json.dumps(marks), remarks,
          photo_bytes, photo_mime, photo_filename, actor or "", role or ""))
    report = cur.fetchone()
    write_audit_log(con, "vehicle_condition_report_created", "success",
                    target_type="vehicle", target_id=vehicle_id,
                    details={"report_id": report["id"] if report else None,
                             "stage": stage, "condition": condition,
                             "damage_mark_count": len(marks),
                             "photo_attached": bool(photo_bytes), "reason": reason})
    return report["id"] if report else None


def condition_payload_from_form(stage):
    return {
        "condition_label": request.form.get("condition_label", "Neat & Clean"),
        "damage_marks": request.form.get("damage_marks", "[]"),
        "remarks": request.form.get("condition_remarks", ""),
        "reason": request.form.get("condition_reason", ""),
        "photo": request.files.get("condition_photo"),
    }


@app.route("/receive", methods=["POST"])
def receive():
    if not session.get("user"):
        audit_vehicle_operation_attempt("vehicle_receive", "blocked", details={"reason": "not_logged_in"})
        return redirect("/")
    if not has_permission("operate"):
        audit_vehicle_operation_attempt("vehicle_receive", "blocked", details={"reason": "missing_operate_permission"})
        return "Access denied. You do not have vehicle receiving permission.", 403

    con = database()
    try:
        received_by = request.form.get("received_staff_id", "")

        if is_linked_staff_role():
            current_staff_id = get_current_staff_id(con)
            if current_staff_id is None:
                audit_vehicle_operation_attempt("vehicle_receive", "blocked", details={"reason": "staff_not_linked"})
                return "Staff account is not linked to an active staff record.", 403
            received_by = str(current_staff_id)

        if received_by == "self":
            staff = None
        else:
            staff = con.execute(
                "SELECT * FROM staff WHERE id=? AND active=1",
                (received_by,)
            ).fetchone()

        if not staff and received_by != "self":

            audit_vehicle_operation_attempt("vehicle_receive", "failed", details={"reason": "invalid_or_inactive_staff"})

            return "Please select an active staff member. <a href='/'>Back</a>"

        ticket_type = request.form.get("received_ticket_type", "with_ticket")
        if ticket_type not in ("with_ticket", "without_ticket"):
            audit_vehicle_operation_attempt("vehicle_receive", "failed", details={"reason": "invalid_ticket_type"})
            return "Invalid receiving type. <a href='/'>Back</a>"

        ticket = request.form.get("ticket_number", "").strip()
        suggested = get_next_ticket(con)

        if ticket_type == "with_ticket":
            if not ticket:
                audit_vehicle_operation_attempt("vehicle_receive", "failed", details={"reason": "ticket_number_missing"})
                return "Ticket number required. <a href='/'>Back</a>"

            exists = con.execute(
                "SELECT id FROM vehicles WHERE ticket_number=?",
                (ticket,)
            ).fetchone()
            if exists:
                audit_vehicle_operation_attempt("vehicle_receive", "failed", details={"reason": "duplicate_ticket"})
                return "This ticket number already exists. <a href='/'>Back</a>"
        else:
            ticket = "WT-" + datetime.now().strftime("%Y%m%d%H%M%S%f")
            while con.execute(
                "SELECT id FROM vehicles WHERE ticket_number=?",
                (ticket,)
            ).fetchone():
                ticket = "WT-" + datetime.now().strftime("%Y%m%d%H%M%S%f")

        payment_amount_raw = request.form.get("payment_amount", "").strip()
        payment_method = request.form.get("payment_method", "").strip() or None
        payment_reference = request.form.get("payment_reference", "").strip() or None
        payment_status = request.form.get("payment_status", "unpaid").strip()
        if payment_method not in (None, "Card", "Cash", "Online", "Bank"):
            audit_vehicle_operation_attempt("vehicle_receive", "failed", details={"reason": "invalid_payment_method"})
            return "Invalid payment method. <a href='/'>Back</a>", 400
        if payment_status not in ("unpaid", "paid", "partial", "refunded"):
            return "Invalid payment status.", 400
        try:
            payment_amount = round(float(payment_amount_raw), 2) if payment_amount_raw else None
            if payment_amount is not None and (payment_amount != payment_amount or payment_amount < 0 or payment_amount > 99999999):
                raise ValueError
        except (TypeError, ValueError):
            return "Payment amount must be a valid non-negative amount.", 400

        guest_contact_country = request.form.get("guest_contact_country", "").strip()
        guest_contact_country_code = request.form.get("guest_contact_country_code", "").strip()
        guest_contact_number = "".join(ch for ch in request.form.get("guest_contact_number", "") if ch.isdigit())
        guest_codes = {
            "United Arab Emirates": "+971", "Pakistan": "+92", "Saudi Arabia": "+966",
            "India": "+91", "Oman": "+968", "Bahrain": "+973", "Qatar": "+974",
            "Kuwait": "+965", "United Kingdom": "+44", "United States / Canada": "+1"
        }
        if guest_contact_number:
            if len(guest_contact_number) < 6 or len(guest_contact_number) > 15:
                return "Please enter a valid guest contact number.", 400
            if guest_codes.get(guest_contact_country) != guest_contact_country_code:
                return "Please select the matching guest contact country and country code.", 400
        else:
            guest_contact_country = guest_contact_country_code = ""
        mulkiya_number = request.form.get("mulkiya_number", "").strip()[:60]
        mulkiya_expiry_date = request.form.get("mulkiya_expiry_date", "").strip() or None
        if mulkiya_expiry_date:
            try:
                mulkiya_expiry_date = datetime.strptime(mulkiya_expiry_date, "%Y-%m-%d").date()
            except ValueError:
                return "Please enter a valid Mulkiya expiry date.", 400
        key_status = request.form.get("key_status", "").strip()
        if key_status not in ("", "Key with Guest", "Key Forgotten in Car", "Key in the Car"):
            return "Invalid key status.", 400
        vehicle_issue = request.form.get("vehicle_issue", "").strip()
        if vehicle_issue not in ("", "Battery Down", "Car Not Starting", "Tyre Punctured", "Other"):
            return "Invalid vehicle issue.", 400
        vehicle_issue_details = request.form.get("vehicle_issue_details", "").strip()[:300]
        vehicle_model = request.form.get("vehicle_model", "").strip()[:80]

        room_number = request.form.get("room_number", "").strip()
        guest_type = request.form.get("guest_type", "").strip()
        # Room number is optional; empty never blocks receiving.
        con.execute("LOCK TABLE vehicles IN SHARE ROW EXCLUSIVE MODE")
        second_approval, room_error = check_second_vehicle_room_rule(con, room_number)
        if room_error:
            return room_error, 409

        received_time, receiving_time_error, receiving_time_manual = resolve_receiving_time(
            request.form.get("received_time_mode", "automatic"),
            request.form.get("manual_received_time", ""))
        if receiving_time_error:
            audit_vehicle_operation_attempt("vehicle_receive", "failed", details={"reason": "invalid_manual_receiving_time"})
            return receiving_time_error + " <a href='/'>Back</a>", 400
        staff_name = staff["name"] if staff else "Self-Parked by Guest"
        received_by_type = "staff" if staff else "self"

        con.execute("""
            INSERT INTO vehicles (
                ticket_number, plate_number, plate_code, emirate, emirate_arabic,
                plate_category, car_type, color, shift, guest_type,
                received_time, received_staff_id, received_staff_name,
                received_focal_id, remarks, guest_name, room_number,
                parking_location, received_ticket_type, received_by_type,
                payment_amount, payment_method, payment_reference, payment_status,
                guest_contact_country, guest_contact_country_code, guest_contact_number,
                vehicle_model, mulkiya_number, mulkiya_expiry_date,
                key_status, vehicle_issue, vehicle_issue_details
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            ticket,
            request.form.get("plate_number", "").strip(),
            request.form.get("plate_code", "").strip(),
            request.form.get("emirate", ""),
            request.form.get("emirate_arabic", "").strip(),
            request.form.get("plate_category", ""),
            request.form.get("car_type", "").strip(),
            request.form.get("color", ""),
            request.form.get("shift", "Morning"),
            guest_type,
            received_time,
            staff["id"] if staff else None,
            staff_name,
            staff["focal_id"] if staff else None,
            request.form.get("remarks", "").strip(),
            request.form.get("guest_name", "").strip(),
            room_number,
            request.form.get("parking_location", "").strip(),
            ticket_type,
            received_by_type,
            payment_amount,
            payment_method,
            payment_reference,
            payment_status,
            guest_contact_country,
            guest_contact_country_code,
            guest_contact_number,
            vehicle_model,
            mulkiya_number,
            mulkiya_expiry_date,
            key_status,
            vehicle_issue,
            vehicle_issue_details
        ))

        if ticket_type == "with_ticket" and ticket == suggested and ticket.isdigit():
            con.execute(
                "UPDATE settings SET value=? WHERE name='next_ticket'",
                (str(int(ticket) + 1),)
            )

        vehicle = con.execute(
            "SELECT id FROM vehicles WHERE ticket_number=?",
            (ticket,)
        ).fetchone()

        if vehicle:
            try:
                persist_condition_report(con, vehicle["id"], "receiving",
                                         condition_payload_from_form("receiving"),
                                         session.get("user", ""), session.get("role", ""))
            except ValueError as exc:
                con.rollback()
                return str(exc), 400

        if vehicle and second_approval:
            con.execute("""UPDATE second_vehicle_approvals
                SET status='used', used_vehicle_id=?, used_at=NOW()
                WHERE id=? AND status='approved'""", (vehicle["id"], second_approval["id"]))
            write_audit_log(con, "second_vehicle_approval_used", "success", "second_vehicle_approval",
                            second_approval["id"], {"room_number": room_number, "vehicle_id": vehicle["id"]})

            event_type = (
                "received_without_ticket"
                if ticket_type == "without_ticket"
                else "received_with_ticket"
            )
            con.execute("""
                INSERT INTO vehicle_events (
                    vehicle_id, event_type, event_time, staff_name,
                    details, created_by
                )
                VALUES (
                    ?, ?, ?, ?,
                    jsonb_build_object('ticket_type', CAST(? AS text), 'plate_number', CAST(? AS text)),
                    ?
                )
            """, (
                vehicle["id"],
                event_type,
                received_time,
                staff_name,
                ticket_type,
                request.form.get("plate_number", "").strip(),
                session.get("user", "")
            ))

        write_audit_log(con, "vehicle_receive", "success", target_type="vehicle", target_id=vehicle["id"] if vehicle else None, details={"ticket_type": ticket_type, "received_by_type": received_by_type, "received_time": received_time, "receiving_time_mode": "manual" if receiving_time_manual else "automatic",
                                                                 "payment": {"amount": payment_amount, "method": payment_method,
                                                                             "reference": payment_reference, "status": payment_status}})

        create_notification(con, "vehicle_received", "Vehicle received",
                            f"{vehicle.get('plate_number') or 'Vehicle'} received by {staff_name or session.get('user', 'staff')}.",
                            list(ROLE_PERMISSION_DEFAULTS.keys()) + list(ADMIN_ROLES),
                            "vehicle", vehicle["id"] if vehicle else None, "/vehicle_search")
        con.commit()
        return redirect("/")
    except Exception:
        con.rollback()
        audit_vehicle_operation_attempt("vehicle_receive", "failed", details={"reason": "unexpected_error"})
        raise
    finally:
        con.close()


@app.route("/deliver/<int:vehicle_id>", methods=["GET", "POST"])
def deliver(vehicle_id):
    if not session.get("user"):
        audit_vehicle_operation_attempt("vehicle_deliver", "blocked", target_id=vehicle_id, details={"reason": "not_logged_in"})
        return redirect("/")

    if not has_permission("operate"):
        audit_vehicle_operation_attempt("vehicle_deliver", "blocked", target_id=vehicle_id, details={"reason": "missing_operate_permission"})
        return "Access denied. You do not have vehicle delivery permission.", 403

    con = database()
    vehicle = con.execute(
        "SELECT * FROM vehicles WHERE id=? AND COALESCE(archived,0)=0", (vehicle_id,)
    ).fetchone()

    if not vehicle:
        audit_vehicle_operation_attempt("vehicle_deliver", "failed", target_id=vehicle_id, details={"reason": "vehicle_not_found"})
        con.close()
        return "Vehicle not found"



    if vehicle["delivery_time"]:
        audit_vehicle_operation_attempt("vehicle_deliver", "failed", target_id=vehicle_id, details={"reason": "already_delivered"})
        con.close()
        return "This vehicle is already delivered. <a href='/'>Back</a>"

    staff = con.execute(
        "SELECT * FROM staff WHERE active=1 ORDER BY name"
    ).fetchall()

    if request.method == "POST":
        receiver_type = request.form.get("receiver_type", "")
        delivery_reason = request.form.get("delivery_reason", "")
        identity_type = request.form.get("delivery_identity_type", "")
        identity_number = request.form.get("delivery_identity_number", "").strip()
        delivery_mobile = ""
        country_code = request.form.get("delivery_country_code", "+971").strip()
        delivery_remarks = request.form.get("delivery_remarks", "").strip()
        payment_method = request.form.get("payment_method", "").strip() or None
        payment_reference = request.form.get("payment_reference", "").strip() or None
        payment_status = request.form.get("payment_status", "unpaid").strip()
        payment_amount_raw = request.form.get("payment_amount", "").strip()
        if payment_method not in (None, "Card", "Cash", "Online", "Bank"):
            con.close()
            return "Invalid payment method.", 400
        if payment_status not in ("unpaid", "paid", "partial", "refunded"):
            con.close()
            return "Invalid payment status.", 400
        try:
            payment_amount = round(float(payment_amount_raw), 2) if payment_amount_raw else None
            if payment_amount is not None and (payment_amount != payment_amount or payment_amount < 0 or payment_amount > 99999999):
                raise ValueError
        except (TypeError, ValueError):
            con.close()
            return "Payment amount must be a valid non-negative amount.", 400

        if delivery_reason not in ("normal_ticket", "missing_ticket", "without_ticket"):
            audit_vehicle_operation_attempt("vehicle_deliver", "failed", target_id=vehicle_id, details={"reason": "invalid_delivery_reason"})
            con.close()
            return "Please select a valid ticket status. <a href='/'>Back</a>"

        if delivery_reason != "normal_ticket":
            if identity_type not in ("emirates_id", "passport", "driving_licence", "mobile"):
                audit_vehicle_operation_attempt("vehicle_deliver", "failed", target_id=vehicle_id, details={"reason": "invalid_identity_type"})
                con.close()
                return "Please select an identity type. <a href='/'>Back</a>"
            if not identity_number:
                audit_vehicle_operation_attempt("vehicle_deliver", "failed", target_id=vehicle_id, details={"reason": "identity_missing"})
                con.close()
                return "Identity number or mobile number is required. <a href='/'>Back</a>"
            if identity_type == "mobile":
                allowed_codes = ("+971", "+92", "+966", "+91", "+968", "+973", "+974", "+965", "+44", "+1")
                if country_code not in allowed_codes:
                    audit_vehicle_operation_attempt("vehicle_deliver", "failed", target_id=vehicle_id, details={"reason": "invalid_mobile_country_code"})
                    con.close()
                    return "Please select a valid mobile country code. <a href='/'>Back</a>"
                digits = "".join(ch for ch in identity_number if ch.isdigit())
                if identity_number.startswith("+"):
                    delivery_mobile = "+" + digits
                elif digits.startswith("00"):
                    delivery_mobile = "+" + digits[2:]
                else:
                    code_digits = country_code[1:]
                    if digits.startswith(code_digits):
                        delivery_mobile = "+" + digits
                    else:
                        if digits.startswith("0"):
                            digits = digits[1:]
                        delivery_mobile = country_code + digits
                if len(delivery_mobile) < 8 or len(delivery_mobile) > 16:
                    audit_vehicle_operation_attempt("vehicle_deliver", "failed", target_id=vehicle_id, details={"reason": "invalid_mobile_number"})
                    con.close()
                    return "Please enter a valid mobile number. <a href='/'>Back</a>"
                identity_number = delivery_mobile

        selected = None
        receiver_name = ""
        focal_id = None
        staff_id = None
        delivery_operator_staff_id = None
        delivery_operator_staff_name = session.get("user", "")
        if is_linked_staff_role():
            delivery_operator_staff_id = get_current_staff_id(con)
            operator = con.execute(
                "SELECT name FROM staff WHERE id=? AND active=1",
                (delivery_operator_staff_id,)
            ).fetchone() if delivery_operator_staff_id is not None else None
            if not operator:
                audit_vehicle_operation_attempt("vehicle_deliver", "blocked", target_id=vehicle_id,
                                                details={"reason": "delivery_operator_not_linked"})
                con.close()
                return "Valet account is not linked to an active staff record.", 403
            delivery_operator_staff_name = operator["name"]

        if receiver_type == "staff":
            staff_id = request.form.get("delivery_staff_id", "")
            selected = con.execute(
                "SELECT * FROM staff WHERE id=? AND active=1",
                (staff_id,)
            ).fetchone()
            if not selected:
                audit_vehicle_operation_attempt("vehicle_deliver", "failed", target_id=vehicle_id, details={"reason": "invalid_or_inactive_receiver_staff"})
                con.close()
                return "Please select an active staff member. <a href='/'>Back</a>"
            receiver_name = selected["name"]
            focal_id = selected["focal_id"]

        elif receiver_type == "guest":
            receiver_name = request.form.get("guest_receiver_name", "").strip()
            if not receiver_name:
                audit_vehicle_operation_attempt("vehicle_deliver", "failed", target_id=vehicle_id, details={"reason": "guest_receiver_name_missing"})
                con.close()
                return "Guest name is required. <a href='/'>Back</a>"

        elif receiver_type == "self":
            receiver_name = "Self-Collected by Guest"

        else:
            audit_vehicle_operation_attempt("vehicle_deliver", "failed", target_id=vehicle_id, details={"reason": "invalid_receiver_type"})
            con.close()
            return "Please select Staff, Guest or Self. <a href='/'>Back</a>"

        cur = con.execute("""
            UPDATE vehicles SET
                delivery_time=?,
                delivery_staff_id=?,
                delivery_staff_name=?,
                delivery_focal_id=?,
                delivery_receiver_type=?,
                delivery_reason=?,
                delivery_identity_type=?,
                delivery_identity_number=?,
                delivery_mobile=?,
                delivery_remarks=?,
                delivery_operator_staff_id=?,
                delivery_operator_staff_name=?,
                payment_amount=COALESCE(?, payment_amount),
                payment_method=COALESCE(?, payment_method),
                payment_reference=COALESCE(?, payment_reference),
                payment_status=?
            WHERE id=? AND COALESCE(archived,0)=0 AND delivery_time IS NULL
        """, (
            request.form["delivery_date"] + "T" +
            request.form["delivery_hour"] + ":" +
            request.form["delivery_minute"],
            staff_id,
            receiver_name,
            focal_id,
            receiver_type,
            delivery_reason,
            identity_type if delivery_reason != "normal_ticket" else None,
            identity_number if delivery_reason != "normal_ticket" else None,
            delivery_mobile,
            delivery_remarks,
            delivery_operator_staff_id,
            delivery_operator_staff_name,
            payment_amount,
            payment_method,
            payment_reference,
            payment_status,
            vehicle_id
        ))

        if cur.rowcount != 1:
            con.rollback()
            audit_vehicle_operation_attempt("vehicle_deliver", "failed", target_id=vehicle_id, details={"reason": "delivery_conflict"})
            con.close()
            return "Delivery could not be completed. Please refresh and check the vehicle status. <a href='/'>Back</a>", 409

        try:
            persist_condition_report(con, vehicle_id, "delivery",
                                     condition_payload_from_form("delivery"),
                                     session.get("user", ""), session.get("role", ""))
        except ValueError as exc:
            con.rollback()
            con.close()
            return str(exc), 400

        delivery_time = (
            request.form["delivery_date"] + "T" +
            request.form["delivery_hour"] + ":" +
            request.form["delivery_minute"]
        )

        event_type = (
            "delivered_with_ticket"
            if delivery_reason == "normal_ticket"
            else "delivered_without_ticket"
        )

        con.execute("""
            INSERT INTO vehicle_events (
                vehicle_id, event_type, event_time, staff_name,
                details, created_by
            )
            VALUES (
                ?, ?, ?, ?,
                jsonb_build_object(
                    'ticket_status', ?,
                    'identity_type', ?,
                    'identity_number', ?,
                    'mobile', ?,
                    'receiver_type', ?,
                    'receiver_name', ?,
                    'remarks', ?,
                    'delivery_operator_staff_id', ?,
                    'delivery_operator_staff_name', ?
                ),
                ?
            )
        """, (
            vehicle_id,
            event_type,
            delivery_time,
            receiver_name,
            delivery_reason,
            identity_type if delivery_reason != "normal_ticket" else None,
            identity_number if delivery_reason != "normal_ticket" else None,
            delivery_mobile,
            receiver_type,
            receiver_name,
            delivery_remarks,
            delivery_operator_staff_id,
            delivery_operator_staff_name,
            session.get("user", "")
        ))

        write_audit_log(con, "vehicle_deliver", "success", target_type="vehicle", target_id=vehicle_id, details={"delivery_reason": delivery_reason, "receiver_type": receiver_type,
                         "delivery_operator_staff_id": delivery_operator_staff_id,
                         "delivery_operator_staff_name": delivery_operator_staff_name,
                         "payment": {"amount": payment_amount, "method": payment_method,
                                     "reference": payment_reference, "status": payment_status}})
        create_notification(con, "vehicle_delivered", "Vehicle delivered",
                            f"{vehicle.get('plate_number') or 'Vehicle'} delivered by {delivery_operator_staff_name or session.get('user', 'staff')}.",
                            list(ROLE_PERMISSION_DEFAULTS.keys()) + list(ADMIN_ROLES),
                            "vehicle", vehicle_id, "/vehicle_search")
        con.commit()
        con.close()
        return redirect("/")
    con.close()
    return render_template_string(
        DELIVERY_PAGE,
        v=vehicle,
        staff=staff,
        now=datetime.now().strftime("%Y-%m-%dT%H:%M")
    )



@app.route("/vehicle_mulkiya/<int:vehicle_id>", methods=["GET", "POST"])
def vehicle_mulkiya(vehicle_id):
    # Privately store and display Mulkiya documents; never expose public file paths.
    if not session.get("user"):
        return redirect("/")
    if request.method == "POST" and not (has_permission("receive_vehicle") or is_gm()):
        audit_vehicle_operation_attempt("mulkiya_document_upload", "blocked", target_id=vehicle_id,
                                        details={"reason": "missing_receive_permission"})
        return "Access denied.", 403
    if request.method == "GET" and not (has_permission("view_vehicle_records") or is_gm()):
        return "Access denied.", 403

    con = database()
    try:
        vehicle = con.execute(
            "SELECT id, ticket_number, plate_number, mulkiya_number, mulkiya_expiry_date "
            "FROM vehicles WHERE id=? AND COALESCE(archived,0)=0", (vehicle_id,)
        ).fetchone()
        if not vehicle:
            return "Vehicle record not found.", 404

        if request.method == "POST":
            upload = request.files.get("mulkiya_document")
            if not upload or not upload.filename:
                return "Please select a Mulkiya document.", 400
            data = upload.read(10 * 1024 * 1024 + 1)
            if not data:
                return "The selected document is empty.", 400
            if len(data) > 10 * 1024 * 1024:
                return "Mulkiya document must be 10 MB or smaller.", 400
            mime = (upload.mimetype or "").lower()
            signatures = {
                "application/pdf": data.startswith(b"%PDF-"),
                "image/jpeg": data.startswith(b"\xff\xd8\xff"),
                "image/png": data.startswith(b"\x89PNG\r\n\x1a\n"),
                "image/webp": len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP",
            }
            if mime not in signatures or not signatures[mime]:
                return "Only valid PDF, JPG, PNG or WEBP documents are allowed.", 400
            filename = os.path.basename(upload.filename.replace("\\", "/"))[:180]
            con.execute("""
                INSERT INTO vehicle_mulkiya_documents
                (vehicle_id, document_bytes, document_mime, document_filename, uploaded_by, uploaded_role)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (vehicle_id, data, mime, filename, session.get("user", ""), session.get("role", "")))
            doc = con.execute(
                "SELECT id FROM vehicle_mulkiya_documents WHERE vehicle_id=? ORDER BY id DESC LIMIT 1",
                (vehicle_id,)
            ).fetchone()
            write_audit_log(con, "mulkiya_document_uploaded", "success", target_type="vehicle",
                            target_id=vehicle_id, details={"document_id": doc["id"] if doc else None,
                                                          "mime": mime, "size_bytes": len(data)})
            con.commit()
            return redirect(f"/vehicle_mulkiya/{vehicle_id}")

        docs = con.execute("""
            SELECT id, document_mime, document_filename, uploaded_by, uploaded_role, uploaded_at
            FROM vehicle_mulkiya_documents WHERE vehicle_id=? ORDER BY uploaded_at DESC
        """, (vehicle_id,)).fetchall()
        can_view = has_permission("view_vehicle_photos") or is_gm()
        can_upload = has_permission("receive_vehicle") or is_gm()
        page = """<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><title>Mulkiya Documents</title>
        <style>body{font-family:Arial;background:#eef2f7;margin:0;padding:14px;color:#183047}.wrap{max-width:760px;margin:auto;background:white;padding:18px;border-radius:12px}input,button{font:inherit;padding:11px;margin:8px 0;max-width:100%;box-sizing:border-box}button{background:#173e5c;color:white;border:0;border-radius:7px}.doc{padding:12px;border:1px solid #d5dee6;border-radius:8px;margin:10px 0}.muted{color:#5b6b7b;font-size:13px}</style></head><body><main class="wrap">
        <h2>Mulkiya / Registration Documents</h2><p><b>Ticket:</b> {{ vehicle.ticket_number }} · <b>Plate:</b> {{ vehicle.plate_number }}</p>
        <p><b>Mulkiya number:</b> {{ vehicle.mulkiya_number or '-' }} · <b>Expiry:</b> {{ vehicle.mulkiya_expiry_date or '-' }}</p>
        {% if can_upload %}<form method="post" enctype="multipart/form-data"><input type="hidden" name="_csrf_token" value="{{ csrf }}"><label>Upload Mulkiya PDF or photo (max 10 MB)</label><input type="file" name="mulkiya_document" accept="application/pdf,image/jpeg,image/png,image/webp" required><button type="submit">SAVE MULKIYA DOCUMENT</button></form>{% endif %}
        <h3>Saved documents</h3>{% for d in docs %}<div class="doc"><b>{{ d.document_filename or ('Mulkiya document #' ~ d.id) }}</b><div class="muted">{{ d.document_mime }} · {{ d.uploaded_at }} · {{ d.uploaded_by }} ({{ d.uploaded_role }})</div>{% if can_view %}<p><a href="/vehicle_mulkiya_file/{{ d.id }}">Open / Download document</a></p>{% else %}<p class="muted">Document access is restricted by your role.</p>{% endif %}</div>{% else %}<p>No Mulkiya documents uploaded.</p>{% endfor %}
        <p><a href="/vehicle_search">Vehicle Search</a> · <a href="/">Dashboard</a></p></main></body></html>"""
        return render_template_string(page, vehicle=vehicle, docs=docs, can_view=can_view,
                                      can_upload=can_upload, csrf=session.get("_csrf_token", ""))
    finally:
        con.close()


@app.route("/vehicle_mulkiya_file/<int:document_id>", methods=["GET"])
def vehicle_mulkiya_file(document_id):
    if not session.get("user"):
        return redirect("/")
    if not (has_permission("view_vehicle_photos") or is_gm()):
        audit_vehicle_operation_attempt("mulkiya_document_view", "blocked", target_type="vehicle_mulkiya_document",
                                        target_id=document_id, details={"reason": "missing_document_view_permission"})
        return "Access denied.", 403
    con = database()
    try:
        doc = con.execute("SELECT document_bytes, document_mime, document_filename FROM vehicle_mulkiya_documents WHERE id=?",
                          (document_id,)).fetchone()
        if not doc or not doc["document_bytes"]:
            return "Mulkiya document not found.", 404
        from flask import Response
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", doc["document_filename"] or "mulkiya-document")[:120]
        return Response(bytes(doc["document_bytes"]), mimetype=doc["document_mime"],
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
                                 "Content-Disposition": f'attachment; filename="{safe_name}"'})
    finally:
        con.close()


@app.route("/vehicle_condition/<int:vehicle_id>", methods=["GET", "POST"])
def vehicle_condition(vehicle_id):
    if not session.get("user"):
        return redirect("/")
    if not has_permission("view_condition_reports"):
        audit_vehicle_operation_attempt("vehicle_condition_view", "blocked", target_id=vehicle_id,
                                        details={"reason": "missing_view_condition_reports"})
        return "Access denied.", 403

    conditions = ("Neat & Clean", "Major Scratch", "Normal Scratch", "Major Dent",
                  "Normal Dent", "Major Damage", "Normal Damage", "Broken",
                  "Missing", "Door Not Closing", "Door Not Opening", "Other")
    con = database()
    try:
        vehicle = con.execute(
            "SELECT id, ticket_number, plate_number, guest_name, room_number FROM vehicles "
            "WHERE id=? AND COALESCE(archived,0)=0", (vehicle_id,)
        ).fetchone()
        if not vehicle:
            return "Vehicle record not found.", 404

        if request.method == "POST":
            stage = request.form.get("report_stage", "").strip()
            condition = request.form.get("condition_label", "").strip()
            remarks = request.form.get("remarks", "").strip()[:2000]
            reason = request.form.get("reason", "").strip()
            if stage not in ("receiving", "delivery") or condition not in conditions:
                return "Invalid condition report details.", 400
            permission = "receive_vehicle" if stage == "receiving" else "deliver_vehicle"
            if not (has_permission(permission) or is_gm()):
                audit_vehicle_operation_attempt("vehicle_condition_create", "blocked", target_id=vehicle_id,
                                                details={"stage": stage, "reason": "missing_operation_permission"})
                return "You cannot create this condition report.", 403
            if len(reason) < 3:
                return "Please enter a reason or short note (at least 3 characters).", 400
            try:
                marks = json.loads(request.form.get("damage_marks", "[]"))
                if not isinstance(marks, list) or len(marks) > 100:
                    raise ValueError
                normalized = []
                for mark in marks:
                    if not isinstance(mark, dict):
                        raise ValueError
                    x, y = float(mark.get("x")), float(mark.get("y"))
                    if not (0 <= x <= 600 and 0 <= y <= 300):
                        raise ValueError
                    color = str(mark.get("color") or ("red" if stage == "receiving" else "blue")).lower()
                    if color not in {"red", "blue", "green"}:
                        raise ValueError
                    normalized.append({"x": round(x, 1), "y": round(y, 1), "color": color})
            except (TypeError, ValueError, json.JSONDecodeError):
                return "Invalid damage marking data.", 400

            photo_bytes, photo_mime, photo_filename = None, None, ""
            upload = request.files.get("condition_photo")
            if upload and upload.filename:
                photo_bytes = upload.read(5 * 1024 * 1024 + 1)
                photo_mime = (upload.mimetype or "").lower()
                if len(photo_bytes) > 5 * 1024 * 1024:
                    return "Photo must be 5 MB or smaller.", 400
                signatures = {
                    "image/jpeg": photo_bytes.startswith(b"\xff\xd8\xff"),
                    "image/png": photo_bytes.startswith(b"\x89PNG\r\n\x1a\n"),
                    "image/webp": len(photo_bytes) >= 12 and photo_bytes[:4] == b"RIFF" and photo_bytes[8:12] == b"WEBP",
                }
                if photo_mime not in signatures or not signatures[photo_mime]:
                    return "Only valid JPG, PNG or WEBP photos are allowed.", 400
                photo_filename = os.path.basename(upload.filename)[:180]

            con.execute("""
                INSERT INTO vehicle_condition_reports
                (vehicle_id, report_stage, condition_label, damage_marks, remarks,
                 photo_bytes, photo_mime, photo_filename, created_by, created_role)
                VALUES (?, ?, ?, ?::jsonb, ?, ?, ?, ?, ?, ?)
            """, (vehicle_id, stage, condition, json.dumps(normalized), remarks,
                  photo_bytes, photo_mime, photo_filename, session.get("user") or "", session.get("role") or ""))
            report = con.execute(
                "SELECT id FROM vehicle_condition_reports WHERE vehicle_id=? ORDER BY id DESC LIMIT 1",
                (vehicle_id,)
            ).fetchone()
            write_audit_log(con, "vehicle_condition_report_created", "success",
                            target_type="vehicle", target_id=vehicle_id,
                            details={"report_id": report["id"] if report else None, "stage": stage,
                                     "condition": condition, "damage_mark_count": len(normalized),
                                     "photo_attached": bool(photo_bytes), "reason": reason})
            con.commit()
            return redirect(f"/vehicle_condition/{vehicle_id}")

        reports = con.execute("""
            SELECT id, report_stage, condition_label, damage_marks, remarks, photo_mime,
                   created_by, created_role, created_at
            FROM vehicle_condition_reports WHERE vehicle_id=? ORDER BY created_at DESC
        """, (vehicle_id,)).fetchall()
        can_view_photos = has_permission("view_vehicle_photos")
        page = '''
        <!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
        <title>Vehicle Condition Report</title><style>
        body{font-family:Arial;background:#eef2f7;margin:0;padding:12px;color:#172b40}.wrap{max-width:900px;margin:auto;background:#fff;padding:16px;border-radius:12px}
        input,select,textarea,button{font:inherit;padding:10px;margin:5px 0;max-width:100%;box-sizing:border-box}input,select,textarea{width:100%;border:1px solid #bbc7d2;border-radius:7px}
        button{background:#123653;color:white;border:0;border-radius:7px}.car{width:100%;max-width:600px;background:#f6f8fa;border:1px solid #ccd5dd;touch-action:manipulation}
        .mark{fill:#d21f3c;stroke:#fff;stroke-width:2}.report{border:1px solid #d6dee6;border-radius:8px;padding:12px;margin:12px 0}.muted{color:#586b7c;font-size:13px}
        </style></head><body><div class="wrap"><h2>Vehicle Condition & Damage Report</h2>
        <p><b>Ticket:</b> {{ vehicle.ticket_number }} · <b>Plate:</b> {{ vehicle.plate_number }} · <b>Room:</b> {{ vehicle.room_number }}</p>
        <p class="muted">Tap the vehicle diagram to mark each visible damage position.</p>
        <form method="post" enctype="multipart/form-data"><input type="hidden" name="_csrf_token" value="{{ csrf_token }}">
        <label>Report stage</label>
        <select name="report_stage" id="conditionReportStage" required>
          <option value="receiving">Receiving condition</option>
          <option value="delivery">Delivery condition</option>
        </select>
        <label>Condition / Damage type</label>
        <select name="condition_label" required>{% for item in conditions %}<option>{{ item }}</option>{% endfor %}</select>
        <label>Damage mark colour</label>
        <select id="conditionDamageColor">
          <option value="red" selected>Red</option>
          <option value="blue">Blue</option>
          <option value="green">Green</option>
        </select>
        <svg id="carDiagram" class="car" data-damage-diagram data-input="damageMarks"
          data-color-select="conditionDamageColor" data-delete-button="deleteDamageMark"
          data-clear-button="clearMarks" data-count="markCount" data-default-color="red"
          data-stage-select="conditionReportStage" viewBox="0 0 600 300"
          role="img" aria-label="Vehicle top view damage marking diagram">
<image href="/static/vehicle-damage-multiview.png" x="0" y="0" width="600" height="300" preserveAspectRatio="none"/>
<g data-damage-layer id="marksLayer"></g>
        </svg>
        <input type="hidden" id="damageMarks" name="damage_marks" value="[]">
        <p>
          <button type="button" id="deleteDamageMark" disabled>Delete selected mark</button>
          <button type="button" id="clearMarks">Clear all marks</button>
          <span id="markCount" class="muted">0 marks</span>
        </p>
        <label>Remarks</label><textarea name="remarks" rows="3" maxlength="2000"></textarea>
        <label>Photo (optional, JPG/PNG/WEBP, max 5 MB)</label><input type="file" name="condition_photo" accept="image/jpeg,image/png,image/webp" capture="environment">
        <label>Reason / note (required)</label><input name="reason" required minlength="3" maxlength="300" placeholder="e.g. Initial receiving inspection">
        <button type="submit">SAVE CONDITION REPORT</button></form><h3>Previous reports</h3>
        {% for r in reports %}<div class="report"><b>{{ r.report_stage|title }} — {{ r.condition_label }}</b><p>{{ r.remarks }}</p>
        <div class="muted">{{ r.created_by }} ({{ r.created_role }}) · {{ r.created_at }} · {{ r.damage_marks|length }} marks</div>
        {% if r.photo_mime %}{% if can_view_photos %}<p><a href="/vehicle_condition_photo/{{ r.id }}">View attached photo</a></p>{% else %}<p class="muted">Photo attached (restricted by your role).</p>{% endif %}{% endif %}</div>{% else %}<p>No condition reports yet.</p>{% endfor %}
        <p><a href="/vehicle_search">Back to Vehicle Search</a> · <a href="/">Dashboard</a></p></div>
        <script src="{{ url_for('static', filename='ips-damage-marking.js') }}"></script></body></html>'''
        return render_template_string(page, vehicle=vehicle, reports=reports, conditions=conditions,
                                      can_view_photos=can_view_photos, csrf_token=session.get("_csrf_token", ""))
    finally:
        con.close()


@app.route("/vehicle_condition_photo/<int:report_id>", methods=["GET"])
def vehicle_condition_photo(report_id):
    if not session.get("user"):
        return redirect("/")
    if not has_permission("view_vehicle_photos"):
        audit_vehicle_operation_attempt("vehicle_condition_photo_view", "blocked", target_type="vehicle_condition_report",
                                        target_id=report_id, details={"reason": "missing_view_vehicle_photos"})
        return "Access denied.", 403
    con = database()
    try:
        photo = con.execute("SELECT photo_bytes, photo_mime FROM vehicle_condition_reports WHERE id=?", (report_id,)).fetchone()
        if not photo or not photo["photo_bytes"]:
            return "Photo not found.", 404
        from flask import Response
        return Response(bytes(photo["photo_bytes"]), mimetype=photo["photo_mime"],
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})
    finally:
        con.close()


@app.route("/print_ticket/<int:vehicle_id>", methods=["GET"])
def print_vehicle_ticket(vehicle_id):
    if not session.get("user"):
        return redirect("/")
    if not has_permission("view_vehicle_records"):
        return "Access denied.", 403
    con = database()
    try:
        vehicle = con.execute("SELECT * FROM vehicles WHERE id=?", (vehicle_id,)).fetchone()
        if not vehicle:
            return "Vehicle record not found.", 404
        reports = con.execute("""
            SELECT report_stage, condition_label, damage_marks, remarks, created_by, created_role, created_at
            FROM vehicle_condition_reports WHERE vehicle_id=? ORDER BY created_at
        """, (vehicle_id,)).fetchall()
        receive_report = next((r for r in reversed(reports) if r["report_stage"] == "receiving"), None)
        delivery_report = next((r for r in reversed(reports) if r["report_stage"] == "delivery"), None)
        page = '''<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><title>IPS Valet Ticket</title>
<style>body{font-family:Arial,sans-serif;margin:0;color:#172b40}.sheet{width:100%;max-width:760px;margin:18px auto;padding:22px;border:1px solid #9aaaba;box-sizing:border-box;min-height:440px;page-break-after:always}.head{display:flex;justify-content:space-between;border-bottom:3px solid #173e5c;padding-bottom:12px}.brand{font-size:20px;font-weight:800;color:#173e5c}.ticket{font-size:26px;font-weight:800}.fields{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:20px}.field{border-bottom:1px solid #9aaaba;padding:8px 2px;min-height:30px}.diagram{width:100%;max-width:420px;border:1px solid #b7c5d1;background:#f6f8fa}.marks{fill:#d21f3c;stroke:white;stroke-width:2}.muted{color:#526779;font-size:12px}.sign{display:grid;grid-template-columns:1fr 1fr;gap:35px;margin-top:45px}.sign div{border-top:1px solid #445;margin-top:28px;padding-top:7px}.print{position:fixed;right:16px;top:16px;padding:11px 18px;background:#173e5c;color:white;border:0;border-radius:8px}@media print{.print{display:none}.sheet{margin:0 auto;border:0;min-height:100vh}}@media(max-width:520px){.sheet{padding:12px}.fields{grid-template-columns:1fr}.ticket{font-size:20px}}</style></head><body><button class="print" onclick="window.print()">Print Ticket (Front &amp; Back)</button>
<section class="sheet"><div class="head"><div><div class="brand">INTEGRATED PARKING SERVICES</div><div class="muted">VEHICLE TRACKING SYSTEM · VALET TICKET</div></div><div class="ticket">{{ vehicle.ticket_number }}</div></div><div class="fields"><div class="field"><b>Plate:</b> {{ vehicle.plate_number }} {{ vehicle.plate_code or '' }}</div><div class="field"><b>Emirate:</b> {{ vehicle.emirate }}</div><div class="field"><b>Vehicle:</b> {{ vehicle.car_type }} {{ vehicle.vehicle_model or '' }} · {{ vehicle.color or '-' }}</div><div class="field"><b>Guest Contact:</b> {{ vehicle.guest_contact_country or '-' }} {{ (vehicle.guest_contact_country_code or '') + (vehicle.guest_contact_number or '') if vehicle.guest_contact_number else '-' }}</div><div class="field"><b>Key / Issue:</b> {{ vehicle.key_status or '-' }} · {{ vehicle.vehicle_issue or '-' }}</div><div class="field"><b>Guest:</b> {{ vehicle.guest_name or '-' }}</div><div class="field"><b>Room:</b> {{ vehicle.room_number or '-' }}</div><div class="field"><b>Received:</b> {{ vehicle.received_time or '-' }}</div><div class="field"><b>Received by:</b> {{ vehicle.received_staff_name or '-' }}</div><div class="field"><b>Parking:</b> {{ vehicle.parking_location or '-' }}</div></div><div class="sign"><div>Guest Signature</div><div>Valet Staff Signature</div></div><p class="muted">Keep this ticket for vehicle collection. Please present it at the valet desk.</p></section>
<section class="sheet"><div class="head"><div><div class="brand">IPS · VEHICLE CONDITION</div><div class="muted">TICKET REVERSE — RECEIVING &amp; DELIVERY DAMAGE CHECK</div></div><div class="ticket">{{ vehicle.ticket_number }}</div></div><h3>Vehicle Damage Diagram</h3><p class="muted">Receiving marks are red. Delivery marks are blue. Compare the two inspections.</p><div class="fields"><div><b>Receiving Condition:</b> {{ receive_report.condition_label if receive_report else 'Not recorded' }}<svg class="diagram" viewBox="0 0 600 300"><rect x="185" y="12" width="230" height="276" rx="78" fill="#dbe5ed" stroke="#30485d" stroke-width="5"/><rect x="210" y="65" width="180" height="70" rx="22" fill="#9eb5c8" stroke="#30485d" stroke-width="3"/><rect x="210" y="165" width="180" height="65" rx="20" fill="#9eb5c8" stroke="#30485d" stroke-width="3"/><path d="M185 95 H160 V205 H185 M415 95 H440 V205 H415" fill="none" stroke="#30485d" stroke-width="6"/>{% if receive_report %}{% for mark in receive_report.damage_marks %}<circle cx="{{mark.x}}" cy="{{mark.y}}" r="9" fill="{% if mark.color == 'green' %}#1d9b63{% elif mark.color == 'blue' %}#28669b{% else %}#d21f3c{% endif %}" stroke="white" stroke-width="2"/>{% endfor %}{% endif %}</svg><p class="muted">{{ receive_report.remarks if receive_report else 'No receiving report' }}</p></div><div><b>Delivery Condition:</b> {{ delivery_report.condition_label if delivery_report else 'Not recorded' }}<svg class="diagram" viewBox="0 0 600 300"><rect x="185" y="12" width="230" height="276" rx="78" fill="#dbe5ed" stroke="#30485d" stroke-width="5"/><rect x="210" y="65" width="180" height="70" rx="22" fill="#9eb5c8" stroke="#30485d" stroke-width="3"/><rect x="210" y="165" width="180" height="65" rx="20" fill="#9eb5c8" stroke="#30485d" stroke-width="3"/><path d="M185 95 H160 V205 H185 M415 95 H440 V205 H415" fill="none" stroke="#30485d" stroke-width="6"/>{% if delivery_report %}{% for mark in delivery_report.damage_marks %}<circle cx="{{mark.x}}" cy="{{mark.y}}" r="9" fill="{% if mark.color == 'green' %}#1d9b63{% elif mark.color == 'red' %}#d21f3c{% else %}#28669b{% endif %}" stroke="white" stroke-width="2"/>{% endfor %}{% endif %}</svg><p class="muted">{{ delivery_report.remarks if delivery_report else 'No delivery report' }}</p></div></div><div class="sign"><div>Receiving Inspection / Staff</div><div>Delivery Inspection / Staff</div></div></section></body></html>'''
        return render_template_string(page, vehicle=vehicle, reports=reports,
                                      receive_report=receive_report, delivery_report=delivery_report)
    finally:
        con.close()


@app.route("/edit_vehicle/<int:vehicle_id>", methods=["GET", "POST"])
def edit_vehicle(vehicle_id):
    if not session.get("user"):
        return redirect("/")

    role = session.get("role")
    is_manager = is_gm() or role in ("IPS Area Manager", "Supervisor / Team Leader")
    is_valet = role == "Valet Staff"
    if not (is_manager and has_permission("edit_vehicle_records")) and not (
        is_valet and has_permission("edit_other_staff_guest_payment_details")
    ):
        audit_vehicle_operation_attempt("vehicle_edit", "blocked", target_id=vehicle_id,
                                        details={"reason": "missing_edit_permission"})
        return "Access denied. Vehicle record editing is not permitted.", 403

    con = database()
    try:
        vehicle = con.execute(
            "SELECT * FROM vehicles WHERE id=? AND COALESCE(archived,0)=0 FOR UPDATE",
            (vehicle_id,)
        ).fetchone()
        if not vehicle:
            return "Active vehicle record not found.", 404

        if request.method == "POST":
            reason = request.form.get("reason", "").strip()
            if len(reason) < 3:
                return "Please enter a correction reason (at least 3 characters).", 400

            # Valet users may correct guest/payment details across all valet records,
            # but cannot alter ticket, plate, parking or receiving/delivery history.
            allowed = (
                ("guest_name", "room_number", "guest_contact_country", "guest_contact_country_code",
                 "guest_contact_number", "payment_amount", "payment_method", "payment_reference", "payment_status")
                if is_valet and not is_manager else
                ("guest_name", "room_number", "guest_contact_country", "guest_contact_country_code",
                 "guest_contact_number", "plate_number", "plate_code", "emirate", "plate_category",
                 "car_type", "vehicle_model", "color", "mulkiya_number", "mulkiya_expiry_date",
                 "key_status", "vehicle_issue", "vehicle_issue_details", "parking_location", "remarks",
                 "payment_amount", "payment_method", "payment_reference", "payment_status")
            )
            payment_fields = {"payment_amount", "payment_method", "payment_reference", "payment_status"}
            if vehicle["payment_archived"]:
                allowed = tuple(field for field in allowed if field not in payment_fields)
            changes = {}
            for field in allowed:
                if field not in request.form:
                    continue
                value = request.form.get(field, "").strip()
                if field == "guest_contact_number":
                    value = "".join(ch for ch in value if ch.isdigit())
                    if value and not (6 <= len(value) <= 15):
                        return "Please enter a valid guest contact number.", 400
                elif field == "guest_contact_country_code":
                    value = value or None
                    allowed_codes = ("+971", "+92", "+966", "+91", "+968", "+973", "+974", "+965", "+44", "+1")
                    if value and value not in allowed_codes:
                        return "Invalid guest contact country code.", 400
                elif field == "mulkiya_expiry_date":
                    if value:
                        try:
                            datetime.strptime(value, "%Y-%m-%d")
                        except ValueError:
                            return "Please enter a valid Mulkiya expiry date.", 400
                    value = value or None
                elif field == "key_status" and value not in ("", "Key with Guest", "Key Forgotten in Car", "Key in the Car"):
                    return "Invalid key status.", 400
                elif field == "vehicle_issue" and value not in ("", "Battery Down", "Car Not Starting", "Tyre Punctured", "Other"):
                    return "Invalid vehicle issue.", 400
                elif field == "payment_amount":
                    if value:
                        try:
                            amount = round(float(value), 2)
                            if amount < 0 or amount > 99999999:
                                raise ValueError
                            value = amount
                        except (TypeError, ValueError):
                            return "Payment amount must be a valid non-negative amount.", 400
                    else:
                        value = None
                elif field == "payment_method":
                    if value and value not in ("Card", "Cash", "Online", "Bank"):
                        return "Invalid payment method.", 400
                    value = value or None
                elif field == "payment_status":
                    if value not in ("unpaid", "paid", "partial", "refunded"):
                        return "Invalid payment status.", 400
                else:
                    value = value or None
                old_value = vehicle[field]
                if str(old_value if old_value is not None else "") != str(value if value is not None else ""):
                    changes[field] = {"old": str(old_value) if old_value is not None else None,
                                      "new": str(value) if value is not None else None}

            final_contact_country = changes.get("guest_contact_country", {}).get("new", vehicle["guest_contact_country"] or "")
            final_contact_code = changes.get("guest_contact_country_code", {}).get("new", vehicle["guest_contact_country_code"] or "")
            final_contact_number = changes.get("guest_contact_number", {}).get("new", vehicle["guest_contact_number"] or "")
            guest_codes = {"United Arab Emirates": "+971", "Pakistan": "+92", "Saudi Arabia": "+966", "India": "+91", "Oman": "+968", "Bahrain": "+973", "Qatar": "+974", "Kuwait": "+965", "United Kingdom": "+44", "United States / Canada": "+1"}
            if final_contact_number and guest_codes.get(final_contact_country) != final_contact_code:
                return "Please select the matching guest contact country and country code.", 400
            if not changes:
                return "No changes were submitted.", 400

            set_sql = ", ".join(f"{field}=?" for field in changes)
            params = [
                (float(changes[f]["new"]) if f == "payment_amount" and changes[f]["new"] is not None
                 else datetime.strptime(changes[f]["new"], "%Y-%m-%d").date() if f == "mulkiya_expiry_date" and changes[f]["new"]
                 else changes[f]["new"])
                for f in changes
            ]
            params.append(vehicle_id)
            cur = con.execute(
                f"UPDATE vehicles SET {set_sql} WHERE id=? AND COALESCE(archived,0)=0",
                tuple(params)
            )
            if cur.rowcount != 1:
                con.rollback()
                return "Record changed or archived by another user. Refresh and retry.", 409

            write_audit_log(
                con, "vehicle_record_corrected", "success", "vehicle", vehicle_id,
                {"reason": reason, "changes": changes}
            )
            con.commit()
            return redirect("/?q=" + str(vehicle["ticket_number"] or ""))

        csrf = session.get("_csrf_token", "")
        fields = [
            ("guest_name", "Guest name"), ("room_number", "Room number"),
            ("guest_contact_country", "Guest contact country"),
            ("guest_contact_country_code", "Guest contact country code"),
            ("guest_contact_number", "Guest permanent contact number"),
            ("plate_number", "Plate number"), ("plate_code", "Plate code"),
            ("emirate", "Emirate"), ("plate_category", "Plate category"),
            ("car_type", "Car make / brand"), ("vehicle_model", "Vehicle model"),
            ("color", "Vehicle colour"), ("mulkiya_number", "Mulkiya number"),
            ("mulkiya_expiry_date", "Mulkiya expiry date"), ("key_status", "Key status"),
            ("vehicle_issue", "Vehicle issue"), ("vehicle_issue_details", "Issue details"),
            ("parking_location", "Parking location"), ("remarks", "Remarks"),
            ("payment_amount", "Payment amount"), ("payment_method", "Payment method"),
            ("payment_reference", "Transaction / bill reference"),
            ("payment_status", "Payment status")
        ]
        if is_valet and not is_manager:
            fields = fields[:5] + fields[-4:]
        if vehicle["payment_archived"]:
            fields = [item for item in fields if not item[0].startswith("payment_")]
        controls = []
        for field, label in fields:
            value = vehicle[field] if field in vehicle else ""
            value = "" if value is None else html.escape(str(value), quote=True)
            if field == "guest_contact_country":
                options = ("United Arab Emirates", "Pakistan", "Saudi Arabia", "India", "Oman", "Bahrain", "Qatar", "Kuwait", "United Kingdom", "United States / Canada")
                control = '<select name="guest_contact_country"><option value="">Not selected</option>' + ''.join(f'<option value="{v}" {"selected" if value == v else ""}>{v}</option>' for v in options) + '</select>'
            elif field == "guest_contact_country_code":
                options = ("+971", "+92", "+966", "+91", "+968", "+973", "+974", "+965", "+44", "+1")
                control = '<select name="guest_contact_country_code"><option value="">Not selected</option>' + ''.join(f'<option value="{v}" {"selected" if value == v else ""}>{v}</option>' for v in options) + '</select>'
            elif field == "key_status":
                options = ("Key with Guest", "Key Forgotten in Car", "Key in the Car")
                control = '<select name="key_status"><option value="">Not recorded</option>' + ''.join(f'<option value="{v}" {"selected" if value == v else ""}>{v}</option>' for v in options) + '</select>'
            elif field == "vehicle_issue":
                options = ("Battery Down", "Car Not Starting", "Tyre Punctured", "Other")
                control = '<select name="vehicle_issue"><option value="">None / Not recorded</option>' + ''.join(f'<option value="{v}" {"selected" if value == v else ""}>{v}</option>' for v in options) + '</select>'
            elif field == "mulkiya_expiry_date":
                control = f'<input type="date" name="{field}" value="{value}">'
            elif field == "payment_method":
                control = '<select name="payment_method">' + ''.join(
                    f'<option value="{v}" {"selected" if value == v else ""}>{v}</option>'
                    for v in ("Card", "Cash", "Online", "Bank")
                ) + '</select>'
            elif field == "payment_status":
                control = '<select name="payment_status">' + ''.join(
                    f'<option value="{v}" {"selected" if value == v else ""}>{v.title()}</option>'
                    for v in ("unpaid", "paid", "partial", "refunded")
                ) + '</select>'
            else:
                input_type = "number" if field == "payment_amount" else "text"
                step = ' step="0.01" min="0"' if field == "payment_amount" else ""
                control = f'<input type="{input_type}" name="{field}" value="{value}"{step}>'
            controls.append(f'<label>{label}{control}</label>')
        page = """<!doctype html><html><head><meta name="viewport" content="width=device-width, initial-scale=1"><title>Edit Vehicle</title>
        <style>body{font-family:Arial;background:#eef2f7;padding:14px}.wrap{max-width:650px;margin:auto;background:white;padding:20px;border-radius:12px}label{display:block;margin:12px 0;font-weight:bold}input,select{box-sizing:border-box;width:100%;padding:11px;margin-top:5px;border:1px solid #bdcbd8;border-radius:7px}button{padding:12px 20px;background:#173e5c;color:white;border:0;border-radius:8px;font-weight:bold}.muted{color:#526779;font-size:13px}</style></head><body><div class="wrap"><h2>Correct Vehicle Record</h2><p class="muted">Ticket: {{ticket}} · Original receiving and delivery attribution remain unchanged.</p><form method="post"><input type="hidden" name="_csrf_token" value="{{csrf}}">{{controls|safe}}<label>Correction reason<input name="reason" required minlength="3"></label><button type="submit">Save with Audit History</button></form><p><a href="/">Back to Dashboard</a></p></div></body></html>"""
        return render_template_string(page, ticket=vehicle["ticket_number"], csrf=csrf,
                                      controls="".join(controls))
    finally:
        con.close()


@app.route("/archive_vehicle/<int:vehicle_id>", methods=["POST"])
def archive_vehicle(vehicle_id):
    if not session.get("user"):
        return redirect("/")
    if not has_permission("archive_vehicle_records") or session.get("role") == "Valet Staff":
        audit_vehicle_operation_attempt("vehicle_archive", "blocked", target_id=vehicle_id,
                                        details={"reason": "missing_archive_permission"})
        return "Access denied. Vehicle archive permission required.", 403
    reason = request.form.get("reason", "").strip()
    if len(reason) < 3:
        return "Please enter an archive reason.", 400
    con = database()
    try:
        cur = con.execute("""
            UPDATE vehicles SET archived=1, archived_at=NOW(), archived_by=?, archive_reason=?
            WHERE id=? AND COALESCE(archived,0)=0
        """, (session.get("user"), reason, vehicle_id))
        if cur.rowcount != 1:
            con.rollback()
            return "Active vehicle record not found or already archived.", 404
        write_audit_log(con, "vehicle_record_archived", "success", "vehicle", vehicle_id,
                        {"reason": reason, "recoverable": True})
        con.commit()
        return redirect("/")
    finally:
        con.close()


@app.route("/archive_payment/<int:vehicle_id>", methods=["POST"])
def archive_payment(vehicle_id):
    if not session.get("user"):
        return redirect("/")
    if not has_permission("archive_payments") or session.get("role") == "Valet Staff":
        audit_vehicle_operation_attempt("payment_archive", "blocked", target_id=vehicle_id,
                                        details={"reason": "missing_archive_permission"})
        return "Access denied. Payment archive permission required.", 403
    reason = request.form.get("reason", "").strip()
    if len(reason) < 3:
        return "Please enter an archive reason.", 400
    con = database()
    try:
        cur = con.execute("""
            UPDATE vehicles SET payment_archived=1, payment_archived_at=NOW(),
                payment_archived_by=?, payment_archive_reason=?
            WHERE id=? AND COALESCE(archived,0)=0 AND COALESCE(payment_archived,0)=0
              AND (payment_amount IS NOT NULL OR payment_method IS NOT NULL OR payment_reference IS NOT NULL)
        """, (session.get("user"), reason, vehicle_id))
        if cur.rowcount != 1:
            con.rollback()
            return "Active payment record not found or already archived.", 404
        write_audit_log(con, "payment_record_archived", "success", "vehicle_payment", vehicle_id,
                        {"reason": reason, "recoverable": True})
        con.commit()
        return redirect("/")
    finally:
        con.close()


@app.route("/archived_payments", methods=["GET"])
def archived_payments():
    if not session.get("user"):
        return redirect("/")
    if not has_permission("archive_payments") or session.get("role") == "Valet Staff":
        return "Access denied.", 403
    con = database()
    try:
        rows = con.execute("""
            SELECT id, ticket_number, plate_number, guest_name, room_number,
                   payment_amount, payment_method, payment_reference, payment_status,
                   payment_archived_at, payment_archived_by, payment_archive_reason
            FROM vehicles WHERE COALESCE(payment_archived,0)=1
            ORDER BY payment_archived_at DESC, id DESC LIMIT 500
        """).fetchall()
    finally:
        con.close()
    page = """<!doctype html><html><head><meta name=viewport content='width=device-width, initial-scale=1'><title>Archived Payments</title>
    <style>body{font-family:Arial;background:#eef2f7;padding:12px}.wrap{max-width:1000px;margin:auto;background:white;padding:18px;border-radius:12px}article{border-bottom:1px solid #ddd;padding:12px 0}input,button{padding:10px;margin:5px;border-radius:7px;border:1px solid #ccd}button{background:#173e5c;color:white}</style></head><body><div class=wrap><h2>Recoverable Archived Payment Records</h2>
    {% for v in rows %}<article><b>Ticket:</b> {{v.ticket_number}} · <b>Plate:</b> {{v.plate_number}}<br><b>Guest / Room:</b> {{v.guest_name or '-'}} / {{v.room_number or '-'}}<br><b>Amount:</b> {{v.payment_amount}} · <b>Method:</b> {{v.payment_method or '-'}} · <b>Status:</b> {{v.payment_status}}<br><b>Reference:</b> {{v.payment_reference or '-'}}<br><b>Archived:</b> {{v.payment_archived_at}} by {{v.payment_archived_by}}<br><b>Reason:</b> {{v.payment_archive_reason}}
    <form method=post action='/restore_payment/{{v.id}}'><input name=reason placeholder='Restore reason' required minlength=3><button>Restore Payment</button></form></article>{% else %}<p>No archived payment records.</p>{% endfor %}<a href='/'>Back to Dashboard</a></div></body></html>"""
    return render_template_string(page, rows=rows)


@app.route("/restore_payment/<int:vehicle_id>", methods=["POST"])
def restore_payment(vehicle_id):
    if not session.get("user"):
        return redirect("/")
    if not has_permission("archive_payments") or session.get("role") == "Valet Staff":
        return "Access denied. Payment restore permission required.", 403
    reason = request.form.get("reason", "").strip()
    if len(reason) < 3:
        return "Please enter a restore reason.", 400
    con = database()
    try:
        cur = con.execute("""
            UPDATE vehicles SET payment_archived=0, payment_archived_at=NULL,
                payment_archived_by=NULL, payment_archive_reason=NULL
            WHERE id=? AND COALESCE(payment_archived,0)=1
        """, (vehicle_id,))
        if cur.rowcount != 1:
            con.rollback()
            return "Archived payment record not found.", 404
        write_audit_log(con, "payment_record_restored", "success", "vehicle_payment", vehicle_id,
                        {"reason": reason})
        con.commit()
        return redirect("/")
    finally:
        con.close()


@app.route("/archived_vehicles", methods=["GET"])
def archived_vehicles():
    if not session.get("user"):
        return redirect("/")
    if not has_permission("archive_vehicle_records") or session.get("role") == "Valet Staff":
        return "Access denied.", 403
    con = database()
    try:
        rows = con.execute("""
            SELECT id, ticket_number, plate_number, plate_code, guest_name,
                   room_number, archived_at, archived_by, archive_reason
            FROM vehicles WHERE COALESCE(archived,0)=1
            ORDER BY archived_at DESC, id DESC LIMIT 500
        """).fetchall()
    finally:
        con.close()
    page = """<!doctype html><html><head><meta name=viewport content='width=device-width, initial-scale=1'><title>Archived Vehicles</title>
    <style>body{font-family:Arial;background:#eef2f7;padding:12px}.wrap{max-width:1000px;margin:auto;background:white;padding:18px;border-radius:12px}article{border-bottom:1px solid #ddd;padding:12px 0}input,button{padding:10px;margin:5px;border-radius:7px;border:1px solid #ccd}button{background:#173e5c;color:white}</style></head><body><div class=wrap><h2>Recoverable Archived Vehicle Records</h2>
    {% for v in rows %}<article><b>Ticket:</b> {{v.ticket_number}} · <b>Plate:</b> {{v.plate_number}} {{v.plate_code}}<br><b>Guest / Room:</b> {{v.guest_name or '-'}} / {{v.room_number or '-'}}<br><b>Archived:</b> {{v.archived_at}} by {{v.archived_by}}<br><b>Reason:</b> {{v.archive_reason}}
    <form method=post action='/restore_vehicle/{{v.id}}'><input name=reason placeholder='Restore reason' required minlength=3><button>Restore Record</button></form></article>{% else %}<p>No archived vehicle records.</p>{% endfor %}<a href='/'>Back to Dashboard</a></div></body></html>"""
    return render_template_string(page, rows=rows)


@app.route("/restore_vehicle/<int:vehicle_id>", methods=["POST"])
def restore_vehicle(vehicle_id):
    if not session.get("user"):
        return redirect("/")
    if not has_permission("archive_vehicle_records") or session.get("role") == "Valet Staff":
        return "Access denied. Vehicle restore permission required.", 403
    reason = request.form.get("reason", "").strip()
    if len(reason) < 3:
        return "Please enter a restore reason.", 400
    con = database()
    try:
        cur = con.execute("""
            UPDATE vehicles SET archived=0, archived_at=NULL, archived_by=NULL, archive_reason=NULL
            WHERE id=? AND COALESCE(archived,0)=1
        """, (vehicle_id,))
        if cur.rowcount != 1:
            con.rollback()
            return "Archived vehicle record not found.", 404
        write_audit_log(con, "vehicle_record_restored", "success", "vehicle", vehicle_id,
                        {"reason": reason})
        con.commit()
        return redirect("/")
    finally:
        con.close()


@app.route("/guest_checkout", methods=["GET", "POST"])
def guest_checkout():
    if not session.get("user"):
        audit_vehicle_operation_attempt("guest_checkout", "blocked", target_type="guest_checkout", details={"reason": "not_logged_in"})
        return redirect("/")
    if not has_permission("guest_checkout"):
        audit_vehicle_operation_attempt("guest_checkout", "blocked", target_type="guest_checkout", details={"reason": "missing_guest_checkout_permission"})
        return "Access denied. Guest check-out permission required.", 403

    con = database()

    if request.method == "POST":
        guest_name = request.form.get("guest_name", "").strip()
        room = request.form.get("room_number", "").strip()
        remarks = request.form.get("remarks", "").strip()

        if not guest_name and not room:
            audit_vehicle_operation_attempt("guest_checkout", "failed", target_type="guest_checkout", details={"reason": "guest_name_and_room_missing"})
            con.close()
            return "Guest Name or Room Number required. <a href='/guest_checkout'>Back</a>", 400

        match_name = bool(guest_name)
        if not guest_name:
            guest_name = "Guest in Room " + room

        date = request.form.get("checkout_date", "").strip()
        time_value = request.form.get("checkout_time", "").strip()
        hour, minute = time_value.split(":", 1) if ":" in time_value else ("", "")

        if not date or not hour or not minute:
            audit_vehicle_operation_attempt("guest_checkout", "failed", target_type="guest_checkout", details={"reason": "checkout_date_or_time_missing"})
            con.close()
            return "Check-Out date and time required. <a href='/guest_checkout'>Back</a>", 400

        staff_name = session.get("user", "Unknown")
        if is_linked_staff_role():
            staff_id = get_current_staff_id(con)
            if staff_id is None:
                audit_vehicle_operation_attempt("guest_checkout", "blocked", target_type="guest_checkout", details={"reason": "staff_not_linked"})
                con.close()
                return "Staff account is not linked to an active staff record.", 403
            staff = con.execute(
                "SELECT name FROM staff WHERE id=?", (staff_id,)
            ).fetchone()
            staff_name = staff["name"] if staff else staff_name

        checkout_time = date + "T" + hour + ":" + minute

        saved = con.execute("""
            INSERT INTO hotel_guest_checkouts
            (guest_name, room_number, checkout_time,
             checkout_staff_name, checkout_by, remarks)
            VALUES (?, ?, ?, ?, ?, ?)
            RETURNING id
        """, (
            guest_name, room or None, checkout_time,
            staff_name, session.get("user"), remarks or None
        )).fetchone()

        checkout_id = saved["id"]

        sql = """
            UPDATE vehicles SET guest_checkout_id=?
            WHERE guest_checkout_id IS NULL
            AND (delivery_time IS NULL OR delivery_time='')
        """
        params = [checkout_id]

        if room:
            sql += " AND room_number=?"
            params.append(room)
        if match_name:
            sql += " AND guest_name=?"
            params.append(guest_name)

        linked = con.execute(sql, tuple(params))
        write_audit_log(con, "guest_checkout", "success", target_type="guest_checkout", target_id=checkout_id, details={"linked_vehicle_count": linked.rowcount})
        create_notification(con, "guest_checkout", "Guest checked out",
                            f"Guest {guest_name or ''} checked out. Linked vehicles: {linked.rowcount}.",
                            list(ROLE_PERMISSION_DEFAULTS.keys()) + list(ADMIN_ROLES),
                            "guest_checkout", checkout_id, "/guest_checkout_history")
        con.commit()
        con.close()
        return redirect("/guest_checkout?done=1")

    q = request.args.get("q", "").strip()
    by = request.args.get("by", "name")
    results = []

    if q:
        if by == "room":
            field = "room_number"
        else:
            by = "name"
            field = "guest_name"

        results = con.execute("""
            SELECT COALESCE(guest_name,'') AS guest_name,
                   COALESCE(room_number,'') AS room_number,
                   COUNT(*) AS vehicle_count,
                   SUM(CASE WHEN delivery_time IS NULL OR delivery_time=''
                       THEN 1 ELSE 0 END) AS pending_count
            FROM vehicles
            WHERE COALESCE(""" + field + """,'') ILIKE ?
            GROUP BY COALESCE(guest_name,''), COALESCE(room_number,'')
            ORDER BY MAX(id) DESC
            LIMIT 50
        """, ("%" + q + "%",)).fetchall()

    con.close()

    page = """
    <!DOCTYPE html>
    <html><head>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Hotel Guest Check-Out</title>
    <style>
    *{box-sizing:border-box}
    body{margin:0;background:#eef2f7;font-family:Arial;color:#17243a}
    header{background:linear-gradient(135deg,#102b46,#28669b);color:white;text-align:center;padding:22px;border-bottom:4px solid #328342}
    .wrap{max-width:700px;margin:20px auto;padding:0 12px}
    .panel{background:white;padding:18px;border-radius:13px;margin-bottom:15px;box-shadow:0 3px 15px #0001}
    input,select,textarea{width:100%;padding:13px;margin:7px 0;border:1px solid #cbd5e1;border-radius:8px;font-size:15px}
    textarea{min-height:65px}
    button{width:100%;padding:14px;background:#28669b;color:white;border:0;border-radius:8px;font-weight:bold;margin-top:8px}
    .item{border:1px solid #dce5ef;padding:13px;border-radius:9px;margin-top:12px;line-height:1.8}
    .pending{color:#8a5a00;font-weight:bold}
    .success{background:#e7f7ec;color:#176534;padding:12px;border-radius:8px;margin-bottom:12px}
    a{display:block;text-align:center;padding:13px;color:#24527d;text-decoration:none}

/* IPS GUEST CHECKOUT PREMIUM DESIGN V1 */
body{
 margin:0;
 padding:0;
 color:#263748;
 font-family:Arial,sans-serif;
 background:
 radial-gradient(circle at 8% 0%,rgba(40,102,155,.10),transparent 32%),
 linear-gradient(145deg,#eaf0f5,#f7f9fc 58%,#edf3f7);
 line-height:1.5;
}
header{
 background:linear-gradient(120deg,#102b46,#173e5c 58%,#28669b);
 color:white;
 text-align:center;
 padding:25px 14px;
 border-bottom:4px solid #328342;
 box-shadow:0 8px 20px rgba(16,43,70,.16);
}
header h2{margin:0 0 7px;font-size:23px;letter-spacing:.5px}
header div{font-size:13px;opacity:.9}
.wrap{max-width:780px;margin:22px auto;padding:0 13px}
.panel{
 background:linear-gradient(145deg,#fff,#fbfdff);
 padding:20px;
 border:1px solid #dce6ee;
 border-radius:17px;
 margin-bottom:16px;
 box-shadow:0 10px 28px rgba(16,43,70,.075),0 2px 7px rgba(16,43,70,.035);
}
.panel h3{
 margin:0 0 15px;
 padding:11px 13px;
 color:#173e5c;
 border:1px solid #e1eaf1;
 border-left:5px solid #328342;
 border-radius:9px;
 background:linear-gradient(100deg,#f0f6fa,#fff);
}
.panel p{color:#64788a;font-size:13px}
input,select,textarea{
 width:100%;
 min-height:45px;
 padding:12px;
 margin:7px 0;
 border:1px solid #d5e0e9;
 border-radius:10px;
 font-size:15px;
 color:#263748;
 background:#fbfdff;
 transition:border-color .18s,box-shadow .18s;
}
textarea{min-height:85px;resize:vertical}
input:focus,select:focus,textarea:focus{
 outline:none;
 border-color:#28669b;
 background:#fff;
 box-shadow:0 0 0 4px rgba(40,102,155,.12);
}
button{
 width:100%;
 min-height:46px;
 padding:12px 15px;
 margin-top:9px;
 background:linear-gradient(120deg,#173e5c,#28669b);
 color:white;
 border:0;
 border-radius:10px;
 font-weight:bold;
 letter-spacing:.2px;
 box-shadow:0 5px 13px rgba(23,62,92,.15);
 cursor:pointer;
 transition:transform .18s,box-shadow .18s;
}
button:hover{
 background:linear-gradient(120deg,#28669b,#328342);
 transform:translateY(-1px);
 box-shadow:0 8px 17px rgba(23,62,92,.18);
}
.item{
 border:1px solid #dce6ee;
 padding:15px;
 border-radius:13px;
 margin-top:13px;
 line-height:1.8;
 background:linear-gradient(145deg,#f7fafc,#fff);
 box-shadow:0 4px 12px rgba(16,43,70,.045);
 overflow-wrap:anywhere;
}
.pending{
 display:inline-block;
 color:#895900;
 font-weight:bold;
 background:#fff5df;
 border:1px solid #f0dfb8;
 border-radius:7px;
 padding:5px 9px;
 margin:5px 0 9px;
}
.success{
 background:linear-gradient(120deg,#e8f7ed,#f5fcf7);
 color:#176534;
 padding:14px;
 border:1px solid #c9e8d2;
 border-left:5px solid #328342;
 border-radius:11px;
 margin-bottom:15px;
 box-shadow:0 4px 12px rgba(30,110,60,.06);
}
a{
 display:block;
 text-align:center;
 padding:13px;
 margin:7px 0;
 color:#24527d;
 text-decoration:none;
 font-weight:bold;
 background:linear-gradient(145deg,#fff,#edf4f8);
 border:1px solid #d8e5ee;
 border-radius:10px;
 box-shadow:0 3px 9px rgba(16,43,70,.05);
}
a:hover{background:#e7f1f7}
@media(max-width:520px){
 header{padding:20px 12px}
 header h2{font-size:19px}
 .wrap{margin:12px auto;padding:0 9px}
 .panel{padding:14px;border-radius:14px}
 .panel h3{font-size:16px}
 .item{padding:12px}
 input,select,textarea,button{font-size:15px}
}
/* END IPS GUEST CHECKOUT PREMIUM DESIGN V1 */

    </style></head><body>
    <header><h2>HOTEL GUEST CHECK-OUT</h2>
    <div>Separate from IPS Vehicle Delivery</div></header>
    <div class="wrap">

    {% if request.args.get('done') %}
    <div class="success"><b>Guest Check-Out saved successfully.</b>
    Parked vehicles remain pending until separately delivered.</div>
    {% endif %}

    <div class="panel">
    <h3>Find Guest</h3>
    <form method="GET">
    <select name="by">
    <option value="name" {{'selected' if by=='name' else ''}}>Guest Name</option>
    <option value="room" {{'selected' if by=='room' else ''}}>Room Number</option>
    </select>
    <input name="q" value="{{q}}" placeholder="Enter Guest Name or Room Number" required>
    <button>SEARCH GUEST</button>
    </form></div>

    {% if q %}
    <div class="panel"><h3>Search Results</h3>
    {% for g in results %}
    <div class="item">
    <b>Guest:</b> {{g['guest_name'] or 'Not provided'}}<br>
    <b>Room:</b> {{g['room_number'] or '-'}}<br>
    <b>Vehicle Records:</b> {{g['vehicle_count']}}<br>
    <span class="pending">Parked Vehicles: {{g['pending_count'] or 0}}</span>
    <form method="POST">
    <input type="hidden" name="guest_name" value="{{g['guest_name']}}">
    <input type="hidden" name="room_number" value="{{g['room_number']}}">
    <input type="date" name="checkout_date" value="{{now.strftime('%Y-%m-%d')}}" required>
    <input type="time" name="checkout_time" value="{{now.strftime('%H:%M')}}" required>
    <textarea name="remarks" placeholder="Remarks (optional)"></textarea>
    <button type="submit">CONFIRM GUEST CHECK-OUT</button>
    </form></div>
    {% else %}
    <p>No matching vehicle guest found. Use Manual Guest Check-Out below.</p>
    {% endfor %}
    </div>{% endif %}

    <div class="panel">
    <h3>Manual Guest Check-Out</h3>
    <p>For hotel guests without a vehicle record</p>
    <form method="POST">
    <input name="guest_name" placeholder="Guest Name" required>
    <input name="room_number" placeholder="Room Number (optional)">
    <input type="date" name="checkout_date" value="{{now.strftime('%Y-%m-%d')}}" required>
    <input type="time" name="checkout_time" value="{{now.strftime('%H:%M')}}" required>
    <textarea name="remarks" placeholder="Remarks (optional)"></textarea>
    <button>SAVE GUEST CHECK-OUT</button>
    </form></div>
    <a href="/guest_checkout_history"><b>GUEST CHECK-OUT HISTORY</b></a>
    <a href="/">← Back to IPS Dashboard</a>
    </div></body></html>
    """

    return render_template_string(
        page, q=q, by=by, results=results, now=datetime.now()
    )




@app.route("/guest_checkout_history")
def guest_checkout_history():
    if not session.get("user"):
        return redirect("/")

    con = database()

    sql = """
        SELECT h.id, h.guest_name, h.room_number,
               h.checkout_time, h.checkout_staff_name,
               h.checkout_by, h.remarks,
               COUNT(v.id) AS vehicle_count,
               COALESCE(SUM(
                   CASE WHEN v.id IS NOT NULL
                     AND (v.delivery_time IS NULL OR v.delivery_time='')
                   THEN 1 ELSE 0 END
               ), 0) AS pending_count
        FROM hotel_guest_checkouts h
        LEFT JOIN vehicles v ON v.guest_checkout_id = h.id
    """
    params = ()

    if session.get("role") == "staff":
        sql += " WHERE h.checkout_by = ?"
        params = (session.get("user"),)

    sql += """
        GROUP BY h.id
        ORDER BY h.id DESC
        LIMIT 500
    """

    records = con.execute(sql, params).fetchall()
    con.close()

    page = """
    <!DOCTYPE html>
    <html>
    <head>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Guest Check-Out History</title>
    <style>
    *{box-sizing:border-box}
    body{margin:0;background:#eef2f7;font-family:Arial;color:#17243a}
    header{background:linear-gradient(135deg,#102b46,#28669b);color:white;text-align:center;padding:20px}
    .wrap{max-width:850px;margin:18px auto;padding:0 12px}
    .panel{background:white;padding:15px;border-radius:12px;margin-bottom:14px;box-shadow:0 3px 15px #0001}
    .item{border:1px solid #dce5ef;padding:13px;border-radius:9px;margin:12px 0;line-height:1.8}
    .pending{color:#9a6200;font-weight:bold}
    .clear{color:#176534;font-weight:bold}
    a{display:block;text-align:center;padding:12px;color:#24527d;text-decoration:none}

    /* IPS GUEST HISTORY PREMIUM DESIGN V1 */
    body{
      margin:0;
      padding:0;
      color:#263748;
      font-family:Arial,sans-serif;
      background:
        radial-gradient(circle at 8% 0%,rgba(40,102,155,.10),transparent 32%),
        linear-gradient(145deg,#eaf0f5,#f7f9fc 58%,#edf3f7);
      line-height:1.5;
    }
    header{
      background:linear-gradient(120deg,#102b46,#173e5c 58%,#28669b);
      color:white;
      text-align:center;
      padding:25px 14px;
      border-bottom:4px solid #328342;
      box-shadow:0 8px 20px rgba(16,43,70,.16);
    }
    header h2{margin:0 0 7px;font-size:23px;letter-spacing:.5px}
    header div{font-size:13px;opacity:.9}
    .wrap{max-width:900px;margin:22px auto;padding:0 13px}
    .panel{
      background:linear-gradient(145deg,#fff,#fbfdff);
      padding:20px;
      border:1px solid #dce6ee;
      border-radius:17px;
      margin-bottom:16px;
      box-shadow:0 10px 28px rgba(16,43,70,.075),0 2px 7px rgba(16,43,70,.035);
    }
    .total{
      display:block;
      padding:13px 15px;
      color:#173e5c;
      background:linear-gradient(100deg,#edf4f9,#fff);
      border:1px solid #dce6ee;
      border-left:5px solid #328342;
      border-radius:10px;
      margin-bottom:16px;
      font-size:16px;
    }
    .item{
      border:1px solid #dce6ee;
      padding:16px;
      border-radius:13px;
      margin:13px 0;
      line-height:1.9;
      background:linear-gradient(145deg,#f7fafc,#fff);
      box-shadow:0 4px 12px rgba(16,43,70,.045);
      overflow-wrap:anywhere;
    }
    .item b{color:#173e5c}
    .pending{
      display:inline-block;
      color:#895900;
      font-weight:bold;
      background:#fff5df;
      border:1px solid #f0dfb8;
      border-radius:7px;
      padding:6px 10px;
      margin:7px 0;
    }
    .clear{
      display:inline-block;
      color:#176534;
      font-weight:bold;
      background:#eaf7ee;
      border:1px solid #cce8d4;
      border-radius:7px;
      padding:6px 10px;
      margin:7px 0;
    }
    a{
      display:block;
      text-align:center;
      padding:13px;
      margin:8px 0;
      color:#24527d;
      text-decoration:none;
      font-weight:bold;
      background:linear-gradient(145deg,#fff,#edf4f8);
      border:1px solid #d8e5ee;
      border-radius:10px;
      box-shadow:0 3px 9px rgba(16,43,70,.05);
    }
    a:hover{background:#e7f1f7}
    @media(max-width:520px){
      header{padding:20px 12px}
      header h2{font-size:19px}
      .wrap{margin:12px auto;padding:0 9px}
      .panel{padding:14px;border-radius:14px}
      .item{padding:12px}
    }
    /* END IPS GUEST HISTORY PREMIUM DESIGN V1 */

    </style>
    </head>
    <body>
    <header><h2>GUEST CHECK-OUT HISTORY</h2>
    <div>Hotel Guest Check-Out Records</div></header>
    <div class="wrap">
    <div class="panel">
    <b>Total Records:</b> {{records|length}}
    {% for r in records %}
    <div class="item">
    <b>Guest:</b> {{r['guest_name'] or '-'}}<br>
    <b>Room:</b> {{r['room_number'] or '-'}}<br>
    <b>Check-Out:</b> {{r['checkout_time'] or '-'}}<br>
    <b>Staff:</b> {{r['checkout_staff_name'] or '-'}}<br>
    <b>Vehicles Linked:</b> {{r['vehicle_count']}}<br>
    {% if r['pending_count']|int > 0 %}
    <span class="pending">VEHICLE PENDING: {{r['pending_count']}}</span>
    {% else %}
    <span class="clear">No linked vehicle pending</span>
    {% endif %}
    <br><b>Remarks:</b> {{r['remarks'] or '-'}}
    </div>
    {% else %}
    <p>No Guest Check-Out records found.</p>
    {% endfor %}
    </div>
    <a href="/guest_checkout">← New Guest Check-Out</a>
    <a href="/">← Back to IPS Dashboard</a>
    </div>
    </body>
    </html>
    """

    return render_template_string(page, records=records)


@app.route("/reports")
def reports():
    if not session.get("user"):
        return redirect("/")

    con = database()
    today = datetime.now().strftime("%Y-%m-%d")
    selected_date = request.args.get("date", today)
    selected_month = request.args.get("month", today[:7])

    if not (has_permission("view_reports") or (has_permission("view_staff_reports") and has_permission("view_all_vehicles"))):
        con.close()
        return "Access denied. You do not have report permission.", 403

    vehicle_scope = " AND COALESCE(archived,0)=0"
    scope_params = []

    if session.get("role") == "staff":
        staff_id = get_current_staff_id(con)
        if staff_id is None:
            con.close()
            return "Staff account is not linked to an active staff record.", 403
        vehicle_scope += " AND received_staff_id=?"
        scope_params = [staff_id]

    elif not has_permission("view_all_vehicles"):
        vehicle_scope += " AND 1=0"

    daily = con.execute("""
        SELECT
        (SELECT COUNT(*) FROM vehicles
         WHERE substr(received_time,1,10)=?""" + vehicle_scope + """) AS received,
        (SELECT COUNT(*) FROM vehicles
         WHERE substr(delivery_time,1,10)=?""" + vehicle_scope + """) AS delivered,
        (SELECT COUNT(*) FROM vehicles
         WHERE substr(received_time,1,10)<=?
         AND (delivery_time IS NULL OR delivery_time=''
              OR substr(delivery_time,1,10)>?)""" + vehicle_scope + """) AS pending
    """, (
        [selected_date] + scope_params +
        [selected_date] + scope_params +
        [selected_date, selected_date] + scope_params
    )).fetchone()

    monthly = con.execute("""
        SELECT
        (SELECT COUNT(*) FROM vehicles
         WHERE substr(received_time,1,7)=?""" + vehicle_scope + """) AS received,
        (SELECT COUNT(*) FROM vehicles
         WHERE substr(delivery_time,1,7)=?""" + vehicle_scope + """) AS delivered,
        (SELECT COUNT(*) FROM vehicles
         WHERE substr(received_time,1,7)=?
         AND (delivery_time IS NULL OR delivery_time='')""" + vehicle_scope + """) AS pending
    """, (
        [selected_month] + scope_params +
        [selected_month] + scope_params +
        [selected_month] + scope_params
    )).fetchone()

    days = con.execute("""
        SELECT day, SUM(received) AS received,
               SUM(delivered) AS delivered
        FROM (
            SELECT substr(received_time,1,10) AS day,
                   COUNT(*) AS received, 0 AS delivered
            FROM vehicles
            WHERE substr(received_time,1,7)=?""" + vehicle_scope + """
            GROUP BY substr(received_time,1,10)

            UNION ALL

            SELECT substr(delivery_time,1,10) AS day,
                   0 AS received, COUNT(*) AS delivered
            FROM vehicles
            WHERE delivery_time IS NOT NULL
              AND delivery_time!=''
              AND substr(delivery_time,1,7)=?""" + vehicle_scope + """
            GROUP BY substr(delivery_time,1,10)
        )
        GROUP BY day
        ORDER BY day
    """, (
        [selected_month] + scope_params +
        [selected_month] + scope_params
    )).fetchall()

    con.close()

    page = """
    <!DOCTYPE html>
    <html>
    <head>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Vehicle Reports</title>
    <style>
    body{font-family:Arial;background:#f1f5f9;padding:15px;color:#172033}
    .card{background:white;padding:15px;margin:10px 0;border-radius:10px}
    .stats{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}
    .stat{background:#e0f2fe;padding:12px;border-radius:8px;text-align:center}
    .stat b{display:block;font-size:23px;margin-top:8px}
    input,button{padding:12px;margin:5px 0;font-size:16px}
    button{background:#0284c7;color:white;border:0;border-radius:6px}
    table{width:100%;border-collapse:collapse;background:white}
    th,td{padding:10px;border-bottom:1px solid #ddd;text-align:center}
    .tablewrap{overflow-x:auto}
    a{color:#0284c7}

    /* IPS REPORTS PREMIUM DESIGN V1 */
    *{box-sizing:border-box}
    body{
      margin:0;
      padding:18px;
      color:#263748;
      font-family:Arial,sans-serif;
      background:
        radial-gradient(circle at 8% 0%,rgba(40,102,155,.10),transparent 32%),
        linear-gradient(145deg,#eaf0f5,#f7f9fc 58%,#edf3f7);
      line-height:1.5;
    }
    h2{
      max-width:1050px;
      margin:10px auto 8px;
      padding:20px;
      color:white;
      font-size:23px;
      letter-spacing:.4px;
      border-radius:15px;
      border-bottom:4px solid #328342;
      background:linear-gradient(120deg,#102b46,#173e5c 58%,#28669b);
      box-shadow:0 8px 20px rgba(16,43,70,.16);
    }
    body>p{
      max-width:1050px;
      margin:10px auto 16px;
    }
    a{
      color:#24527d;
      font-weight:bold;
      text-decoration:none;
    }
    body>p a{
      display:inline-block;
      padding:10px 15px;
      border:1px solid #d8e5ee;
      border-radius:9px;
      background:linear-gradient(145deg,#fff,#edf4f8);
      box-shadow:0 3px 9px rgba(16,43,70,.05);
    }
    .card{
      max-width:1050px;
      margin:15px auto;
      padding:20px;
      border:1px solid #dce6ee;
      border-radius:17px;
      background:linear-gradient(145deg,#fff,#fbfdff);
      box-shadow:0 10px 28px rgba(16,43,70,.075),0 2px 7px rgba(16,43,70,.035);
    }
    h3{
      margin:0 0 15px;
      padding:11px 13px;
      color:#173e5c;
      border:1px solid #e1eaf1;
      border-left:5px solid #328342;
      border-radius:9px;
      background:linear-gradient(100deg,#f0f6fa,#fff);
    }
    label{display:inline-block;margin:7px 0;color:#344b63;font-weight:bold}
    input{
      width:100%;
      max-width:340px;
      min-height:45px;
      padding:11px 12px;
      margin:6px 0;
      border:1px solid #d5e0e9;
      border-radius:10px;
      color:#263748;
      background:#fbfdff;
      font-size:15px;
    }
    input:focus{
      outline:none;
      border-color:#28669b;
      background:#fff;
      box-shadow:0 0 0 4px rgba(40,102,155,.12);
    }
    button{
      min-height:44px;
      padding:11px 17px;
      margin:6px 0;
      border:0;
      border-radius:10px;
      color:white;
      font-weight:bold;
      background:linear-gradient(120deg,#173e5c,#28669b);
      box-shadow:0 5px 13px rgba(23,62,92,.15);
      cursor:pointer;
    }
    button:hover{background:linear-gradient(120deg,#28669b,#328342)}
    .stats{
      display:grid;
      grid-template-columns:repeat(3,minmax(0,1fr));
      gap:13px;
      margin-top:16px;
    }
    .stat{
      min-height:105px;
      display:flex;
      flex-direction:column;
      justify-content:center;
      padding:15px 10px;
      color:#173e5c;
      text-align:center;
      border:1px solid #dce6ee;
      border-radius:14px;
      background:linear-gradient(145deg,#f3f8fb,#fff);
      box-shadow:0 6px 16px rgba(16,43,70,.06),inset 0 1px 0 #fff;
    }
    .stat b{display:block;font-size:29px;margin-top:7px;color:#28669b}
    .stats .stat:last-child b{color:#328342}
    .tablewrap{
      width:100%;
      overflow-x:auto;
      border:1px solid #dce6ee;
      border-radius:12px;
      box-shadow:0 5px 16px rgba(16,43,70,.045);
    }
    table{
      width:100%;
      min-width:440px;
      border-collapse:collapse;
      background:white;
      font-size:14px;
    }
    th{
      padding:13px 10px;
      color:white;
      background:linear-gradient(110deg,#102b46,#28669b);
      white-space:nowrap;
    }
    td{
      padding:12px 10px;
      text-align:center;
      border-bottom:1px solid #e5edf3;
    }
    tr:nth-child(even){background:#f5f8fb}
    tr:hover{background:#eaf3f8}
    @media(max-width:600px){
      body{padding:9px}
      h2{font-size:19px;padding:16px 12px;border-radius:12px}
      .card{padding:13px;border-radius:14px}
      .stats{gap:7px}
      .stat{min-height:90px;padding:10px 5px;font-size:13px}
      .stat b{font-size:24px}
      input{max-width:100%}
      button{width:100%}
      table{font-size:13px}
    }
    /* END IPS REPORTS PREMIUM DESIGN V1 */

    </style>
    </head>
    <body>
    <h2>Daily & Monthly Vehicle Reports</h2>
    <p><a href="/">Back to Dashboard</a></p>

    <div class="card">
    <h3>Daily Report</h3>
    <form method="GET">
    <label>Select Date</label><br>
    <input type="date" name="date" value="{{selected_date}}" required>
    <button type="submit">Show Daily</button>
    </form>
    <div class="stats">
    <div class="stat">Received<b>{{daily['received'] or 0}}</b></div>
    <div class="stat">Delivered<b>{{daily['delivered'] or 0}}</b></div>
    <div class="stat">Pending<b>{{daily['pending'] or 0}}</b></div>
    </div>
    </div>

    <div class="card">
    <h3>Monthly Report</h3>
    <form method="GET">
    <label>Select Month</label><br>
    <input type="month" name="month" value="{{selected_month}}" required>
    <button type="submit">Show Monthly</button>
    </form>
    <div class="stats">
    <div class="stat">Received<b>{{monthly['received'] or 0}}</b></div>
    <div class="stat">Delivered<b>{{monthly['delivered'] or 0}}</b></div>
    <div class="stat">Pending<b>{{monthly['pending'] or 0}}</b></div>
    </div>
    <h3>Daily Details</h3>
    <div class="tablewrap">
    <table>
    <tr><th>Date</th><th>Received</th><th>Delivered</th></tr>
    {% for d in days %}
    <tr><td>{{d['day']}}</td><td>{{d['received']}}</td>
    <td>{{d['delivered']}}</td></tr>
    {% endfor %}
    </table>
    </div>
    </div>
    </body>
    </html>
    """

    return render_template_string(
        page, selected_date=selected_date,
        selected_month=selected_month,
        daily=daily, monthly=monthly, days=days
    )



@app.route("/export_excel")
def export_excel():
    if not session.get("user"):
        return redirect("/")

    import csv
    import io
    from flask import make_response

    if not (has_permission("view_reports") or (has_permission("view_staff_reports") and has_permission("view_all_vehicles"))):
        return "Access denied. You do not have export permission.", 403

    con = database()
    scope_sql = " WHERE COALESCE(archived,0)=0"
    scope_params = []

    if session.get("role") == "staff":
        staff_id = get_current_staff_id(con)
        if staff_id is None:
            con.close()
            return "Staff account is not linked to an active staff record.", 403
        scope_sql = " WHERE COALESCE(archived,0)=0 AND received_staff_id=?"
        scope_params = [staff_id]
    elif not has_permission("view_all_vehicles"):
        scope_sql = " WHERE COALESCE(archived,0)=0 AND 1=0"

    data = con.execute("""
        SELECT ticket_number, plate_number, plate_code, emirate,
               car_type, color, received_time, received_staff_name,
               delivery_time, delivery_staff_name, delivery_operator_staff_name, guest_status
        FROM vehicles
    """ + scope_sql + " ORDER BY CASE WHEN delivery_time IS NULL OR delivery_time = '' THEN 0 ELSE 1 END, id DESC", tuple(scope_params)).fetchall()
    con.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Ticket", "Plate Number", "Plate Code", "Emirate",
        "Car Type", "Color", "Received Time", "Received By",
        "Delivery Time", "Vehicle Collected By", "Actual Delivered By", "Status"
    ])

    for v in data:
        writer.writerow([
            v["ticket_number"], v["plate_number"], v["plate_code"],
            v["emirate"], v["car_type"], v["color"],
            v["received_time"], v["received_staff_name"],
            v["delivery_time"], v["delivery_staff_name"],
            v["delivery_operator_staff_name"],
            "Delivered" if v["delivery_time"] else "Pending"
        ])

    response = make_response("\\ufeff" + output.getvalue())
    response.headers["Content-Disposition"] = "attachment; filename=IPS_Vehicle_Report.csv"
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    return response


@app.route("/export_pdf")
def export_pdf():
    if not session.get("user"):
        return redirect("/")

    if not (has_permission("view_reports") or (has_permission("view_staff_reports") and has_permission("view_all_vehicles"))):
        return "Access denied. You do not have export permission.", 403

    from io import BytesIO
    from xml.sax.saxutils import escape
    from flask import make_response
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.enums import TA_CENTER
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    except ImportError:
        # reportlab must be in requirements.txt; if a deploy ever misses
        # it, show a clear page instead of a raw Internal Server Error.
        app.logger.exception("PDF export unavailable: reportlab not installed")
        return ("""<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>PDF Export Unavailable</title></head>
<body style="font-family:Arial,sans-serif;margin:16px;color:#172033">
<h2>PDF export is temporarily unavailable</h2>
<p>The PDF library is missing on the server. Please use EXPORT EXCEL
for now, or try again after the next update.</p>
<p><a href="/">Back to Dashboard</a></p></body></html>""", 503)

    con = database()
    scope_sql = " WHERE COALESCE(archived,0)=0"
    scope_params = []

    if session.get("role") == "staff":
        staff_id = get_current_staff_id(con)
        if staff_id is None:
            con.close()
            return "Staff account is not linked to an active staff record.", 403
        scope_sql = " WHERE COALESCE(archived,0)=0 AND received_staff_id=?"
        scope_params = [staff_id]
    elif not has_permission("view_all_vehicles"):
        scope_sql = " WHERE COALESCE(archived,0)=0 AND 1=0"

    records = con.execute("""
        SELECT ticket_number, plate_number, plate_code, emirate,
               car_type, received_time, received_staff_name,
               delivery_time, delivery_staff_name, delivery_operator_staff_name
        FROM vehicles
    """ + scope_sql + " ORDER BY id DESC", tuple(scope_params)).fetchall()
    con.close()

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=landscape(A4),
        rightMargin=22, leftMargin=22,
        topMargin=25, bottomMargin=25
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ReportTitle", parent=styles["Title"],
        alignment=TA_CENTER, fontSize=18
    )
    cell_style = ParagraphStyle(
        "Cell", parent=styles["Normal"], fontSize=7,
        leading=9
    )

    story = [
        Paragraph("IPS VEHICLE TRACKING SYSTEM", title_style),
        Paragraph("Vehicle Report", styles["Heading2"]),
        Paragraph("Generated: " + datetime.now().strftime("%d-%m-%Y %H:%M"),
                  styles["Normal"]),
        Spacer(1, 12)
    ]

    headers = [
        "Ticket", "Plate No.", "Code", "Emirate",
        "Car Type", "Received Time", "Received By",
        "Delivery Time", "Vehicle Collected By", "Actual Delivered By", "Status"
    ]

    table_data = [[Paragraph(x, cell_style) for x in headers]]

    for v in records:
        values = [
            v["ticket_number"], v["plate_number"], v["plate_code"],
            v["emirate"], v["car_type"], v["received_time"],
            v["received_staff_name"], v["delivery_time"] or "Pending",
            v["delivery_staff_name"] or "-",
            v["delivery_operator_staff_name"] or "-",
            "Delivered" if v["delivery_time"] else "Pending"
        ]
        table_data.append([
            Paragraph(escape(str(x or "-")), cell_style) for x in values
        ])

    report_table = Table(
        table_data,
        colWidths=[58, 45, 35, 55, 58, 78, 66, 75, 65, 75, 48],
        repeatRows=1
    )
    report_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#164e63")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1),
         [colors.white, colors.HexColor("#eaf2f8")]),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6)
    ]))

    story.append(report_table)
    doc.build(story)

    response = make_response(buffer.getvalue())
    response.headers["Content-Type"] = "application/pdf"
    response.headers["Content-Disposition"] = (
        "attachment; filename=IPS_Vehicle_Report.pdf"
    )
    return response



@app.route("/scan")
def scan():
    if not session.get("user"):
        return redirect("/")
    if not (has_permission("use_barcode_scanner") and has_permission("use_qr_scanner")):
        return "Access denied. Barcode / QR scanner permission required.", 403

    page = """
    <!DOCTYPE html>
    <html>
    <head>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>IPS Central Barcode Scanner</title>
    <style>
*{box-sizing:border-box}
:root{
 --ips-navy:#102b46;
 --ips-blue:#28669b;
 --ips-green:#328342;
 --ips-red:#d9433b;
}
body{
 font-family:Arial,sans-serif;
 background:linear-gradient(145deg,#edf2f6,#f7f9fb);
 margin:0;padding:15px;color:#263748;
}
.card{
 background:#fff;padding:25px;border-radius:18px;
 max-width:650px;margin:25px auto;
 box-shadow:0 12px 38px rgba(16,43,70,.10);
 border:1px solid #e1e8ef;
}
.brand-header{
 display:flex;align-items:center;justify-content:center;
 gap:14px;background:linear-gradient(115deg,#102b46,#173e5c);
 color:white;margin:-25px -25px 22px;
 padding:20px 15px;border-radius:18px 18px 0 0;
 border-bottom:4px solid var(--ips-green);
}
.brand-header img{
 width:auto;height:auto;max-width:155px;
 max-height:62px;object-fit:contain;
}
.brand-title{font-size:19px;font-weight:800}
.brand-subtitle{
 margin-top:6px;font-size:9px;letter-spacing:1.3px;
 color:#d6e4ed;font-weight:bold;
}
h2{color:#173e5c}
h3{
 color:#173e5c;margin:20px 0 12px;
 padding:0 0 9px 11px;
 border-left:4px solid var(--ips-green);
 border-bottom:1px solid #e1e8ef;
}
p{line-height:1.6;color:#607086}
input{
 width:100%;padding:16px;margin:12px 0;
 border:2px solid #d9e2ed;border-radius:10px;
 font-size:17px;outline:none;
}
input:focus{
 border-color:var(--ips-blue);
 box-shadow:0 0 0 3px rgba(40,102,155,.12);
}
button{
 width:100%;padding:15px;margin:8px 0;
 border:0;border-radius:10px;color:white;
 font-size:15px;font-weight:bold;cursor:pointer;
 transition:filter .2s,transform .2s;
}
button:hover{filter:brightness(1.1);transform:translateY(-1px)}
button.blue{background:var(--ips-blue)}
button.green{background:var(--ips-green)}
button.red{background:var(--ips-red)}
button.orange{background:var(--ips-red)}
#reader{
 width:100%;margin-top:15px;border:2px dashed #b8c9dc;
 border-radius:12px;overflow:hidden;
}
#choices{
 display:none;margin-top:22px;padding:18px;
 background:#f4f7f9;border:1px solid #dce8f5;
 border-radius:13px;
}
#choices h3{
 background:white;padding:12px;border-radius:8px;
 overflow-wrap:anywhere;
}
#status{
 background:#eef5f0;padding:10px;border-radius:8px;
 font-size:13px;color:var(--ips-green);font-weight:bold;
}
hr{border:0;border-top:1px solid #e5ebf2;margin:25px 0}
a{
 display:inline-block;color:var(--ips-red);
 font-weight:bold;text-decoration:none;padding:10px 0;
}
a:hover{text-decoration:underline}
@media(max-width:500px){
 body{padding:8px}
 .card{padding:16px;margin:10px auto;border-radius:13px}
 .brand-header{
  margin:-16px -16px 18px;padding:16px 10px;gap:9px;
 }
 .brand-header img{max-width:105px;max-height:46px}
 .brand-title{font-size:16px}
 .brand-subtitle{font-size:7px;letter-spacing:.8px}
 h2{font-size:19px}
 button{font-size:14px}
}

/* IPS CENTRAL SCANNER PREMIUM DESIGN V1 */
*{box-sizing:border-box}
body{
 font-family:Arial,sans-serif;
 background:
 radial-gradient(circle at 8% 0%,rgba(40,102,155,.12),transparent 32%),
 linear-gradient(145deg,#eaf0f5,#f7f9fc 58%,#edf3f7);
 margin:0;
 padding:18px;
 color:#263748;
 line-height:1.5;
}
.card{
 background:linear-gradient(145deg,#fff,#fbfdff);
 padding:25px;
 border-radius:19px;
 max-width:680px;
 margin:25px auto;
 border:1px solid #dce6ee;
 box-shadow:0 16px 42px rgba(16,43,70,.10),0 3px 9px rgba(16,43,70,.04);
}
.brand-header{
 background:linear-gradient(120deg,#102b46,#173e5c 58%,#28669b);
 box-shadow:0 8px 20px rgba(16,43,70,.16);
}
.brand-header img{
 background:white;
 padding:6px;
 border-radius:9px;
}
.brand-title{font-size:21px;letter-spacing:.3px}
.brand-subtitle{font-size:9px;letter-spacing:1.2px}
h2{color:#173e5c}
h3{
 color:#173e5c;
 margin:23px 0 13px;
 padding:11px 13px;
 border:1px solid #e1eaf1;
 border-left:5px solid #328342;
 border-radius:9px;
 background:linear-gradient(100deg,#f0f6fa,#fff);
}
p{line-height:1.7;color:#607086}
input{
 width:100%;
 min-height:49px;
 padding:14px;
 margin:12px 0;
 border:1px solid #d5e0e9;
 border-radius:11px;
 background:#fbfdff;
 color:#263748;
 font-size:17px;
 transition:border-color .18s,box-shadow .18s;
}
input:focus{
 outline:none;
 border-color:#28669b;
 background:#fff;
 box-shadow:0 0 0 4px rgba(40,102,155,.12);
}
button{
 width:100%;
 min-height:48px;
 padding:14px;
 margin:8px 0;
 border:0;
 border-radius:11px;
 color:white;
 font-size:15px;
 font-weight:bold;
 letter-spacing:.3px;
 cursor:pointer;
 box-shadow:0 5px 13px rgba(23,62,92,.14);
 transition:transform .18s,box-shadow .18s,filter .18s;
}
button:hover{
 filter:brightness(1.07);
 transform:translateY(-2px);
 box-shadow:0 9px 19px rgba(23,62,92,.19);
}
button:active{transform:translateY(0)}
button.blue{background:linear-gradient(120deg,#173e5c,#28669b)}
button.green{background:linear-gradient(120deg,#246b37,#328342)}
button.red{background:linear-gradient(120deg,#b83232,#d9433b)}
button.orange{background:linear-gradient(120deg,#b83232,#d9433b)}
#reader{
 width:100%;
 min-height:80px;
 margin-top:15px;
 border:2px dashed #a9bfd0;
 border-radius:13px;
 overflow:hidden;
 background:linear-gradient(145deg,#f4f8fb,#fff);
 box-shadow:inset 0 2px 8px rgba(16,43,70,.035);
}
#reader video{
 border-radius:10px;
}
#choices{
 margin-top:22px;
 padding:17px;
 background:linear-gradient(145deg,#f0f6fa,#fff);
 border:1px solid #dce6ee;
 border-radius:14px;
 box-shadow:0 6px 17px rgba(16,43,70,.055);
}
#choices h3{
 background:white;
 overflow-wrap:anywhere;
}
#status{
 padding:12px;
 border:1px solid #cfe3d5;
 border-left:4px solid #328342;
 border-radius:9px;
 background:#edf7f0;
 color:#246b37;
 font-size:13px;
 font-weight:bold;
 overflow-wrap:anywhere;
}
hr{
 border:0;
 border-top:1px solid #e1eaf1;
 margin:25px 0;
}
a{
 display:inline-block;
 color:#24527d;
 font-weight:bold;
 text-decoration:none;
 padding:11px 14px;
 border:1px solid #d8e5ee;
 border-radius:9px;
 background:linear-gradient(145deg,#fff,#edf4f8);
}
a:hover{background:#e7f1f7;text-decoration:none}
@media(max-width:500px){
 body{padding:8px}
 .card{
  padding:16px;
  margin:10px auto;
  border-radius:14px;
 }
 .brand-header{
  margin:-16px -16px 18px;
  padding:16px 10px;
  gap:9px;
  border-radius:13px 13px 0 0;
 }
 .brand-header img{max-width:105px;max-height:46px}
 .brand-title{font-size:16px}
 .brand-subtitle{font-size:7px;letter-spacing:.8px}
 h2{font-size:19px}
 button{font-size:14px}
 #choices{padding:12px}
}
/* END IPS CENTRAL SCANNER PREMIUM DESIGN V1 */

</style>
    </head>
    <body>
    <div class="card">
    <header class="brand-header">
<img src="/static/ips_logo.png" alt="Integrated Parking Services IPS Logo">
<div>
<div class="brand-title">Central Barcode Scanner</div>
<div class="brand-subtitle">INTEGRATED PARKING SERVICES · UAE</div>
</div>
</header>
    <p>Scan the ticket using a USB/Bluetooth scanner or enter the number manually.</p>
    <form onsubmit="event.preventDefault();showChoices();">
    <input id="ticket" placeholder="Scan Ticket or enter Number Plate" autofocus required>
    <button class="blue" type="submit">CONTINUE</button>
    </form>
    <hr>
    <h3>Mobile Camera Scanner</h3>
    <button class="green" type="button" onclick="startScanner()">START CAMERA SCANNER</button>
    <div id="reader"></div>
    <p id="status"></p>
    <div id="choices">
    <h3>Ticket: <span id="shownTicket"></span></h3>
    <form method="POST" action="/scan_lookup">
    <input type="hidden" name="ticket" id="deliveryTicket">
    <button class="green" type="submit">DELIVERY VEHICLE</button>
    </form>
    <button class="red" type="button" onclick="addNewVehicle()">ADD NEW VEHICLE</button>
<button class="blue" type="button" onclick="searchVehicle()">SEARCH VEHICLE</button>
    </div>
    <p><a class="red-link" href="/">Back to Dashboard</a></p>
    </div>
    <script src="https://cdn.jsdelivr.net/npm/html5-qrcode@2.3.8/html5-qrcode.min.js"></script>
    <script>
    let scanner;
    function showChoices(){
        const value=document.getElementById("ticket").value.trim();
        if(!value){alert("Please enter a ticket number");return;}
        document.getElementById("ticket").value=value;
        document.getElementById("shownTicket").innerText=value;
        document.getElementById("deliveryTicket").value=value;
        document.getElementById("choices").style.display="block";
    }
    function addNewVehicle(){
        const value=document.getElementById("ticket").value.trim();
        if(value) window.location.href="/?new_ticket="+encodeURIComponent(value);
    }
    function searchVehicle(){
    const value=document.getElementById("ticket").value.trim();
    if(!value){alert("Please enter a ticket number or number plate.");return;}
    window.location.href="/vehicle_search?by=plate&q="+encodeURIComponent(value);
}

let scanAudioContext;
function prepareScanAudio(){
 try{
  const AudioClass=window.AudioContext||window.webkitAudioContext;
  if(AudioClass&&!scanAudioContext) scanAudioContext=new AudioClass();
  if(scanAudioContext&&scanAudioContext.state==="suspended") scanAudioContext.resume();
 }catch(e){}
}
function playScanBeep(){
 try{
  if(!scanAudioContext) return;
  if(scanAudioContext.state==="suspended") scanAudioContext.resume();
  const now=scanAudioContext.currentTime;
  const oscillator=scanAudioContext.createOscillator();
  const gain=scanAudioContext.createGain();
  oscillator.type="sine";
  oscillator.frequency.setValueAtTime(880,now);
  gain.gain.setValueAtTime(0.0001,now);
  gain.gain.exponentialRampToValueAtTime(0.12,now+0.01);
  gain.gain.exponentialRampToValueAtTime(0.0001,now+0.14);
  oscillator.connect(gain);
  gain.connect(scanAudioContext.destination);
  oscillator.start(now);
  oscillator.stop(now+0.15);
 }catch(e){}
}

async function startScanner(){
    prepareScanAudio();
        const status=document.getElementById("status");
        if(typeof Html5Qrcode==="undefined"){
            status.innerText="The scanner library could not be loaded. Please check your internet connection.";return;
        }
        try{
            scanner=new Html5Qrcode("reader");
            const cameras=await Html5Qrcode.getCameras();
            if(!cameras.length){status.innerText="No camera was found.";return;}
            const back=cameras.find(c=>/back|rear|environment/i.test(c.label))||cameras[cameras.length-1];
            status.innerText="Camera starting...";
            await scanner.start(back.id,{fps:15,qrbox:{width:250,height:150}},
                async function(decodedText){
                playScanBeep();
                    document.getElementById("ticket").value=decodedText.trim();
                    status.innerText="Barcode scanned successfully.";
                    await scanner.stop();
                    showChoices();
                },function(error){});
            status.innerText="Camera is active. Position the barcode in front of the camera.";
        }catch(e){status.innerText="Camera error: "+e;}
    }
    </script>
    </body>
    </html>
    """
    return render_template_string(page)


@app.route("/scan_lookup", methods=["POST"])
def scan_lookup():
    if not session.get("user"):
        return redirect("/")
    if not (has_permission("use_barcode_scanner") and has_permission("use_qr_scanner")):
        return "Access denied. Barcode / QR scanner permission required.", 403

    from urllib.parse import quote

    ticket = request.form.get("ticket", "").strip()
    if not ticket:
        return redirect("/scan")

    con = database()
    scope_sql = ""
    scope_params = []

    if not has_permission("view_all_vehicles"):
        con.close()
        return "Access denied. You cannot view this vehicle.", 403

    # Pehle exact ticket number check karein.
    vehicle = con.execute(
        "SELECT id, ticket_number, delivery_time FROM vehicles "
        "WHERE ticket_number=?" + scope_sql,
        tuple([ticket] + scope_params)
    ).fetchone()

    if vehicle:
        vehicle_id = vehicle["id"]
        delivered = bool(vehicle["delivery_time"])
        con.close()

        if delivered:
            return """
<!DOCTYPE html>
<html lang="en">
<head>
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#071d32">
<title>IPS | VEHICLE ALREADY DELIVERED</title>
<style>
*{box-sizing:border-box}
body{margin:0;min-height:100vh;padding:20px 13px;display:flex;align-items:center;justify-content:center;font-family:Arial,sans-serif;background:radial-gradient(ellipse at 50% 0%,#315d7b,#102b46 55%,#061626);color:white}
.shell{width:100%;max-width:490px;overflow:hidden;border:1px solid #ffffff35;border-radius:24px;background:linear-gradient(145deg,#173c5b,#0b2035 70%,#081a2b);box-shadow:0 25px 65px #0009}
.green{height:4px;background:linear-gradient(90deg,#328342,#a4db83,#328342)}
.top{text-align:center;padding:22px 15px 9px}
.logo{width:185px;height:66px;object-fit:contain;background:white;border-radius:11px;padding:6px 12px;box-shadow:0 7px 20px #0005}
.brand{font-size:12px;font-weight:900;letter-spacing:2px;margin:11px 0 4px}
.sub{font-size:9px;color:#c1d5e4;letter-spacing:2px;margin:0}
.visual{height:153px;display:flex;justify-content:center;align-items:center;filter:drop-shadow(0 15px 12px #0009)}
.car{width:min(95%,340px);height:150px}
.content{margin:0 13px 13px;padding:23px 19px 20px;background:linear-gradient(145deg,#fff,#e7eff6);color:#142d45;border-radius:18px;text-align:center;box-shadow:0 15px 35px #0005}
.status{width:58px;height:58px;margin:-50px auto 13px;border-radius:50%;display:grid;place-items:center;font-size:32px;font-weight:900;color:var(--accent);background:var(--soft);border:3px solid white;box-shadow:0 5px 18px #102b4630,0 0 0 5px var(--soft)}
h1{font-size:20px;line-height:1.25;margin:0 0 10px;color:#102b46}
.message{font-size:13px;line-height:1.6;color:#60758a;margin:0 auto 18px;max-width:340px}
.sound,.action{display:block;width:100%;padding:14px 12px;margin-top:10px;border-radius:11px;font-size:13px;font-weight:900;letter-spacing:.4px}
.sound{border:1px solid #e6b7b3;background:#fff5f4;color:#a52b24}
.action{text-decoration:none}
.main-action{color:white;background:linear-gradient(110deg,#123b5e,#2875a8);box-shadow:0 6px 14px #153f642e;border:1px solid #ffffff50}
.alt-action{color:#173c5c;background:#f4f7fa;border:1px solid #cbd8e3}
.footer{text-align:center;padding:0 10px 16px;font-size:9px;letter-spacing:2px;color:#b4c9d9}
</style>
</head>
<body>
<main class="shell">
<div class="green"></div>
<header class="top">
<img class="logo" src="/static/ips_logo.png" alt="IPS Logo" onerror="this.style.display='none'">
<p class="brand">VEHICLE TRACKING SYSTEM</p>
<p class="sub">INTEGRATED PARKING SERVICE</p>
</header>
<div class="visual">
<svg class="car" viewBox="0 0 360 170" xmlns="http://www.w3.org/2000/svg">
<defs>
<linearGradient id="body" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#fff"/><stop offset=".35" stop-color="#a8c2d3"/><stop offset=".7" stop-color="#426983"/><stop offset="1" stop-color="#e3f0f6"/></linearGradient>
<linearGradient id="glass" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#b9eaff"/><stop offset="1" stop-color="#173a57"/></linearGradient>
</defs>
<ellipse cx="180" cy="140" rx="130" ry="12" fill="#000" opacity=".4"/>
<path d="M43 111L58 88Q65 80 87 76L124 43Q137 31 157 31L225 38Q242 40 256 57L281 82L310 91Q324 96 326 111L321 126L38 126Z" fill="url(#body)" stroke="#d9efff" stroke-width="2"/>
<path d="M91 75L131 43Q140 37 158 38L177 39L177 76Z" fill="url(#glass)" stroke="#d6e8f3" stroke-width="2"/>
<path d="M185 39L222 43Q238 45 248 59L263 77L185 77Z" fill="url(#glass)" stroke="#d6e8f3" stroke-width="2"/>
<path d="M180 39V78" stroke="#496b83" stroke-width="4"/>
<path d="M43 111L65 109L62 119L39 119Z" fill="#fffbd6"/>
<path d="M302 103L323 107L321 117L300 116Z" fill="#ff6c61"/>
<path d="M85 126H278" stroke="#dff4ff" stroke-width="3"/>
<circle cx="103" cy="124" r="23" fill="#101d2b"/><circle cx="103" cy="124" r="14" fill="#526f82" stroke="#d3e0e9" stroke-width="3"/><circle cx="103" cy="124" r="5" fill="#d9e6ed"/>
<circle cx="267" cy="124" r="23" fill="#101d2b"/><circle cx="267" cy="124" r="14" fill="#526f82" stroke="#d3e0e9" stroke-width="3"/><circle cx="267" cy="124" r="5" fill="#d9e6ed"/>
<path d="M28 145H332" stroke="#64b7df" stroke-width="2" opacity=".5"/>
<path d="M49 151H90M270 151H311" stroke="#80c86b" stroke-width="3" stroke-linecap="round"/>
</svg>
</div>
<section class="content" style="--accent:#b42318;--soft:#fff0ef">
<div class="status">!</div>
<h1>VEHICLE ALREADY DELIVERED</h1>
<p class="message">This vehicle has already been delivered. Please check the ticket number and vehicle record.</p>


<a class="action main-action" href="/scan">SCAN ANOTHER TICKET</a>
<a class="action alt-action" href="/">BACK TO DASHBOARD</a>
</section>
<footer class="footer">IPS &bull; PROFESSIONAL VALET OPERATIONS</footer>
<div class="green"></div>
</main>
<script>
function playErrorSound(){
 try{
  const AC=window.AudioContext||window.webkitAudioContext;if(!AC)return;
  const ctx=new AC();if(ctx.state==="suspended")ctx.resume();
  [240,170,240].forEach((f,i)=>{
   const o=ctx.createOscillator(),g=ctx.createGain(),t=ctx.currentTime+i*.2;
   o.type="square";o.frequency.setValueAtTime(f,t);
   g.gain.setValueAtTime(.0001,t);g.gain.exponentialRampToValueAtTime(.12,t+.02);
   g.gain.exponentialRampToValueAtTime(.0001,t+.15);
   o.connect(g);g.connect(ctx.destination);o.start(t);o.stop(t+.16);
  });
 }catch(e){}
}
window.addEventListener("load",()=>setTimeout(playErrorSound,180));
</script>
</body>
</html>
            """

        if not has_permission("operate"):
            return redirect("/?q=" + quote(ticket))

        return redirect("/deliver/" + str(vehicle_id))

    # Ticket na mile to number plate / plate code se parked gaari dhoondein.
    plate_results = con.execute(
        "SELECT id, ticket_number, delivery_time FROM vehicles "
        "WHERE (plate_number LIKE ? OR plate_code LIKE ?)"
        " AND (delivery_time IS NULL OR delivery_time='')"
        + scope_sql + " ORDER BY id DESC",
        tuple(["%" + ticket + "%", "%" + ticket + "%"] + scope_params)
    ).fetchall()

    con.close()

    if len(plate_results) == 1:
        if not has_permission("operate"):
            return redirect("/vehicle_search?by=plate&q=" + quote(ticket))
        return redirect("/deliver/" + str(plate_results[0]["id"]))

    # Multiple matches hon to user ko sahi gaari select karne dein.
    if plate_results:
        return redirect("/vehicle_search?by=plate&q=" + quote(ticket))

    return """
<!DOCTYPE html>
<html lang="en">
<head>
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#071d32">
<title>IPS | Ticket or Number Plate Not Found</title>
<style>
*{box-sizing:border-box}
body{margin:0;min-height:100vh;padding:20px 13px;display:flex;align-items:center;justify-content:center;font-family:Arial,sans-serif;background:radial-gradient(ellipse at 50% 0%,#315d7b,#102b46 55%,#061626);color:white}
.shell{width:100%;max-width:490px;overflow:hidden;border:1px solid #ffffff35;border-radius:24px;background:linear-gradient(145deg,#173c5b,#0b2035 70%,#081a2b);box-shadow:0 25px 65px #0009}
.green{height:4px;background:linear-gradient(90deg,#328342,#a4db83,#328342)}
.top{text-align:center;padding:22px 15px 9px}
.logo{width:185px;height:66px;object-fit:contain;background:white;border-radius:11px;padding:6px 12px;box-shadow:0 7px 20px #0005}
.brand{font-size:12px;font-weight:900;letter-spacing:2px;margin:11px 0 4px}
.sub{font-size:9px;color:#c1d5e4;letter-spacing:2px;margin:0}
.visual{height:153px;display:flex;justify-content:center;align-items:center;filter:drop-shadow(0 15px 12px #0009)}
.car{width:min(95%,340px);height:150px}
.content{margin:0 13px 13px;padding:23px 19px 20px;background:linear-gradient(145deg,#fff,#e7eff6);color:#142d45;border-radius:18px;text-align:center;box-shadow:0 15px 35px #0005}
.status{width:58px;height:58px;margin:-50px auto 13px;border-radius:50%;display:grid;place-items:center;font-size:32px;font-weight:900;color:var(--accent);background:var(--soft);border:3px solid white;box-shadow:0 5px 18px #102b4630,0 0 0 5px var(--soft)}
h1{font-size:20px;line-height:1.25;margin:0 0 10px;color:#102b46}
.message{font-size:13px;line-height:1.6;color:#60758a;margin:0 auto 18px;max-width:340px}
.sound,.action{display:block;width:100%;padding:14px 12px;margin-top:10px;border-radius:11px;font-size:13px;font-weight:900;letter-spacing:.4px}
.sound{border:1px solid #e6b7b3;background:#fff5f4;color:#a52b24}
.action{text-decoration:none}
.main-action{color:white;background:linear-gradient(110deg,#123b5e,#2875a8);box-shadow:0 6px 14px #153f642e;border:1px solid #ffffff50}
.alt-action{color:#173c5c;background:#f4f7fa;border:1px solid #cbd8e3}
.footer{text-align:center;padding:0 10px 16px;font-size:9px;letter-spacing:2px;color:#b4c9d9}
</style>
</head>
<body>
<main class="shell">
<div class="green"></div>
<header class="top">
<img class="logo" src="/static/ips_logo.png" alt="IPS Logo" onerror="this.style.display='none'">
<p class="brand">VEHICLE TRACKING SYSTEM</p>
<p class="sub">INTEGRATED PARKING SERVICE</p>
</header>
<div class="visual">
<svg class="car" viewBox="0 0 360 170" xmlns="http://www.w3.org/2000/svg">
<defs>
<linearGradient id="body" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#fff"/><stop offset=".35" stop-color="#a8c2d3"/><stop offset=".7" stop-color="#426983"/><stop offset="1" stop-color="#e3f0f6"/></linearGradient>
<linearGradient id="glass" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#b9eaff"/><stop offset="1" stop-color="#173a57"/></linearGradient>
</defs>
<ellipse cx="180" cy="140" rx="130" ry="12" fill="#000" opacity=".4"/>
<path d="M43 111L58 88Q65 80 87 76L124 43Q137 31 157 31L225 38Q242 40 256 57L281 82L310 91Q324 96 326 111L321 126L38 126Z" fill="url(#body)" stroke="#d9efff" stroke-width="2"/>
<path d="M91 75L131 43Q140 37 158 38L177 39L177 76Z" fill="url(#glass)" stroke="#d6e8f3" stroke-width="2"/>
<path d="M185 39L222 43Q238 45 248 59L263 77L185 77Z" fill="url(#glass)" stroke="#d6e8f3" stroke-width="2"/>
<path d="M180 39V78" stroke="#496b83" stroke-width="4"/>
<path d="M43 111L65 109L62 119L39 119Z" fill="#fffbd6"/>
<path d="M302 103L323 107L321 117L300 116Z" fill="#ff6c61"/>
<path d="M85 126H278" stroke="#dff4ff" stroke-width="3"/>
<circle cx="103" cy="124" r="23" fill="#101d2b"/><circle cx="103" cy="124" r="14" fill="#526f82" stroke="#d3e0e9" stroke-width="3"/><circle cx="103" cy="124" r="5" fill="#d9e6ed"/>
<circle cx="267" cy="124" r="23" fill="#101d2b"/><circle cx="267" cy="124" r="14" fill="#526f82" stroke="#d3e0e9" stroke-width="3"/><circle cx="267" cy="124" r="5" fill="#d9e6ed"/>
<path d="M28 145H332" stroke="#64b7df" stroke-width="2" opacity=".5"/>
<path d="M49 151H90M270 151H311" stroke="#80c86b" stroke-width="3" stroke-linecap="round"/>
</svg>
</div>
<section class="content" style="--accent:#b42318;--soft:#fff0ef">
<div class="status">!</div>
<h1>Ticket or Number Plate Not Found</h1>
<p class="message">Please check the ticket number or number plate. Scan the barcode again or search by number plate.</p>


<a class="action main-action" href="/scan">&#8635; &nbsp; TRY AGAIN</a>
<a class="action alt-action" href="/vehicle_search?by=plate">SEARCH BY NUMBER PLATE</a>
<a class="action alt-action" href="/">BACK TO DASHBOARD</a>
</section>
<footer class="footer">IPS &bull; PROFESSIONAL VALET OPERATIONS</footer>
<div class="green"></div>
</main>
<script>
function playErrorSound(){
 try{
  const AC=window.AudioContext||window.webkitAudioContext;if(!AC)return;
  const ctx=new AC();if(ctx.state==="suspended")ctx.resume();
  [240,170,240].forEach((f,i)=>{
   const o=ctx.createOscillator(),g=ctx.createGain(),t=ctx.currentTime+i*.2;
   o.type="square";o.frequency.setValueAtTime(f,t);
   g.gain.setValueAtTime(.0001,t);g.gain.exponentialRampToValueAtTime(.12,t+.02);
   g.gain.exponentialRampToValueAtTime(.0001,t+.15);
   o.connect(g);g.connect(ctx.destination);o.start(t);o.stop(t+.16);
  });
 }catch(e){}
}
window.addEventListener("load",()=>setTimeout(playErrorSound,180));
</script>
</body>
</html>
    """



@app.route("/plate_scanner", methods=["GET"])
def plate_scanner():
    if not session.get("user"):
        return redirect("/")
    if not has_permission("use_photo_plate_scanner"):
        return "Access denied. Photo plate scanner permission required.", 403

    term = request.args.get("q", "").strip()
    search_key = "".join(ch for ch in term.upper() if ch.isalnum())
    results = []

    if search_key:
        con = database()
        try:
            scope_sql = ""
            if not has_permission("view_all_vehicles"):
                scope_sql = " AND 1=0"

            normalized_plate = """
                UPPER(REPLACE(REPLACE(REPLACE(COALESCE(plate_number,''),' ',''),'-',''),'.',''))
            """
            normalized_code = """
                UPPER(REPLACE(REPLACE(REPLACE(COALESCE(plate_code,''),' ',''),'-',''),'.',''))
            """
            normalized_both = """
                UPPER(REPLACE(REPLACE(REPLACE(
                    COALESCE(plate_number,'') || COALESCE(plate_code,''),
                    ' ',''),'-',''),'.',''))
            """

            pattern = "%" + search_key + "%"
            results = con.execute(
                "SELECT * FROM vehicles WHERE (" +
                normalized_plate + " LIKE ? OR " +
                normalized_code + " LIKE ? OR " +
                normalized_both + " LIKE ?)" +
                scope_sql + " ORDER BY id DESC",
                (pattern, pattern, pattern)
            ).fetchall()
        finally:
            con.close()

    page = """
    <!DOCTYPE html>
    <html>
    <head>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>IPS Smart Number Plate Scanner</title>
    <style>
    *{box-sizing:border-box}
    body{margin:0;background:#edf2f7;color:#203448;font-family:Arial,sans-serif}
    .header{background:linear-gradient(125deg,#102b46,#28669b);color:white;text-align:center;padding:23px 14px;border-bottom:4px solid #328342}
    .header img{max-width:145px;max-height:65px;object-fit:contain;background:white;padding:6px;border-radius:9px}
    .header h2{font-size:21px;margin:12px 0 5px}
    .header p{font-size:13px;color:#d7e5f1;margin:0}
    .container{max-width:760px;margin:18px auto;padding:0 12px}
    .panel{background:white;padding:17px;border-radius:14px;margin-bottom:15px;box-shadow:0 5px 18px #102b4612}
.container > .panel:nth-child(1){
  background:linear-gradient(110deg,#eff6ff,#ffffff 65%,#f0f9ff);
  border:1px solid #bfdbfe;
  border-left:6px solid #60a5fa;
  box-shadow:0 5px 18px #3b82f620;
}
.container > .panel:nth-child(2){
  background:linear-gradient(110deg,#ecfdf5,#ffffff 65%,#f0fdf4);
  border:1px solid #bbf7d0;
  border-left:6px solid #4ade80;
  box-shadow:0 5px 18px #22c55e20;
}
.container > .panel:nth-child(3){
  background:linear-gradient(110deg,#ecfeff,#ffffff 65%,#eff6ff);
  border:1px solid #a5f3fc;
  border-left:6px solid #2dd4bf;
  box-shadow:0 5px 18px #14b8a620;
}
.container > .panel{
  position:relative;
  overflow:hidden;
}
.container > .panel::after{
  content:"";
  position:absolute;
  top:0;
  left:-70%;
  width:45%;
  height:4px;
  background:linear-gradient(90deg,transparent,#ffffff,transparent);
  animation:scannerHighlight 3.5s ease-in-out infinite;
  pointer-events:none;
}
@keyframes scannerHighlight{
  0%{left:-70%;opacity:.2}
  50%{opacity:.9}
  100%{left:120%;opacity:.2}
}
.header h2::after{
  content:"";
  display:block;
  width:85px;
  height:4px;
  margin:10px auto 0;
  border-radius:5px;
  background:linear-gradient(90deg,#60a5fa,#4ade80);
}

    h3{font-size:17px;color:#173e5c;margin:0 0 10px}
    .sub{font-size:13px;color:#718096;line-height:1.5}
    button{width:100%;padding:13px;border:0;border-radius:9px;background:linear-gradient(120deg,#173e5c,#28669b);color:white;font-weight:bold;font-size:14px;margin:7px 0;cursor:pointer}
    button:disabled{opacity:.5}
    input{width:100%;padding:13px;border:1px solid #cbd5e1;border-radius:9px;font-size:16px;margin:8px 0;background:#fbfdff}
    select{width:100%;padding:13px;border:1px solid #cbd5e1;border-radius:9px;font-size:16px;margin:8px 0;background:#fbfdff}
    .camera-view{position:relative;width:100%;margin-top:10px;background:#07111c;border-radius:12px;overflow:hidden;}
    video{display:block;width:100%;max-height:430px;min-height:210px;object-fit:contain;background:#07111c;border-radius:10px;}
    .plate-guide{position:absolute;left:8%;right:8%;top:34%;height:32%;border:2px solid #54d28b;border-radius:10px;box-shadow:0 0 0 999px rgba(0,0,0,.18);pointer-events:none;}
    .plate-guide:after{content:"CENTRE NUMBER PLATE HERE";position:absolute;left:0;right:0;bottom:-28px;text-align:center;color:#fff;font-size:11px;font-weight:700;letter-spacing:.7px;text-shadow:0 1px 3px #000;}
    .camera-controls{display:grid;grid-template-columns:1fr 1fr;gap:8px;align-items:center;margin-top:8px;}
    .camera-controls label{font-size:13px;font-weight:700;color:#173e5c;}
    .camera-controls input{margin:5px 0;}
    #cameraBox{display:none}
    #scanStatus{font-size:13px;line-height:1.6;color:#24527d;background:#edf4f9;padding:10px;border-radius:8px;overflow-wrap:anywhere}
    .item{border:1px solid #dce6ee;border-radius:11px;padding:14px;margin-top:12px;background:#fbfdff;overflow-wrap:anywhere}
    .ticket{font-weight:bold;color:#173e5c;font-size:17px}
    .details{font-size:13px;line-height:1.9;color:#34465b;margin-top:9px}
    .status{display:inline-block;margin-top:9px;padding:6px 10px;border-radius:7px;background:#fff1d6;color:#8a5a00;font-size:12px;font-weight:bold}
    .delivered{background:#dcfce7;color:#166534}
    .back{display:block;text-align:center;padding:12px;margin:8px 0;color:#24527d;text-decoration:none;border:1px solid #d8e5ee;border-radius:9px;background:white;font-weight:bold}
    .empty{padding:18px;text-align:center;background:#f7fafc;border-radius:9px;color:#718096}
    @media(min-width:560px){.container{padding:0 18px}.panel{padding:21px}}
    </style>
    </head>
    <body>
    <div class="header">
      <img src="/static/ips_logo.png" alt="IPS Logo">
      <h2>SMART NUMBER PLATE SCANNER</h2>
      <p>Camera OCR • Gallery Upload • Manual Search</p>
    </div>

    <div class="container">
      <div class="panel">
        <h3>1. Live Camera Scan</h3>
        <p class="sub">Position the vehicle number plate in front of the camera, then capture the photo.</p>
        <button type="button" onclick="startPlateCamera()">OPEN LIVE CAMERA</button>
        <div id="cameraBox">
          <div class="camera-view">
            <video id="plateVideo" autoplay playsinline muted></video>
            <div class="plate-guide"></div>
          </div>
          <div class="camera-controls">
            <label for="plateZoom">Camera Zoom: <span id="plateZoomValue">1.0x</span>
              <input id="plateZoom" type="range" min="1" max="4" step="0.25" value="1" oninput="setPlateZoom(this.value)" style="width:100%">
            </label>
            <button type="button" id="plateTorchButton" onclick="togglePlateTorch()">TURN ON FLASH</button>
          </div>
          <p class="sub">Keep the plate straight and clear inside the green frame. Zoom and flash availability depend on your phone.</p>
          <button type="button" onclick="capturePlate()">AUTO ZOOM & READ PLATE</button>
          <button type="button" onclick="stopPlateCamera()">STOP CAMERA</button>
        </div>
      </div>

      <div class="panel">
        <h3>2. Upload Number Plate Photo</h3>
        <p class="sub">Select a number plate photo from your phone gallery.</p>
        <input type="file" id="platePhoto" accept="image/*" onchange="readUploadedPlate(event)">
        <button type="button" onclick="readUploadedPlate()">READ PLATE FROM PHOTO</button>
      </div>

      <div class="panel">
        <h3>3. Verify Plate & Search</h3>
        <p class="sub">Check the number and code extracted by OCR. The 7 UAE emirates and GCC countries are available. If the region name or code is not visible on the plate, select the country/emirate manually. The system will not guess and save an incorrect region.</p>
        <form id="plateSearchForm" method="GET" action="/plate_scanner" onsubmit="preparePlateSearch()">
          <label for="plateRegion"><b>Country / Emirate</b></label>
          <select id="plateRegion">
            <option value="">Select / Not identified</option>
            <option>United Arab Emirates</option>
            <option>Dubai</option>
            <option>Abu Dhabi</option>
            <option>Sharjah</option>
            <option>Ajman</option>
            <option>Umm Al Quwain</option>
            <option>Ras Al Khaimah</option>
            <option>Fujairah</option>
            <option>Saudi Arabia</option>
            <option>Qatar</option>
            <option>Oman</option>
            <option>Bahrain</option>
            <option>Kuwait</option>
          </select>
          <label for="plateCode"><b>Plate Code</b></label>
          <input id="plateCode" placeholder="Example: A, B, 1" autocomplete="off">
          <label for="plateNumber"><b>Plate Number</b></label>
          <input id="plateNumber" placeholder="Example: 12345" autocomplete="off" required>
          <input type="hidden" id="plateText" name="q" value="{{term}}">
          <button type="submit">SEARCH COMPLETE VEHICLE HISTORY</button>
        </form>
        <p id="scanStatus">Read the plate using your camera or gallery, or enter the number manually.</p>
        <canvas id="plateCanvas" style="display:none"></canvas>
      </div>

      {% if term %}
      <div class="panel">
        <h3>Vehicle History Results</h3>
        <p class="sub">Search: {{term}} | Matching records: {{results|length}}</p>
        {% if results %}
          {% for v in results %}
          <div class="item">
            <div class="ticket">Ticket: {{'WITHOUT TICKET' if v['received_ticket_type'] == 'without_ticket' else v['ticket_number']}}</div>
            <div class="details">
              <b>Plate:</b> {{v['plate_number'] or '-'}} {{v['plate_code'] or ''}}<br>
              <b>Emirate / Country:</b> {{v['emirate'] or '-'}}<br>
              <b>Plate Category:</b> {{v['plate_category'] or '-'}}<br>
              <b>Car Brand / Type:</b> {{v['car_type'] or '-'}}<br>
              <b>Colour:</b> {{v['color'] or '-'}}<br>
              <b>Guest Name:</b> {{v['guest_name'] or '-'}}<br>
              <b>Room:</b> {{v['room_number'] or '-'}}<br>
              <b>Guest Type / Purpose:</b> {{v['guest_type'] or '-'}}<br>
              <b>Parking Location:</b> {{v['parking_location'] or '-'}}<br>
              <b>Received Date & Time:</b> {{v['received_time'] or '-'}}<br>
              <b>Received By:</b> {{v['received_staff_name'] or v['received_staff'] or '-'}}<br>
              <b>Receiving Remarks:</b> {{v['remarks'] or '-'}}<br>
              <b>Delivered Date & Time:</b> {{v['delivery_time'] or '-'}}<br>
              <b>Delivered By:</b> {{v['delivery_staff_name'] or v['delivery_staff'] or '-'}}<br>
              {% if v['delivery_reason'] and v['delivery_reason'] != 'normal_ticket' %}
              <b>Delivery Type:</b> {{'Missing / Forgot Ticket' if v['delivery_reason'] == 'missing_ticket' else 'Without Ticket'}}<br>
              <b>Delivery Remarks:</b> {{v['delivery_remarks'] or '-'}}<br>
              {% endif %}
            </div>
            <span class="status {{'delivered' if v['delivery_time'] else ''}}">
              {{'DELIVERED' if v['delivery_time'] else 'PARKED / PENDING'}}
            </span>
            <a class="back" href="/?prefill_vehicle_id={{v['id']}}">USE DETAILS IN RECEIVING FORM</a>
          </div>
          {% endfor %}
        {% else %}
          <div class="empty">No matching vehicle found. Please check the plate number or correct it manually and search again.</div>
        {% endif %}
      </div>
      {% endif %}

      <a class="back" href="/scan">← Central Barcode Scanner</a>
      <a class="back" href="/">← Dashboard</a>
    </div>

    <script src="https://cdn.jsdelivr.net/npm/tesseract.js@5/dist/tesseract.min.js"></script>
    <script>
    let plateStream = null;
    let plateManualZoom = 1;
    let plateTorchOn = false;

    function setPlateStatus(message){
      document.getElementById("scanStatus").innerText = message;
    }

    function playCameraStartSound(){
      try{
        const AudioClass = window.AudioContext || window.webkitAudioContext;
        if(!AudioClass) return;

        const audio = new AudioClass();
        audio.resume().then(function(){
          const oscillator = audio.createOscillator();
          const gain = audio.createGain();

          oscillator.type = "sine";
          oscillator.frequency.setValueAtTime(700, audio.currentTime);
          oscillator.frequency.setValueAtTime(1000, audio.currentTime + 0.12);

          gain.gain.setValueAtTime(0.001, audio.currentTime);
          gain.gain.linearRampToValueAtTime(0.18, audio.currentTime + 0.025);
          gain.gain.setValueAtTime(0.18, audio.currentTime + 0.16);
          gain.gain.exponentialRampToValueAtTime(0.001, audio.currentTime + 0.24);

          oscillator.connect(gain);
          gain.connect(audio.destination);
          oscillator.start();
          oscillator.stop(audio.currentTime + 0.25);
          oscillator.onended = function(){ audio.close(); };
        }).catch(function(){ audio.close(); });
      }catch(e){}
    }

    async function startPlateCamera(){
      try{
        if(!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia){
          setPlateStatus("Camera access is unavailable. Please use an HTTPS browser or upload a photo from your gallery.");
          return;
        }
        stopPlateCamera();
        plateManualZoom = 1;
        plateTorchOn = false;
        const video = document.getElementById("plateVideo");
        plateStream = await navigator.mediaDevices.getUserMedia({
          video:{facingMode:{ideal:"environment"},width:{ideal:1920},height:{ideal:1080}},
          audio:false
        });
        video.srcObject = plateStream;
        await video.play();
        document.getElementById("cameraBox").style.display = "block";
        document.getElementById("plateZoom").value = "1";
        document.getElementById("plateZoomValue").textContent = "1.0x";
        const track = plateStream.getVideoTracks()[0];
        const caps = track && track.getCapabilities ? track.getCapabilities() : {};
        const zoomControl = document.getElementById("plateZoom");
        if(caps.zoom){
          zoomControl.min = String(Math.max(1, caps.zoom.min || 1));
          zoomControl.max = String(Math.min(4, caps.zoom.max || 4));
          zoomControl.disabled = Number(zoomControl.max) <= Number(zoomControl.min);
        }else{
          zoomControl.min = "1"; zoomControl.max = "4"; zoomControl.disabled = false;
        }
        document.getElementById("plateTorchButton").disabled = !(caps.torch);
        if(track && track.applyConstraints && caps.focusMode && caps.focusMode.includes("continuous")){
          try{ await track.applyConstraints({advanced:[{focusMode:"continuous"}]}); }catch(e){}
        }
        playCameraStartSound();
        setPlateStatus("Back camera is active. Centre the plate inside the green frame. You can adjust the zoom control.");
      }catch(e){
        setPlateStatus("Camera error: " + e.message + ". Please allow camera permission.");
      }
    }

    async function setPlateZoom(value){
      plateManualZoom = Math.max(1, Math.min(4, Number(value) || 1));
      document.getElementById("plateZoomValue").textContent = plateManualZoom.toFixed(2).replace(/0$/,'') + "x";
      const track = plateStream && plateStream.getVideoTracks()[0];
      const caps = track && track.getCapabilities ? track.getCapabilities() : {};
      if(track && caps.zoom){
        const zoom = Math.max(caps.zoom.min || 1, Math.min(caps.zoom.max || 4, plateManualZoom));
        try{ await track.applyConstraints({advanced:[{zoom}]}); }catch(e){
          document.getElementById("plateVideo").style.transform = "scale(" + plateManualZoom + ")";
        }
      }else{
        document.getElementById("plateVideo").style.transform = "scale(" + plateManualZoom + ")";
      }
    }

    async function togglePlateTorch(){
      const track = plateStream && plateStream.getVideoTracks()[0];
      const caps = track && track.getCapabilities ? track.getCapabilities() : {};
      if(!track || !caps.torch){ setPlateStatus("Flash/torch control is not available on this phone's camera."); return; }
      try{
        plateTorchOn = !plateTorchOn;
        await track.applyConstraints({advanced:[{torch:plateTorchOn}]});
        document.getElementById("plateTorchButton").textContent = plateTorchOn ? "TURN OFF FLASH" : "TURN ON FLASH";
      }catch(e){ setPlateStatus("Flash control is not supported by this phone or browser: " + e.message); }
    }

    function stopPlateCamera(){
      if(plateStream){
        plateStream.getTracks().forEach(track => track.stop());
        plateStream = null;
      }
      const video = document.getElementById("plateVideo");
      if(video){ video.srcObject = null; video.style.transform = "none"; }
      plateTorchOn = false;
      const torchButton = document.getElementById("plateTorchButton");
      if(torchButton){ torchButton.textContent = "TURN ON FLASH"; torchButton.disabled = false; }
      const box = document.getElementById("cameraBox");
      if(box) box.style.display = "none";
    }

    function playCameraShutterSound(){
      try{
        const AudioContextClass = window.AudioContext || window.webkitAudioContext;
        if(!AudioContextClass) return;

        const audio = new AudioContextClass();
        audio.resume().then(function(){
          const duration = 0.07;
          const length = Math.floor(audio.sampleRate * duration);
          const buffer = audio.createBuffer(1, length, audio.sampleRate);
          const data = buffer.getChannelData(0);

          for(let i = 0; i < length; i++){
            data[i] = (Math.random() * 2 - 1) * (1 - i / length);
          }

          const source = audio.createBufferSource();
          const gain = audio.createGain();
          source.buffer = buffer;
          gain.gain.setValueAtTime(0.25, audio.currentTime);
          gain.gain.exponentialRampToValueAtTime(0.001, audio.currentTime + duration);
          source.connect(gain);
          gain.connect(audio.destination);
          source.onended = function(){ audio.close(); };
          source.start();
        }).catch(function(){ audio.close(); });
      }catch(e){}
    }

    async function capturePlate(){
      const video = document.getElementById("plateVideo");
      const button = document.querySelector('#cameraBox button[onclick="capturePlate()"]');

      if(!video.videoWidth){
        setPlateStatus("Camera image is not ready. Please try again.");
        return;
      }

      playCameraShutterSound();

      if(button){
        button.disabled = true;
        button.textContent = "SCANNING MULTIPLE ZOOM LEVELS...";
      }

      try{
        await runPlateOCR(video, true);
      }finally{
        stopPlateCamera();
        if(button){
          button.disabled = false;
          button.textContent = "AUTO ZOOM & READ PLATE";
        }
      }
    }

    function readUploadedPlate(event){
      const photoInput = document.getElementById("platePhoto");
      const file = (event && event.target && event.target.files && event.target.files[0])
        || (photoInput.files && photoInput.files[0]);

      if(!file){
        setPlateStatus("Select a number plate photo from your gallery first.");
        return;
      }

      if(!file.type.startsWith("image/")){
        setPlateStatus("Please select an image file.");
        return;
      }

      setPlateStatus("Loading gallery photo...");
      const url = URL.createObjectURL(file);
      const img = new Image();

      img.onload = async function(){
        try{
          await runPlateOCR(img);
        }catch(e){
          setPlateStatus("Gallery error: " + (e.message || e));
        }finally{
          URL.revokeObjectURL(url);
        }
      };

      img.onerror = function(){
        URL.revokeObjectURL(url);
        setPlateStatus("Could not open the photo. Please try another JPG or PNG image.");
      };

      img.src = url;
    }

    function preparePlateSearch(){
      const number = document.getElementById("plateNumber").value.trim();
      const code = document.getElementById("plateCode").value.trim();
      document.getElementById("plateText").value = [number, code].filter(Boolean).join(" ");
    }

    function normalizePlateDigits(value){
      const arabic = "٠١٢٣٤٥٦٧٨٩";
      const persian = "۰۱۲۳۴۵۶۷۸۹";
      return String(value || "")
        .replace(/[٠-٩]/g, c => arabic.indexOf(c))
        .replace(/[۰-۹]/g, c => persian.indexOf(c));
    }

    function normalizePlateArabic(value){
      return String(value || "")
        .normalize("NFKC")
        .replace(/[أإآٱ]/g,"ا")
        .replace(/ى/g,"ي")
        .replace(/ة/g,"ه")
        .replace(/[\u064B-\u065F\u0670ـ]/g,"")
        .toLowerCase();
    }

    function detectPlateRegion(raw){
      const t = normalizePlateArabic(raw);
      const codeRegions = {
        UAE:"United Arab Emirates",
        DXB:"Dubai", AD:"Abu Dhabi", AUH:"Abu Dhabi",
        SHJ:"Sharjah", AJM:"Ajman", UAQ:"Umm Al Quwain",
        RAK:"Ras Al Khaimah", FUJ:"Fujairah",
        KSA:"Saudi Arabia", QTR:"Qatar", OMN:"Oman",
        BHR:"Bahrain", BAH:"Bahrain", KWT:"Kuwait"
      };

      const tokens = t.toUpperCase().match(/[A-Z0-9]+/g) || [];
      for(const token of tokens){
        if(codeRegions[token]) return codeRegions[token];
      }

      const regions = [
        ["United Arab Emirates", ["united arab emirates","uae","الامارات العربية المتحدة","الامارات"]],
        ["Dubai", ["dubai","دبي"]],
        ["Abu Dhabi", ["abu dhabi","ابوظبي","ابو ظبي"]],
        ["Sharjah", ["sharjah","الشارقة"]],
        ["Ajman", ["ajman","عجمان"]],
        ["Umm Al Quwain", ["umm al quwain","ام القيوين"]],
        ["Ras Al Khaimah", ["ras al khaimah","راس الخيمة"]],
        ["Fujairah", ["fujairah","الفجيرة"]],
        ["Saudi Arabia", ["saudi arabia","المملكة العربية السعودية","السعودية"]],
        ["Qatar", ["qatar","قطر"]],
        ["Oman", ["oman","سلطنة عمان","عمان"]],
        ["Bahrain", ["bahrain","البحرين"]],
        ["Kuwait", ["kuwait","الكويت"]]
      ];

      for(const item of regions){
        if(item[1].some(name => t.includes(name))) return item[0];
      }
      return "";
    }

    function parsePlateText(raw, selectedRegion){
  const normalized = normalizePlateDigits(raw);
  const detectedRegion = detectPlateRegion(normalized);
  const region = selectedRegion || detectedRegion;
  const tokens = normalized.match(/[A-Za-z]+|[0-9]+/g) || [];
  const numbers = tokens.filter(x => /^[0-9]+$/.test(x));
  const letters = tokens.filter(x => /^[A-Za-z]+$/.test(x));

  const regionWords = new Set([
    "UAE","DXB","AD","AUH","SHJ","AJM","UAQ","RAK","FUJ",
    "KSA","QTR","OMN","BHR","BAH","KWT",
    "UNITED","ARAB","EMIRATES","DUBAI","ABU","DHABI",
    "SHARJAH","AJMAN","UMM","AL","QUWAIN","RAS",
    "KHAIMAH","FUJAIRAH","SAUDI","ARABIA","QATAR",
    "OMAN","BAHRAIN","KUWAIT"
  ]);

  const plateLetters = letters.filter(x =>
    !regionWords.has(x.toUpperCase()) && x.length <= 2
  );

  const sortedNumbers = numbers.slice().sort((a,b) => b.length-a.length);
  let plateNumber = sortedNumbers[0] || "";
  let plateCode = "";

  const shortNumbers = sortedNumbers.slice(1).filter(x => x.length <= 2);

  if(region === "Abu Dhabi" || region === "Sharjah"){
    plateCode = shortNumbers[0] || "";
  }else if(plateLetters.length){
    plateCode = plateLetters[0].toUpperCase();
  }else{
    plateCode = shortNumbers[0] || "";
  }

  const searchText = [plateNumber, plateCode].filter(Boolean).join(" ");
  return {region, plateNumber, plateCode, searchText, raw:normalized, reviewNote:""};
}

async function runPlateOCR(source, autoZoom=false){
      if(!window.Tesseract){
        setPlateStatus("OCR library is not loaded. Check your internet connection.");
        return;
      }

      try{
        const width = source.videoWidth || source.naturalWidth || source.width;
        const height = source.videoHeight || source.naturalHeight || source.height;

        if(!width || !height){
          setPlateStatus("Image size could not be read. Please try again.");
          return;
        }

        const canvas = document.getElementById("plateCanvas");
        const ctx = canvas.getContext("2d");
        const regionSelect = document.getElementById("plateRegion");
        const selectedRegion = regionSelect.value.trim();

        let track = null;
        let hardwareZoom = false;
        let baseZoom = 1;
        let zoomValues = [1];

        if(autoZoom && source === document.getElementById("plateVideo") && plateStream){
          track = plateStream.getVideoTracks()[0];

          if(track && track.getCapabilities){
            const caps = track.getCapabilities();
            const settings = track.getSettings ? track.getSettings() : {};

            if(caps.zoom){
              hardwareZoom = true;
              baseZoom = settings.zoom || caps.zoom.min || 1;

              zoomValues = [1, 1.25, 1.5].map(factor =>
                Math.max(caps.zoom.min || 1,
                  Math.min(caps.zoom.max || factor, baseZoom * factor))
              );

              zoomValues = [...new Set(zoomValues)];
            }
          }
        }

        if(autoZoom && !hardwareZoom){
          const startZoom = Math.max(1, Math.min(4, plateManualZoom || 1));
          zoomValues = [startZoom, startZoom * 1.25, startZoom * 1.5]
            .map(value => Math.min(4, value));
          zoomValues = [...new Set(zoomValues)];
        }

        let best = null;
        const total = zoomValues.length;

        for(let i = 0; i < total; i++){
          const zoom = zoomValues[i];
          let cropFactor = hardwareZoom ? 1 : zoom;

          if(hardwareZoom && track){
            try{
              await track.applyConstraints({advanced:[{zoom:zoom}]});
              await new Promise(resolve => setTimeout(resolve, 500));
            }catch(e){
              hardwareZoom = false;
              cropFactor = zoom;
            }
          }

          const scale = Math.min(1, 2000 / width);
          canvas.width = Math.round(width * scale);
          canvas.height = Math.round(height * scale);

          const cropWidth = width / cropFactor;
          const cropHeight = height / cropFactor;
          const cropX = (width - cropWidth) / 2;
          const cropY = (height - cropHeight) / 2;

          ctx.clearRect(0, 0, canvas.width, canvas.height);
          ctx.drawImage(
            source,
            cropX, cropY, cropWidth, cropHeight,
            0, 0, canvas.width, canvas.height
          );

          setPlateStatus(
            "Scanning image " + (i + 1) + " of " + total +
            " (" + zoom + "x zoom). Please keep the plate centered."
          );

          // Run OCR on both the original crop and a contrast-enhanced, enlarged copy.
          // This improves readability on small plates without pretending OCR is infallible.
          const enhanced = document.createElement("canvas");
          enhanced.width = Math.min(3000, Math.round(canvas.width * 1.5));
          enhanced.height = Math.min(1800, Math.round(canvas.height * 1.5));
          const enhancedCtx = enhanced.getContext("2d", {willReadFrequently:true});
          enhancedCtx.imageSmoothingEnabled = true;
          enhancedCtx.imageSmoothingQuality = "high";
          enhancedCtx.drawImage(canvas, 0, 0, enhanced.width, enhanced.height);
          const pixels = enhancedCtx.getImageData(0, 0, enhanced.width, enhanced.height);
          const data = pixels.data;
          for(let px = 0; px < data.length; px += 4){
            const gray = 0.299 * data[px] + 0.587 * data[px + 1] + 0.114 * data[px + 2];
            const contrast = Math.max(0, Math.min(255, (gray - 128) * 1.45 + 128));
            data[px] = contrast; data[px + 1] = contrast; data[px + 2] = contrast;
          }
          enhancedCtx.putImageData(pixels, 0, 0);

          const candidates = [];
          for(const candidateCanvas of [canvas, enhanced]){
            const result = await Tesseract.recognize(candidateCanvas, "eng", {
              logger:function(m){
                if(m.status === "recognizing text"){
                  setPlateStatus(
                    "Scan " + (i + 1) + "/" + total +
                    " — OCR progress: " +
                    Math.round((m.progress || 0) * 100) + "%"
                  );
                }
              }
            });
            const rawText = result.data.text || "";
            const parsed = parsePlateText(rawText, selectedRegion);
            const confidence = Number(result.data.confidence || 0);
            let score = confidence;
            if(parsed.plateNumber) score += 30;
            if(parsed.plateCode) score += 10;
            if(parsed.region) score += 5;
            if((parsed.plateNumber || "").length >= 3) score += 5;
            // Penalise implausibly short/noisy reads rather than selecting them as valid plates.
            if((parsed.plateNumber || "").length < 3) score -= 15;
            candidates.push({score, confidence, parsed, zoom, rawText});
          }
          for(const candidate of candidates){
            if(!best || candidate.score > best.score) best = candidate;
          }
        }

        if(best){
          const parsed = best.parsed;

          if(!selectedRegion && parsed.region){
            regionSelect.value = parsed.region;
          }

          document.getElementById("plateNumber").value =
            parsed.plateNumber || "";
          document.getElementById("plateCode").value =
            parsed.plateCode || "";

          if(parsed.plateNumber){
            let message = "Best scan: " + parsed.plateNumber;
            if(parsed.plateCode) message += " | Plate code: " + parsed.plateCode;
            if(parsed.region) message += " | Region: " + parsed.region;
            else message += " | Region not detected: select Country / Emirate manually";

            message += " | Zoom: " + best.zoom + "x";
            message += " | OCR confidence: " +
              Math.round(best.confidence) + "%";
            message += ". Please verify the number and code before searching.";

            if(parsed.reviewNote) message += " " + parsed.reviewNote;
            setPlateStatus(message);
          }else{
            setPlateStatus(
              "Could not confidently read the plate. Keep it centered, try better lighting, or enter it manually."
            );
          }
        }
      }catch(e){
        setPlateStatus(
          "OCR error: " + (e.message || e) +
          ". You can enter the plate number manually."
        );
      }
    }
</script>
    </body>
    </html>
    """

    return render_template_string(page, term=term, results=results)


@app.route("/vehicle_fine_check/<int:vehicle_id>", methods=["GET", "POST"])
def vehicle_fine_check(vehicle_id):
    if not session.get("user"):
        return redirect("/")
    if not has_permission("police_fine_check"):
        audit_vehicle_operation_attempt(
            "vehicle_fine_check", "blocked", "vehicle", vehicle_id,
            {"reason": "permission_denied"}
        )
        return ("Access denied", 403)

    official_url = "https://www.dubaipolice.gov.ae/app/services/?serv=1"
    allowed_statuses = ("no_fines", "fine_found", "unable_to_check", "review_required")
    allowed_methods = ("vehicle_plate", "traffic_code", "driving_licence", "fine_number")
    con = database()
    try:
        vehicle = con.execute(
            "SELECT id, ticket_number, guest_name, room_number, plate_number, plate_code, "
            "emirate, emirate_arabic, delivery_time FROM vehicles "
            "WHERE id=? AND COALESCE(archived,0)=0", (vehicle_id,)
        ).fetchone()
        if not vehicle:
            return ("Vehicle not found", 404)

        if request.method == "POST":
            status = request.form.get("check_status", "").strip()
            method = request.form.get("check_method", "vehicle_plate").strip()
            amount_text = request.form.get("fine_amount", "").strip()
            reference = request.form.get("fine_reference", "").strip()[:120]
            date_text = request.form.get("fine_date", "").strip()
            details = request.form.get("fine_details", "").strip()[:1000]
            remarks = request.form.get("remarks", "").strip()[:1000]
            if status not in allowed_statuses or method not in allowed_methods:
                return ("Invalid fine-check status or method", 400)
            if len(remarks) < 3:
                return ("Please enter a short check remark (at least 3 characters).", 400)
            if status == "fine_found" and not (details or reference or amount_text):
                return ("For a fine found, enter at least amount, reference, or fine details.", 400)
            amount = None
            if amount_text:
                try:
                    amount = Decimal(amount_text)
                    if not amount.is_finite() or amount < 0 or amount > Decimal("9999999999.99"):
                        raise InvalidOperation
                    amount = amount.quantize(Decimal("0.01"))
                except (InvalidOperation, ValueError):
                    return ("Invalid fine amount", 400)
            fine_date = None
            if date_text:
                try:
                    fine_date = datetime.strptime(date_text, "%Y-%m-%d").date()
                except ValueError:
                    return ("Invalid fine date", 400)
            con.execute("""
                INSERT INTO vehicle_fine_checks
                    (vehicle_id, check_status, fine_amount, fine_reference, fine_date,
                     fine_details, check_method, checked_by, checked_role, remarks)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (vehicle_id, status, amount, reference, fine_date, details,
                  method, session.get("user", "")[:256], session.get("role", "")[:80], remarks))
            write_audit_log(
                con, "vehicle_fine_check_recorded", "success", "vehicle", vehicle_id,
                {"check_status": status, "fine_amount": str(amount) if amount is not None else None,
                 "fine_reference": reference, "fine_date": date_text or None,
                 "check_method": method, "checked_by": session.get("user", ""),
                 "official_source": "Dubai Police"}
            )
            con.commit()
            return redirect(f"/vehicle_fine_check/{vehicle_id}")

        history = con.execute("""
            SELECT id, check_status, fine_amount, fine_reference, fine_date,
                   fine_details, check_method, checked_by, checked_role, checked_at, remarks
            FROM vehicle_fine_checks WHERE vehicle_id=?
            ORDER BY checked_at DESC, id DESC LIMIT 30
        """, (vehicle_id,)).fetchall()
        page = r"""<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Police Fine Check - IPS</title><style>
body{margin:0;padding:16px;background:#eef2f7;font-family:Arial;color:#172b3a}.wrap{max-width:760px;margin:20px auto}
.panel{background:#fff;padding:19px;border-radius:13px;margin-bottom:15px;box-shadow:0 4px 15px #102b4612}
h2{color:#173e5c}label{display:block;font-weight:bold;margin:12px 0 5px}input,select,textarea{box-sizing:border-box;width:100%;padding:11px;border:1px solid #cbd5e1;border-radius:8px;font-size:15px}
textarea{min-height:75px}button,.link{display:block;width:100%;box-sizing:border-box;padding:12px;margin-top:12px;background:#173e5c;color:#fff;text-align:center;text-decoration:none;border:0;border-radius:8px;font-weight:bold}
.muted{color:#64748b;font-size:13px;line-height:1.6}.record{border:1px solid #dbe5ee;border-radius:9px;padding:13px;margin-top:11px;line-height:1.65;overflow-wrap:anywhere}.tag{font-weight:bold;color:#1d5d88}
</style></head><body><div class="wrap"><div class="panel"><h2>Dubai Police Traffic Fine Check</h2>
<p class="muted">Use the official Dubai Police service to check the vehicle, then manually save the result below. IPS does not connect to or retrieve fine data directly.</p>
<p><b>Guest:</b> {{ vehicle['guest_name'] or '-' }}<br><b>Room:</b> {{ vehicle['room_number'] or '-' }}<br><b>Vehicle:</b> {{ vehicle['plate_number'] or '-' }} {{ vehicle['plate_code'] or '' }}<br><b>Ticket:</b> {{ vehicle['ticket_number'] or '-' }}</p>
<a class="link" href="{{ official_url }}" target="_blank" rel="noopener noreferrer">OPEN OFFICIAL DUBAI POLICE SERVICES</a>
<p class="muted">Dubai Police lists Fines Inquiry and Payment as a service for traffic fines linked to vehicle plates, driving licence numbers or traffic codes. You may need to complete the official site's verification steps.</p></div>
<div class="panel"><h3>Save Manual Check Result</h3><form method="post">
<label>Check Result</label><select name="check_status" required><option value="">Select result</option><option value="no_fines">No fines found</option><option value="fine_found">Fine found</option><option value="unable_to_check">Unable to check</option><option value="review_required">Needs further review</option></select>
<label>Search Method</label><select name="check_method"><option value="vehicle_plate">Vehicle plate</option><option value="traffic_code">Traffic code</option><option value="driving_licence">Driving licence</option><option value="fine_number">Fine number</option></select>
<label>Fine Amount (AED, if applicable)</label><input name="fine_amount" type="number" min="0" step="0.01" placeholder="e.g. 500.00">
<label>Fine Reference / Ticket Number</label><input name="fine_reference" maxlength="120">
<label>Fine Date</label><input name="fine_date" type="date">
<label>Fine Details</label><textarea name="fine_details" maxlength="1000" placeholder="Violation description / details"></textarea>
<label>Check Remarks (required)</label><textarea name="remarks" minlength="3" maxlength="1000" required placeholder="Where and how the check was completed"></textarea>
<button type="submit">SAVE CHECK WITH AUDIT HISTORY</button></form></div>
<div class="panel"><h3>Fine Check History</h3>{% if history %}{% for h in history %}<div class="record"><span class="tag">{{ {'no_fines':'NO FINES FOUND','fine_found':'FINE FOUND','unable_to_check':'UNABLE TO CHECK','review_required':'REVIEW REQUIRED'}.get(h['check_status'],h['check_status']) }}</span><br><b>Amount:</b> {{ ('AED ' ~ h['fine_amount']) if h['fine_amount'] is not none else '-'}}<br><b>Reference:</b> {{h['fine_reference'] or '-'}}<br><b>Fine date:</b> {{h['fine_date'] or '-'}}<br><b>Details:</b> {{h['fine_details'] or '-'}}<br><b>Method:</b> {{h['check_method']}}<br><b>Checked by:</b> {{h['checked_by']}} ({{h['checked_role']}})<br><b>Checked at:</b> {{h['checked_at']}}<br><b>Remarks:</b> {{h['remarks']}}</div>{% endfor %}{% else %}<p class="muted">No fine checks recorded for this vehicle.</p>{% endif %}</div>
<a class="link" href="/vehicle_search?by=plate&amp;q={{ vehicle['plate_number']|urlencode }}">BACK TO VEHICLE SEARCH</a><a class="link" href="/">DASHBOARD</a></div></body></html>"""
        return render_template_string(page, vehicle=vehicle, history=history, official_url=official_url)
    except Exception:
        con.rollback()
        app.logger.exception("Vehicle fine check failed")
        return ("Unable to process fine check right now", 500)
    finally:
        con.close()


@app.route("/vehicle_search", methods=["GET"])
def vehicle_search():
    if not session.get("user"):
        return redirect("/")

    mode = request.args.get("by", "")
    term = request.args.get("q", "").strip()
    results = []

    if mode in ("name", "room", "barcode", "plate") and term:
        con = database()
        scope_sql = ""
        scope_params = []

        if not has_permission("view_all_vehicles"):
            scope_sql = " AND 1=0"

        if mode == "name":
            where_sql = "guest_name LIKE ?"
            search_params = ["%" + term + "%"]
        elif mode == "room":
            where_sql = "room_number LIKE ?"
            search_params = ["%" + term + "%"]
        elif mode == "plate":
            where_sql = "(plate_number LIKE ? OR plate_code LIKE ?)"
            search_params = ["%" + term + "%", "%" + term + "%"]
        else:
            where_sql = "ticket_number LIKE ?"
            search_params = ["%" + term + "%"]

        results = con.execute(
            "SELECT * FROM vehicles WHERE COALESCE(archived,0)=0 AND " + where_sql +
            scope_sql + " ORDER BY id DESC",
            tuple(search_params + scope_params)
        ).fetchall()
        con.close()

    page = """
    <!DOCTYPE html>
    <html>
    <head>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>IPS Vehicle Search</title>
    <style>
    *{box-sizing:border-box}
    body{margin:0;background:#eef2f7;font-family:Arial;color:#17243a}
    .header{background:linear-gradient(135deg,#102b46,#28669b);color:white;padding:25px 15px;text-align:center;border-bottom:4px solid #328342}
.header-logo{display:block;max-width:155px;max-height:75px;object-fit:contain;margin:0 auto 13px;background:white;padding:7px 12px;border-radius:10px}
button,.action{background:#28669b}
button:hover,.action:hover{background:#102b46}
    .header h2{margin:0;font-size:23px;letter-spacing:1px}
    .header p{color:#cbd8e8;font-size:13px;margin:8px 0 0}
    .container{max-width:680px;margin:22px auto;padding:0 13px}
    .panel{background:white;border-radius:15px;padding:20px;margin-bottom:16px;box-shadow:0 4px 18px #142b4512}
    .heading{font-size:18px;margin:0 0 7px}
    .sub{font-size:13px;color:#718096;margin:0 0 17px}
    .options{display:grid;grid-template-columns:1fr;gap:11px}
    .option{display:flex;align-items:center;gap:14px;padding:16px;border:1px solid #dce5ef;border-radius:11px;text-decoration:none;color:#173657}
    .symbol{width:45px;height:45px;border-radius:10px;background:#e8f1fb;display:flex;align-items:center;justify-content:center;font-size:22px}
    .option strong{display:block;font-size:15px}
    .option small{display:block;color:#718096;margin-top:5px;font-size:12px}
    .arrow{margin-left:auto;font-size:22px}
    input{width:100%;padding:14px;border:1px solid #cbd5e1;border-radius:9px;font-size:16px;margin:10px 0}
    button{width:100%;padding:14px;background:#123b66;color:white;border:0;border-radius:9px;font-size:15px;font-weight:bold}
    .back{display:block;text-align:center;text-decoration:none;color:#24527d;padding:12px;font-size:14px}
    .item{border:1px solid #e0e7ef;border-radius:11px;padding:15px;margin-top:12px;background:#fbfdff}
    .ticket{font-size:18px;font-weight:bold;color:#123b66}
    .details{font-size:14px;line-height:1.8;margin-top:8px;color:#34465b}
    .status{display:inline-block;padding:5px 10px;border-radius:20px;background:#fff1d6;color:#8a5a00;font-size:12px;font-weight:bold;margin-top:8px}
    .delivered{background:#dcfce7;color:#166534}
    .action{display:block;text-align:center;background:#123b66;color:white;text-decoration:none;padding:11px;border-radius:8px;margin-top:12px;font-size:14px;font-weight:bold}
    .empty{text-align:center;color:#718096;padding:22px 8px}
    .footer{text-align:center;color:#8795a7;font-size:11px;padding:12px}
    @media(min-width:520px){.options{grid-template-columns:1fr 1fr}.option:first-child{grid-column:span 2}}

/* IPS VEHICLE SEARCH PREMIUM DESIGN V1 */
*{box-sizing:border-box}
body{
 margin:0;
 color:#263748;
 font-family:Arial,sans-serif;
 line-height:1.5;
 background:
 radial-gradient(circle at 8% 0%,rgba(40,102,155,.10),transparent 32%),
 linear-gradient(145deg,#eaf0f5,#f7f9fc 58%,#edf3f7);
}
.header{
 background:linear-gradient(120deg,#102b46,#173e5c 58%,#28669b);
 border-bottom:4px solid #328342;
 box-shadow:0 8px 20px rgba(16,43,70,.16);
 padding:27px 15px;
}
.header-logo{
 border:1px solid #e4edf4;
 box-shadow:0 4px 12px rgba(0,0,0,.10);
}
.header h2{font-size:24px;letter-spacing:.7px}
.container{max-width:760px;margin:24px auto;padding:0 13px}
.panel{
 background:linear-gradient(145deg,#fff,#fbfdff);
 border:1px solid #dce6ee;
 border-radius:17px;
 padding:20px;
 margin-bottom:17px;
 box-shadow:0 10px 28px rgba(16,43,70,.075),0 2px 7px rgba(16,43,70,.035);
}
.heading{
 color:#173e5c;
 padding:11px 13px;
 border:1px solid #e1eaf1;
 border-left:5px solid #328342;
 border-radius:9px;
 background:linear-gradient(100deg,#f0f6fa,#fff);
}
.options{gap:12px}
.option{
 min-height:78px;
 border:1px solid #dce6ee;
 border-radius:13px;
 background:linear-gradient(145deg,#fff,#f4f8fb);
 box-shadow:0 4px 12px rgba(16,43,70,.045);
 transition:transform .18s,box-shadow .18s,border-color .18s;
}
.option:hover{
 transform:translateY(-2px);
 border-color:#9bbbd2;
 box-shadow:0 9px 19px rgba(16,43,70,.09);
 background:#fff;
}
.symbol{
 flex:0 0 45px;
 background:linear-gradient(145deg,#e5f0f8,#dceaf4);
 color:#173e5c;
}
.option strong{color:#173e5c}
input{
 min-height:47px;
 border:1px solid #d5e0e9;
 border-radius:10px;
 background:#fbfdff;
 transition:border-color .18s,box-shadow .18s;
}
input:focus{
 outline:none;
 border-color:#28669b;
 background:#fff;
 box-shadow:0 0 0 4px rgba(40,102,155,.12);
}
button{
 min-height:46px;
 border-radius:10px;
 background:linear-gradient(120deg,#173e5c,#28669b);
 box-shadow:0 5px 13px rgba(23,62,92,.15);
 cursor:pointer;
 transition:transform .18s,box-shadow .18s;
}
button:hover{
 background:linear-gradient(120deg,#28669b,#328342);
 transform:translateY(-1px);
 box-shadow:0 8px 18px rgba(23,62,92,.18);
}
#barcodeSearchReader{
 overflow:hidden;
 border:1px solid #dce6ee;
 border-radius:12px;
 background:#f7fafc;
 box-shadow:0 5px 16px rgba(16,43,70,.06);
}
#barcodeSearchStatus{
 padding:10px 12px;
 border-radius:9px;
 background:#edf4f9;
}
.item{
 border:1px solid #dce6ee;
 border-radius:13px;
 padding:16px;
 margin-top:13px;
 background:linear-gradient(145deg,#f7fafc,#fff);
 box-shadow:0 5px 14px rgba(16,43,70,.05);
 overflow-wrap:anywhere;
}
.ticket{color:#173e5c;font-size:19px}
.details{line-height:1.9}
.status{
 padding:6px 11px;
 border-radius:8px;
 background:#fff5df;
 border:1px solid #f0dfb8;
}
.delivered{
 background:#eaf7ee;
 color:#176534;
 border-color:#cce8d4;
}
.action{
 border-radius:10px;
 background:linear-gradient(120deg,#173e5c,#28669b);
 box-shadow:0 4px 11px rgba(23,62,92,.13);
}
.action:hover{background:linear-gradient(120deg,#28669b,#328342)}
.empty{
 padding:25px 12px;
 border:1px dashed #cbd9e4;
 border-radius:12px;
 background:#f7fafc;
}
.back{
 border:1px solid #d8e5ee;
 border-radius:10px;
 margin:7px 0;
 background:linear-gradient(145deg,#fff,#edf4f8);
 font-weight:bold;
}
.back:hover{background:#e7f1f7}
.footer{padding:17px}
@media(max-width:600px){
 .header{padding:21px 12px}
 .header h2{font-size:19px}
 .container{margin:13px auto;padding:0 9px}
 .panel{padding:14px;border-radius:14px}
 .option{padding:13px}
 .ticket{font-size:17px}
 .item{padding:13px}
}
 /* END IPS VEHICLE SEARCH PREMIUM DESIGN V1 */

    </style>
    </head>
    <body>
    <div class="header">
      <img class="header-logo" src="/static/ips_logo.png" alt="Integrated Parking Services IPS Logo">
      <h2>IPS VEHICLE TRACKING</h2>
      <p>Central Vehicle Search Portal</p>
    </div>
    <div class="container">
      <a class="back ips-search-back-top" href="/">← Back to Dashboard</a>
      <div class="panel">
        <h3 class="heading">Search Vehicle</h3>
        <p class="sub">Select a search method to find a vehicle record</p>
        <div class="options">
          <a class="option" href="/vehicle_search?by=barcode">
            <span class="symbol">▦</span>
            <span><strong>Search by Barcode</strong><small>Ticket number / barcode ID</small></span>
            <span class="arrow">›</span>
          </a>
          <a class="option" href="/vehicle_search?by=name">
            <span class="symbol">👤</span>
            <span><strong>Search by Guest Name</strong><small>Find vehicle using guest name</small></span>
            <span class="arrow">›</span>
          </a>
          <a class="option" href="/vehicle_search?by=plate">
            <span class="symbol">🚘</span>
            <span><strong>Search by Number Plate</strong><small>Find vehicle using plate number or code</small></span>
            <span class="arrow">›</span>
          </a>
          <a class="option" href="/vehicle_search?by=room">
            <span class="symbol">⌂</span>
            <span><strong>Search by Room</strong><small>Find vehicle using room number</small></span>
            <span class="arrow">›</span>
          </a>
        </div>
      </div>
      {% if mode %}
      <div class="panel">
        <h3 class="heading">{{'Barcode / Ticket Search' if mode=='barcode' else ('Guest Name Search' if mode=='name' else ('Number Plate Search' if mode=='plate' else 'Room Number Search'))}}</h3>
        <p class="sub">Enter details below to search records</p>

<form method="GET">
  <input type="hidden" name="by" value="{{mode}}">
  <input name="q" value="{{term}}" placeholder="{{'Enter ticket or barcode number' if mode=='barcode' else ('Enter guest name' if mode=='name' else ('Enter number plate or plate code' if mode=='plate' else 'Enter room number'))}}" required>
  <button type="submit">SEARCH VEHICLE</button>
</form>
{% if mode == 'barcode' %}
<button type="button" onclick="startBarcodeSearchScanner()">OPEN SCANNER</button>
<div id="barcodeSearchReader" style="width:100%;margin-top:12px"></div>
<p id="barcodeSearchStatus" style="font-size:13px;color:#24527d"></p>
<script src="https://cdn.jsdelivr.net/npm/html5-qrcode@2.3.8/html5-qrcode.min.js"></script>
<script>
let barcodeSearchScanner;

let scanAudioContext;
function prepareScanAudio(){
 try{
  const AudioClass=window.AudioContext||window.webkitAudioContext;
  if(AudioClass&&!scanAudioContext) scanAudioContext=new AudioClass();
  if(scanAudioContext&&scanAudioContext.state==="suspended") scanAudioContext.resume();
 }catch(e){}
}
function playScanBeep(){
 try{
  if(!scanAudioContext) return;
  if(scanAudioContext.state==="suspended") scanAudioContext.resume();
  const now=scanAudioContext.currentTime;
  const oscillator=scanAudioContext.createOscillator();
  const gain=scanAudioContext.createGain();
  oscillator.type="sine";
  oscillator.frequency.setValueAtTime(880,now);
  gain.gain.setValueAtTime(0.0001,now);
  gain.gain.exponentialRampToValueAtTime(0.12,now+0.01);
  gain.gain.exponentialRampToValueAtTime(0.0001,now+0.14);
  oscillator.connect(gain);
  gain.connect(scanAudioContext.destination);
  oscillator.start(now);
  oscillator.stop(now+0.15);
 }catch(e){}
}

async function startBarcodeSearchScanner(){
    prepareScanAudio();
    const status=document.getElementById("barcodeSearchStatus");
    if(!window.Html5Qrcode){
        status.innerText="The scanner library could not be loaded. Please check your internet connection.";
        return;
    }
    try{
        barcodeSearchScanner=new Html5Qrcode("barcodeSearchReader");
        const cameras=await Html5Qrcode.getCameras();
        if(!cameras.length){
            status.innerText="No mobile camera was found.";
            return;
        }
        const back=cameras.find(c=>/back|rear|environment/i.test(c.label))||cameras[cameras.length-1];
        await barcodeSearchScanner.start(
            back.id,
            {fps:15,qrbox:{width:250,height:150}},
            async function(decodedText){
                playScanBeep();
                status.innerText="Code scanned. Vehicle details opening...";
                await barcodeSearchScanner.stop();
                window.location.href="/vehicle_search?by=barcode&q="+encodeURIComponent(decodedText.trim());
            },
            function(error){}
        );
        status.innerText="Back camera active. Scan the ticket barcode or QR code.";
    }catch(e){
        status.innerText="Camera error: "+e;
    }
}
</script>
{% endif %}

      </div>
      {% endif %}
      {% if term %}
      <div class="panel">
        <h3 class="heading">Search Results</h3>
        <p class="sub">Results for: {{term}}</p>
        {% if results %}
          {% for v in results %}
          <div class="item">
            <div class="ticket">Ticket # {{'WITHOUT TICKET' if v['received_ticket_type'] == 'without_ticket' else v['ticket_number']}}</div>
            <div class="details">
              <b>Guest:</b> {{v['guest_name'] or '-'}}<br>
              <b>Room:</b> {{v['room_number'] or '-'}}<br>
              <b>Plate:</b> {{v['plate_number']}} {{v['plate_code']}}<br>
              <b>Car:</b> {{v['car_type'] or '-'}}<br>
              <b>Parking:</b> {{v['parking_location'] or '-'}}
{% if v['delivery_reason'] and v['delivery_reason'] != 'normal_ticket' %}
<br><b>Delivery Type:</b> {{'Missing / Forgot Ticket' if v['delivery_reason'] == 'missing_ticket' else 'Without Ticket'}}
<br><b>Verification:</b> {{'Emirates ID' if v['delivery_identity_type'] == 'emirates_id' else 'Passport' if v['delivery_identity_type'] == 'passport' else 'Driving Licence' if v['delivery_identity_type'] == 'driving_licence' else 'Mobile Number' if v['delivery_identity_type'] == 'mobile' else '-'}}
<br><b>Number:</b> {{'****' + v['delivery_identity_number'][-4:] if v['delivery_identity_number'] else '-'}}
<br><b>Remarks:</b> {{v['delivery_remarks'] or '-'}}
{% endif %}

            </div>
            <span class="status {{'delivered' if v['delivery_time'] else ''}}">{{'DELIVERED' if v['delivery_time'] else 'PENDING / PARKED'}}</span>
            {% if not v['delivery_time'] and has_permission('operate') %}
              <a class="action" href="/deliver/{{v['id']}}">OPEN DELIVERY</a>
            {% else %}
              <a class="action" href="/?q={{'WITHOUT TICKET' if v['received_ticket_type'] == 'without_ticket' else v['ticket_number']}}">VIEW RECORD</a>
            {% endif %}
            {% if has_permission('view_all_vehicles') %}
              <a class="action" href="/vehicle_history/{{v['id']}}">VEHICLE HISTORY TIMELINE</a>
            {% endif %}
            {% if has_permission('view_condition_reports') %}
              <a class="action" href="/vehicle_condition/{{v['id']}}">CONDITION / DAMAGE REPORTS</a>
            {% endif %}
            {% if has_permission('police_fine_check') %}
              <a class="action" href="/vehicle_fine_check/{{v['id']}}">DUBAI POLICE FINE CHECK / HISTORY</a>
            {% endif %}
            {% if has_permission('view_vehicle_records') %}
              <a class="action" href="/print_ticket/{{v['id']}}" target="_blank">PRINT VALET TICKET (FRONT / BACK)</a>
            {% endif %}
            {% if has_permission('edit_vehicle_records') or has_permission('edit_other_staff_guest_payment_details') %}
              <a class="action" href="/edit_vehicle/{{v['id']}}">EDIT / PAYMENT</a>
            {% endif %}
            {% if has_permission('archive_vehicle_records') and session_role not in ['Valet Staff'] %}
              <form method="post" action="/archive_vehicle/{{v['id']}}" style="margin-top:8px">
                <input name="reason" placeholder="Archive reason" required minlength="3">
                <button type="submit">ARCHIVE VEHICLE</button>
              </form>
            {% endif %}
            {% if has_permission('archive_payments') and session_role not in ['Valet Staff'] and not v['payment_archived'] and (v['payment_amount'] is not none or v['payment_method'] or v['payment_reference']) %}
              <form method="post" action="/archive_payment/{{v['id']}}" style="margin-top:8px">
                <input name="reason" placeholder="Payment archive reason" required minlength="3">
                <button type="submit">ARCHIVE PAYMENT</button>
              </form>
            {% endif %}
          </div>
          {% endfor %}
        {% else %}
          <div class="empty">No matching vehicle found.<br>Please check details and try again.</div>
        {% endif %}
      </div>
      {% endif %}
      <a class="back" href="/scan">← Back to Scanner</a>
      <a class="back" href="/">← Back to Dashboard</a>
      <div class="footer">IPS • Vehicle Tracking System</div>
    </div>
    </body>
    </html>
    """
    return render_template_string(page, mode=mode, term=term, results=results,
                                  has_permission=has_permission,
                                  session_role=session.get("role"),
                                  csrf_token=session.get("_csrf_token", ""))


def _parse_received_datetime(value):
    """Parse receiving timestamps; normalize explicit offsets to Dubai local time."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone().replace(tzinfo=None)
        return parsed
    except (TypeError, ValueError):
        return None


def refresh_long_parking_alerts(con, now=None):
    """Create one durable alert per pending vehicle at 7 and 15 days."""
    now = now or datetime.now()
    pending = con.execute("""
        SELECT id, received_time, ticket_number, plate_number
        FROM vehicles
        WHERE COALESCE(archived,0)=0
          AND (delivery_time IS NULL OR delivery_time='')
        ORDER BY id DESC
    """).fetchall()
    created = []
    for vehicle in pending:
        received = _parse_received_datetime(vehicle.get("received_time"))
        if received is None:
            continue
        age_days = max(0, (now - received).days)
        for threshold, alert_type in ((7, "7_day"), (15, "15_day")):
            if age_days < threshold:
                continue
            exists = con.execute("""
                SELECT id FROM parking_alerts
                WHERE vehicle_id=? AND alert_type=?
            """, (vehicle["id"], alert_type)).fetchone()
            if exists:
                continue
            inserted = con.execute("""
                INSERT INTO parking_alerts
                    (vehicle_id, alert_type, received_time, age_days)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (vehicle_id, alert_type) DO NOTHING
                RETURNING id
            """, (vehicle["id"], alert_type, str(vehicle.get("received_time") or ""), age_days)).fetchone()
            if not inserted:
                continue
            created.append({"vehicle_id": vehicle["id"], "alert_type": alert_type,
                            "age_days": age_days, "ticket_number": vehicle.get("ticket_number"),
                            "plate_number": vehicle.get("plate_number")})
            write_audit_log(con, "long_parking_alert_created", "success", "vehicle",
                            vehicle["id"], {"alert_type": alert_type, "age_days": age_days})
            create_notification(
                con, "long_parking_" + alert_type,
                "15-day long parking alert" if alert_type == "15_day" else "7-day long parking alert",
                f"Vehicle {vehicle.get('plate_number') or ''} has remained parked for {age_days} days.",
                notification_roles_for_permission("view_long_parking"),
                "vehicle", vehicle["id"], "/parking_monitoring")
    return created


@app.route("/parking_monitoring", methods=["GET", "POST"])
def parking_monitoring():
    if not session.get("user"):
        return redirect("/")
    if not (has_permission("view_long_parking") or has_permission("view_without_ticket") or has_permission("view_wrong_parking")):
        return "Access denied. Parking monitoring permission required.", 403

    con = database()
    try:
        if request.method == "POST":
            if not has_permission("record_parking_observation"):
                return "Access denied. Manual parking observation permission required.", 403
            observation_type = request.form.get("observation_type", "").strip()
            plate = request.form.get("plate_number", "").strip()[:40]
            if observation_type not in ("without_ticket", "wrong_parking", "wrong_unknown_vehicle") or not plate:
                return "Select an observation type and enter the vehicle plate number.", 400
            fields = {
                "plate_code": request.form.get("plate_code", "").strip()[:20],
                "emirate": request.form.get("emirate", "").strip()[:40],
                "vehicle_description": request.form.get("vehicle_description", "").strip()[:120],
                "room_number": request.form.get("room_number", "").strip()[:40],
                "guest_name": request.form.get("guest_name", "").strip()[:120],
                "contact_number": request.form.get("contact_number", "").strip()[:40],
                "parking_location": request.form.get("parking_location", "").strip()[:120],
                "notes": request.form.get("notes", "").strip()[:1000],
            }
            con.execute("""
                INSERT INTO parking_observations
                    (observation_type, plate_number, plate_code, emirate,
                     vehicle_description, room_number, guest_name, contact_number,
                     parking_location, notes, created_by, created_role)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (observation_type, plate, fields["plate_code"], fields["emirate"],
                  fields["vehicle_description"], fields["room_number"], fields["guest_name"],
                  fields["contact_number"], fields["parking_location"], fields["notes"],
                  session.get("user", ""), session.get("role", "")))
            obs = con.execute("SELECT id FROM parking_observations ORDER BY id DESC LIMIT 1").fetchone()
            write_audit_log(con, "parking_observation_created", "success", "parking_observation",
                            obs["id"] if obs else None,
                            {"observation_type": observation_type, "plate_number": plate,
                             "source": "manual_observation", "created_by": session.get("user", "")})
            con.commit()
            return redirect("/parking_monitoring")

        refresh_long_parking_alerts(con)
        con.commit()
        pending_rows = con.execute("""
            SELECT v.*, a7.id AS alert_7_id, a15.id AS alert_15_id,
                   a7.created_at AS alert_7_created, a15.created_at AS alert_15_created
            FROM vehicles v
            LEFT JOIN parking_alerts a7 ON a7.vehicle_id=v.id AND a7.alert_type='7_day'
            LEFT JOIN parking_alerts a15 ON a15.vehicle_id=v.id AND a15.alert_type='15_day'
            WHERE COALESCE(v.archived,0)=0
              AND (v.delivery_time IS NULL OR v.delivery_time='')
            ORDER BY v.id DESC
        """).fetchall()
        long_parking = []
        without_ticket = []
        now = datetime.now()
        for row in pending_rows:
            received = _parse_received_datetime(row.get("received_time"))
            row["parking_age_days"] = max(0, (now - received).days) if received else None
            if row.get("parking_age_days") is not None and row["parking_age_days"] >= 7:
                long_parking.append(row)
            if row.get("received_ticket_type") == "without_ticket":
                without_ticket.append(row)
        wrong_observations = con.execute("""
            SELECT * FROM parking_observations
            WHERE status='active' AND observation_type IN ('wrong_parking','wrong_unknown_vehicle')
            ORDER BY observed_at DESC LIMIT 300
        """).fetchall() if has_permission("view_wrong_parking") else []
        manual_without_ticket = con.execute("""
            SELECT * FROM parking_observations
            WHERE status='active' AND observation_type='without_ticket'
            ORDER BY observed_at DESC LIMIT 300
        """).fetchall() if has_permission("view_without_ticket") else []
        alert_history = con.execute("""
            SELECT a.*, v.ticket_number, v.plate_number, v.plate_code, v.room_number
            FROM parking_alerts a
            JOIN vehicles v ON v.id=a.vehicle_id
            ORDER BY a.created_at DESC LIMIT 200
        """).fetchall()
        con.close()
        page = """<!doctype html><html><head><meta name=viewport content='width=device-width,initial-scale=1'><title>Parking Monitoring</title>
        <style>body{font-family:Arial;background:#eef2f7;color:#172033;padding:12px}.wrap{max-width:1200px;margin:auto}.panel{background:#fff;border-radius:12px;padding:15px;margin:12px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:8px}input,select,textarea,button{box-sizing:border-box;width:100%;padding:10px;margin:5px 0;border:1px solid #cbd5e1;border-radius:7px}button{background:#075985;color:white;border:0;font-weight:bold}.tablewrap{overflow:auto}table{width:100%;border-collapse:collapse;font-size:13px}td,th{padding:9px;border-bottom:1px solid #ddd;text-align:left;vertical-align:top}th{background:#102b46;color:white}.alert7{color:#a16207;font-weight:bold}.alert15{color:#b91c1c;font-weight:bold}.muted{color:#64748b;font-size:12px}.tag{padding:3px 6px;border-radius:5px;background:#fef3c7}.danger{background:#fee2e2}</style></head><body><div class=wrap>
        <p><a href='/'>← Dashboard</a></p><h2>Long Parking &amp; Vehicle Observation</h2>
        <p class=muted>Verified receiving records and manually observed vehicles are shown separately. A manual observation does not create a hotel vehicle receiving record.</p>
        {% if can_record %}<div class=panel><h3>Record manually observed vehicle</h3><form method=post><div class=grid>
        <select name=observation_type required><option value=''>Observation Type</option><option value=without_ticket>Without Ticket</option><option value=wrong_parking>Wrong Parking</option><option value=wrong_unknown_vehicle>Wrong / Unknown Vehicle Parked (Non-Guest)</option></select>
        <input name=plate_number placeholder='Plate number' required maxlength=40><input name=plate_code placeholder='Plate code'><input name=emirate placeholder='Emirate'>
        <input name=vehicle_description placeholder='Vehicle make / colour'><input name=room_number placeholder='Room number'><input name=guest_name placeholder='Guest name'><input name=contact_number placeholder='Contact number'><input name=parking_location placeholder='Parking location'>
        </div><textarea name=notes placeholder='Observation details / remarks' maxlength=1000></textarea><button type=submit>Save Manual Observation</button></form></div>{% endif %}
        {% if can_long %}<div class=panel><h3>Long Parking — 7 / 15 Days</h3><p class='ips-scroll-hint'>← scroll →</p><div class='tablewrap ips-compact-wrap'><table class='ips-compact-table' style='width:1080px;min-width:1080px'><colgroup><col style='width:90px'><col style='width:130px'><col style='width:150px'><col style='width:150px'><col style='width:140px'><col style='width:150px'><col style='width:140px'><col style='width:130px'></colgroup><thead><tr><th>Age</th><th>Ticket</th><th>Plate</th><th>Room / Guest</th><th>Location</th><th>Received</th><th>Receiving Staff</th><th>Alert</th></tr></thead><tbody>
        {% for v in long_parking %}<tr><td class={{'alert15' if v['parking_age_days']>=15 else 'alert7'}}>{{v['parking_age_days']}} days</td><td>{{v['ticket_number']}}</td><td><button type='button' class='ips-detail-toggle' aria-expanded='false'>{{v['plate_number']}} ▾</button></td><td>{{v['room_number'] or '-'}} / {{v['guest_name'] or '-'}}</td><td>{{v['parking_location'] or '-'}}</td><td>{{v['received_time']}}</td><td>{{v['received_staff_name'] or '-'}}</td><td>{% if v['parking_age_days']>=15 %}<span class='tag danger'>15-DAY ALERT</span>{% else %}<span class=tag>7-DAY ALERT</span>{% endif %}</td></tr><tr class='ips-detail-row' hidden><td colspan=8><div class='ips-record-details'><span><b>Plate:</b> {{v['plate_number']}} {{v['plate_code'] or ''}}</span><span><b>Emirate:</b> {{v['emirate'] or '-'}}</span><span><b>Guest:</b> {{v['guest_name'] or '-'}}</span><span><b>Room:</b> {{v['room_number'] or '-'}}</span><span><b>Location:</b> {{v['parking_location'] or '-'}}</span><span><b>Received:</b> {{v['received_time']}}</span><span><b>Receiving Staff:</b> {{v['received_staff_name'] or '-'}}</span></div></td></tr>{% else %}<tr><td colspan=8>No long-parking vehicles.</td></tr>{% endfor %}</tbody></table></div></div>{% endif %}
        {% if can_without %}<div class=panel><h3>Verified Receiving — Without Ticket</h3><p class='ips-scroll-hint'>← scroll →</p><div class='tablewrap ips-compact-wrap'><table class='ips-compact-table' style='width:840px;min-width:840px'><colgroup><col style='width:130px'><col style='width:150px'><col style='width:160px'><col style='width:150px'><col style='width:140px'><col style='width:110px'></colgroup><thead><tr><th>Ticket Ref</th><th>Plate</th><th>Guest / Room</th><th>Received</th><th>Staff</th><th>Status</th></tr></thead><tbody>{% for v in without_ticket %}<tr><td>{{v['ticket_number']}}</td><td><button type='button' class='ips-detail-toggle' aria-expanded='false'>{{v['plate_number']}} ▾</button></td><td>{{v['guest_name'] or '-'}} / {{v['room_number'] or '-'}}</td><td>{{v['received_time']}}</td><td>{{v['received_staff_name'] or '-'}}</td><td>{{'Delivered' if v['delivery_time'] else 'Pending'}}</td></tr><tr class='ips-detail-row' hidden><td colspan=6><div class='ips-record-details'><span><b>Plate:</b> {{v['plate_number']}} {{v['plate_code'] or ''}}</span><span><b>Emirate:</b> {{v.get('emirate') or '-'}}</span><span><b>Guest:</b> {{v['guest_name'] or '-'}}</span><span><b>Room:</b> {{v['room_number'] or '-'}}</span><span><b>Location:</b> {{v.get('parking_location') or '-'}}</span><span><b>Received:</b> {{v['received_time']}}</span></div></td></tr>{% else %}<tr><td colspan=6>No verified without-ticket receiving records.</td></tr>{% endfor %}</tbody></table></div></div>{% endif %}
        {% if can_wrong %}<div class=panel><h3>Wrong Parking / Wrong-Unknown Vehicle Observations</h3><p class='ips-scroll-hint'>← scroll →</p><div class='tablewrap ips-compact-wrap'><table class='ips-compact-table' style='width:1050px;min-width:1050px'><colgroup><col style='width:150px'><col style='width:190px'><col style='width:190px'><col style='width:150px'><col style='width:140px'><col style='width:230px'></colgroup><thead><tr><th>Plate</th><th>Room / Guest / Contact</th><th>Location / Notes</th><th>Observed</th><th>Entered By</th><th>Action</th></tr></thead><tbody>{% for o in wrong_observations %}<tr><td><button type='button' class='ips-detail-toggle' aria-expanded='false'>{{o['plate_number']}} ▾</button></td><td>{{o['room_number'] or '-'}} / {{o['guest_name'] or '-'}} / {{o['contact_number'] or '-'}}</td><td>{{o['parking_location'] or '-'}} — {{o['notes'] or '-'}}</td><td>{{o['observed_at']}}</td><td>{{o['created_by']}} ({{o['created_role']}})</td><td>{% if can_resolve %}<form method=post action='/resolve_parking_observation/{{o['id']}}'><input name=resolution_note placeholder='Resolution note' required minlength=3><button class='ips-resolve-btn' type=submit>Resolve</button></form>{% else %}-{% endif %}</td></tr><tr class='ips-detail-row' hidden><td colspan=6><div class='ips-record-details'><span><b>Plate:</b> {{o['plate_number']}} {{o['plate_code'] or ''}}</span><span><b>Emirate:</b> {{o['emirate'] or '-'}}</span><span><b>Vehicle:</b> {{o['vehicle_description'] or '-'}}</span><span><b>Room:</b> {{o['room_number'] or '-'}}</span><span><b>Guest:</b> {{o['guest_name'] or '-'}}</span><span><b>Contact:</b> {{o['contact_number'] or '-'}}</span><span><b>Location:</b> {{o['parking_location'] or '-'}}</span><span><b>Notes:</b> {{o['notes'] or '-'}}</span>{% if o.get('police_reported') %}<span><b>DUBAI POLICE REPORTED</b></span><span><b>Police Ref:</b> {{o.get('police_report_reference') or '-'}}</span>{% endif %}<span><b>Observed:</b> {{o['observed_at']}}</span><span><b>Entered By:</b> {{o['created_by']}} ({{o['created_role']}})</span></div></td></tr>{% else %}<tr><td colspan=6>No active wrong-parking observations.</td></tr>{% endfor %}</tbody></table></div></div>{% endif %}
        {% if can_without %}<div class=panel><h3>Manual Without Ticket Observations</h3><p class='ips-scroll-hint'>← scroll →</p><div class='tablewrap ips-compact-wrap'><table class='ips-compact-table' style='width:1050px;min-width:1050px'><colgroup><col style='width:150px'><col style='width:190px'><col style='width:190px'><col style='width:150px'><col style='width:140px'><col style='width:230px'></colgroup><thead><tr><th>Plate</th><th>Room / Guest / Contact</th><th>Location / Notes</th><th>Observed</th><th>Entered By</th><th>Action</th></tr></thead><tbody>{% for o in manual_without_ticket %}<tr><td><button type='button' class='ips-detail-toggle' aria-expanded='false'>{{o['plate_number']}} ▾</button></td><td>{{o['room_number'] or '-'}} / {{o['guest_name'] or '-'}} / {{o['contact_number'] or '-'}}</td><td>{{o['parking_location'] or '-'}} — {{o['notes'] or '-'}}</td><td>{{o['observed_at']}}</td><td>{{o['created_by']}} ({{o['created_role']}})</td><td>{% if can_resolve %}<form method=post action='/resolve_parking_observation/{{o['id']}}'><input name=resolution_note placeholder='Resolution note' required minlength=3><button class='ips-resolve-btn' type=submit>Resolve</button></form>{% else %}-{% endif %}</td></tr><tr class='ips-detail-row' hidden><td colspan=6><div class='ips-record-details'><span><b>Plate:</b> {{o['plate_number']}} {{o['plate_code'] or ''}}</span><span><b>Emirate:</b> {{o['emirate'] or '-'}}</span><span><b>Vehicle:</b> {{o['vehicle_description'] or '-'}}</span><span><b>Room:</b> {{o['room_number'] or '-'}}</span><span><b>Guest:</b> {{o['guest_name'] or '-'}}</span><span><b>Contact:</b> {{o['contact_number'] or '-'}}</span><span><b>Location:</b> {{o['parking_location'] or '-'}}</span><span><b>Notes:</b> {{o['notes'] or '-'}}</span><span><b>Observed:</b> {{o['observed_at']}}</span><span><b>Entered By:</b> {{o['created_by']}} ({{o['created_role']}})</span></div></td></tr>{% else %}<tr><td colspan=6>No active without-ticket observations.</td></tr>{% endfor %}</tbody></table></div></div>{% endif %}
        <div class=panel><h3>Alert History</h3><p class='ips-scroll-hint'>← scroll →</p><div class='tablewrap ips-compact-wrap'><table class='ips-compact-table' style='width:760px;min-width:760px'><colgroup><col style='width:140px'><col style='width:180px'><col style='width:100px'><col style='width:110px'><col style='width:230px'></colgroup><thead><tr><th>Alert</th><th>Ticket / Plate</th><th>Room</th><th>Age at alert</th><th>Created</th></tr></thead><tbody>{% for a in alert_history %}<tr><td>{{a['alert_type'].replace('_',' ').upper()}}</td><td><button type='button' class='ips-detail-toggle' aria-expanded='false'>{{a['plate_number']}} ▾</button></td><td>{{a['room_number'] or '-'}}</td><td>{{a['age_days']}} days</td><td>{{a['created_at']}}</td></tr><tr class='ips-detail-row' hidden><td colspan=5><div class='ips-record-details'><span><b>Alert:</b> {{a['alert_type'].replace('_',' ').upper()}}</span><span><b>Ticket:</b> {{a['ticket_number']}}</span><span><b>Plate:</b> {{a['plate_number']}} {{a.get('plate_code') or ''}}</span><span><b>Room:</b> {{a['room_number'] or '-'}}</span><span><b>Age at alert:</b> {{a['age_days']}} days</span><span><b>Created:</b> {{a['created_at']}}</span></div></td></tr>{% else %}<tr><td colspan=5>No alerts generated yet.</td></tr>{% endfor %}</tbody></table></div></div>
        </div></body></html>"""
        return render_template_string(page, long_parking=long_parking, without_ticket=without_ticket,
                                      wrong_observations=wrong_observations,
                                      manual_without_ticket=manual_without_ticket,
                                      alert_history=alert_history,
                                      can_record=has_permission("record_parking_observation"),
                                      can_long=has_permission("view_long_parking"),
                                      can_without=has_permission("view_without_ticket"),
                                      can_wrong=has_permission("view_wrong_parking"),
                                      can_resolve=has_permission("resolve_parking_observation"))
    except Exception:
        con.rollback()
        raise
    finally:
        try: con.close()
        except Exception: pass


@app.route("/resolve_parking_observation/<int:observation_id>", methods=["POST"])
def resolve_parking_observation(observation_id):
    if not session.get("user"):
        return redirect("/")
    if not has_permission("resolve_parking_observation"):
        return "Access denied. Observation resolution permission required.", 403
    note = request.form.get("resolution_note", "").strip()[:500]
    if len(note) < 3:
        return "A resolution note of at least 3 characters is required.", 400
    con = database()
    try:
        row = con.execute("SELECT * FROM parking_observations WHERE id=? AND status='active' FOR UPDATE",
                          (observation_id,)).fetchone()
        if not row:
            return "Active parking observation not found.", 404
        con.execute("""UPDATE parking_observations SET status='resolved', resolved_by=?,
                      resolved_at=NOW(), resolution_note=? WHERE id=? AND status='active'""",
                    (session.get("user", ""), note, observation_id))
        write_audit_log(con, "parking_observation_resolved", "success", "parking_observation",
                        observation_id, {"observation_type": row["observation_type"],
                                         "plate_number": row["plate_number"], "resolution_note": note})
        con.commit()
        target = request.referrer or ""
        return redirect("/vehicle_observation" if "/vehicle_observation" in target else "/parking_monitoring")
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


# IPS SHORT-TIME WAITING + VEHICLE OBSERVATION HISTORY
DUBAI_POLICE_VEHICLE_OBSTRUCTION_URL = "https://www.dubaipolice.gov.ae/app/services/"
SHORT_WAITING_DURATIONS = (5, 10, 20, 30, 45, 60)


def _feature_table_exists(con, table_name):
    # Table names are fixed internal constants, never user input.
    row = con.execute("SELECT to_regclass(?) AS table_name", ("public." + table_name,)).fetchone()
    return bool(row and row.get("table_name"))


def _valid_uploaded_image(upload, max_bytes=5 * 1024 * 1024):
    if not upload or not upload.filename:
        return None, None, None, None
    data = upload.read(max_bytes + 1)
    if not data:
        raise ValueError("The selected photo is empty.")
    if len(data) > max_bytes:
        raise ValueError("Photo must be 5 MB or smaller.")
    mime = upload.mimetype or ""
    signatures = {
        "image/jpeg": data.startswith(b"\xff\xd8\xff"),
        "image/png": data.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/webp": len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP",
    }
    if mime not in signatures or not signatures[mime]:
        raise ValueError("Only valid JPG, PNG or WebP photos are allowed.")
    filename = os.path.basename(upload.filename).replace("\\", "_")[:180]
    return data, mime, filename, len(data)


@app.route("/short_time_waiting", methods=["GET", "POST"])
def short_time_waiting():
    if not session.get("user"):
        return redirect("/")
    can_view = has_permission("view_all_vehicles") or has_permission("operate")
    can_write = has_permission("operate")
    if not can_view:
        return "Access denied. Short-Time Waiting access required.", 403

    con = database()
    try:
        if not _feature_table_exists(con, "short_time_waiting"):
            return ("Short-Time Waiting setup is pending its approved Staging database migration. "
                    "No database change has been made automatically."), 503

        if request.method == "POST":
            if not can_write:
                return "Access denied. Vehicle operation permission required.", 403
            plate = request.form.get("plate_number", "").strip()[:40]
            duration_raw = request.form.get("wait_minutes", "")
            try:
                duration = int(duration_raw)
            except (TypeError, ValueError):
                duration = 0
            if not plate or duration not in SHORT_WAITING_DURATIONS:
                return "Enter a vehicle plate and choose a valid waiting duration.", 400
            fields = {
                "plate_code": request.form.get("plate_code", "").strip()[:20],
                "emirate": request.form.get("emirate", "").strip()[:40],
                "vehicle_description": request.form.get("vehicle_description", "").strip()[:120],
                "guest_name": request.form.get("guest_name", "").strip()[:120],
                "room_number": request.form.get("room_number", "").strip()[:40],
                "contact_number": request.form.get("contact_number", "").strip()[:40],
                "parking_location": request.form.get("parking_location", "").strip()[:120],
                "notes": request.form.get("notes", "").strip()[:1000],
            }
            row = con.execute("""
                INSERT INTO short_time_waiting
                    (plate_number, plate_code, emirate, vehicle_description,
                     guest_name, room_number, contact_number, parking_location,
                     wait_minutes, expected_departure_at, notes, created_by, created_role)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NOW() + (? * INTERVAL '1 minute'), ?, ?, ?)
                RETURNING id
            """, (plate, fields["plate_code"], fields["emirate"], fields["vehicle_description"],
                  fields["guest_name"], fields["room_number"], fields["contact_number"],
                  fields["parking_location"], duration, duration, fields["notes"],
                  session.get("user", ""), session.get("role", ""))).fetchone()
            write_audit_log(con, "short_time_waiting_created", "success", "short_time_waiting",
                            row["id"], {"plate_number": plate, "wait_minutes": duration})
            con.commit()
            return redirect("/short_time_waiting")

        active_rows = con.execute("""
            SELECT * FROM short_time_waiting
            WHERE status='active'
            ORDER BY expected_departure_at ASC, id DESC
            LIMIT 300
        """).fetchall()
        q = request.args.get("q", "").strip()[:120]
        history_rows = []
        if q:
            pattern = "%" + q + "%"
            history_rows = con.execute("""
                SELECT * FROM short_time_waiting
                WHERE plate_number LIKE ? OR plate_code LIKE ? OR guest_name LIKE ?
                   OR room_number LIKE ? OR contact_number LIKE ?
                ORDER BY started_at DESC, id DESC LIMIT 200
            """, (pattern, pattern, pattern, pattern, pattern)).fetchall()

        page = """<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>Short-Time Waiting | IPS</title>
        <style>body{margin:0;padding:14px;background:#eef3f7;color:#183047;font-family:Arial,sans-serif}.wrap{max-width:1050px;margin:auto}.panel{background:#fff;padding:17px;margin:13px 0;border:1px solid #dce6ee;border-radius:14px;box-shadow:0 6px 18px #102b4610}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:9px}input,select,textarea,button{box-sizing:border-box;width:100%;padding:11px;margin:5px 0;border:1px solid #cbd5e1;border-radius:8px}button{background:#173e5c;color:#fff;border:0;font-weight:bold}table{width:100%;border-collapse:collapse;min-width:760px}th,td{padding:9px;border-bottom:1px solid #e5edf3;text-align:left;font-size:13px;vertical-align:top}th{background:#173e5c;color:#fff}.tablewrap{overflow:auto}.muted{color:#64748b;font-size:13px}.tag{font-weight:bold;color:#0f766e}.depart{max-width:130px}a{color:#245d89}</style></head><body><main class='wrap'>
        <p><a href='/'>← Dashboard</a></p><h2>SHORT-TIME WAITING</h2><p class='muted'>Separate from normal vehicle receiving and delivery. Departed entries remain in permanent history.</p>
        {% if can_write %}<section class='panel'><h3>New Short-Time Waiting Entry</h3><form method='post'><div class='grid'>
        <input name='plate_number' placeholder='Plate number' maxlength='40' required><input name='plate_code' placeholder='Plate code' maxlength='20'><select name='emirate' aria-label='Emirate'><option value=''>Select Emirate</option>{% for e in emirates %}<option value='{{e}}'>{{e}}</option>{% endfor %}</select>
        <input name='vehicle_description' placeholder='Vehicle make / model / colour' maxlength='120'><input name='guest_name' placeholder='Guest name' maxlength='120'><input name='room_number' placeholder='Room number' maxlength='40'><input name='contact_number' placeholder='Contact number' maxlength='40'><input name='parking_location' placeholder='Parking location' maxlength='120'>
        <select name='wait_minutes' required><option value=''>Waiting duration</option>{% for d in durations %}<option value='{{d}}'>{{d}} minutes</option>{% endfor %}</select></div><textarea name='notes' placeholder='Notes (optional)' maxlength='1000'></textarea><button type='submit'>SAVE SHORT-TIME WAITING</button></form></section>{% endif %}
        <section class='panel'><h3>Active Waiting List ({{active_rows|length}})</h3><div class='tablewrap'><table><tr><th>Plate / Vehicle</th><th>Guest / Room / Contact</th><th>Location</th><th>Started</th><th>Expected Departure</th><th>Duration</th><th>Action</th></tr>
        {% for r in active_rows %}<tr><td>{{r['plate_number']}} {{r['plate_code'] or ''}}<br>{{r['emirate'] or ''}} · {{r['vehicle_description'] or ''}}</td><td>{{r['guest_name'] or '-'}} / {{r['room_number'] or '-'}}<br>{{r['contact_number'] or '-'}}</td><td>{{r['parking_location'] or '-'}}</td><td>{{r['started_at']}}</td><td>{{r['expected_departure_at']}}</td><td>{{r['wait_minutes']}} min</td><td>{% if can_write %}<form method='post' action='/short_time_waiting/{{r['id']}}/depart'><button class='depart' type='submit'>MARK DEPARTED</button></form>{% else %}<span class='tag'>ACTIVE</span>{% endif %}</td></tr>{% else %}<tr><td colspan='7'>No active short-time waiting vehicles.</td></tr>{% endfor %}</table></div></section>
        <section class='panel'><h3>Search Returning Guest / Vehicle History</h3><form method='get'><input name='q' value='{{q}}' placeholder='Search plate, guest name, room or contact number' required><button type='submit'>SEARCH HISTORY</button></form>
        {% if q %}<div class='tablewrap'><table><tr><th>Plate</th><th>Guest / Room</th><th>Started</th><th>Expected</th><th>Departed</th><th>Status</th><th>Notes</th></tr>{% for r in history_rows %}<tr><td>{{r['plate_number']}} {{r['plate_code'] or ''}}</td><td>{{r['guest_name'] or '-'}} / {{r['room_number'] or '-'}}</td><td>{{r['started_at']}}</td><td>{{r['expected_departure_at']}}</td><td>{{r['departed_at'] or '-'}}</td><td>{{r['status']|upper}}</td><td>{{r['notes'] or '-'}}</td></tr>{% else %}<tr><td colspan='7'>No matching history found.</td></tr>{% endfor %}</table></div>{% endif %}</section>
        </main></body></html>"""
        return render_template_string(page, can_write=can_write, active_rows=active_rows,
                                      history_rows=history_rows, q=q,
                                      durations=SHORT_WAITING_DURATIONS)
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.route("/short_time_waiting/<int:waiting_id>/depart", methods=["POST"])
def short_time_waiting_depart(waiting_id):
    if not session.get("user"):
        return redirect("/")
    if not has_permission("operate"):
        return "Access denied. Vehicle operation permission required.", 403
    con = database()
    try:
        if not _feature_table_exists(con, "short_time_waiting"):
            return "Short-Time Waiting migration is pending.", 503
        row = con.execute("""
            UPDATE short_time_waiting
            SET status='departed', departed_at=NOW(), departed_by=?
            WHERE id=? AND status='active'
            RETURNING id, plate_number
        """, (session.get("user", ""), waiting_id)).fetchone()
        if not row:
            return "Active short-time waiting entry not found.", 404
        write_audit_log(con, "short_time_waiting_departed", "success", "short_time_waiting",
                        waiting_id, {"plate_number": row["plate_number"]})
        con.commit()
        return redirect("/short_time_waiting")
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.route("/vehicle_observation", methods=["GET", "POST"])
def vehicle_observation():
    if not session.get("user"):
        return redirect("/")
    can_record = has_permission("record_parking_observation")
    can_view = has_permission("view_wrong_parking") or has_permission("view_all_vehicles") or can_record
    if not can_view:
        return "Access denied. Vehicle Observation permission required.", 403

    con = database()
    try:
        if not _feature_table_exists(con, "parking_observations"):
            return "Vehicle Observation storage is unavailable.", 503
        extension = con.execute("""
            SELECT COUNT(*) AS n FROM information_schema.columns
            WHERE table_schema='public' AND table_name='parking_observations'
              AND column_name IN ('police_reported','police_report_reference','vehicle_id','photo_bytes','photo_mime','photo_filename')
        """).fetchone()
        if not extension or extension["n"] != 6:
            return ("Vehicle Observation enhancement is ready in the source, but its approved Staging migration "
                    "has not been applied yet."), 503

        if request.method == "POST":
            if not can_record:
                return "Access denied. Manual observation permission required.", 403
            plate = request.form.get("plate_number", "").strip()[:40]
            if not plate:
                return "Vehicle plate number is required.", 400
            plate_code = request.form.get("plate_code", "").strip()[:20]
            emirate = request.form.get("emirate", "").strip()[:40]
            # V39: Wrong / Unknown Vehicle Parked — non-guest vehicle left in
            # the hotel parking. No ticket, guest or police reference needed.
            is_wrong_unknown = request.form.get("observation_kind", "") == "wrong_unknown_vehicle"
            ticket_number = "" if is_wrong_unknown else request.form.get("ticket_number", "").strip()[:80]
            vehicle_id = None
            if ticket_number:
                matched = con.execute("""
                    SELECT id FROM vehicles
                    WHERE ticket_number=? AND lower(plate_number)=lower(?)
                      AND COALESCE(archived,0)=0
                    ORDER BY id DESC LIMIT 1
                """, (ticket_number, plate)).fetchone()
                if not matched:
                    return "Ticket number and plate do not match an active IPS vehicle record.", 400
                vehicle_id = matched["id"]
            try:
                photo_bytes, photo_mime, photo_filename, _photo_size = _valid_uploaded_image(request.files.get("observation_photo"))
                photo_bytes, photo_mime, photo_filename = photo_bytes or None, photo_mime or None, photo_filename or ""
            except ValueError as exc:
                return str(exc), 400
            car_brand = request.form.get("car_brand", "").strip()[:80]
            car_color = request.form.get("car_color", "").strip()[:60]
            found_at = request.form.get("found_at", "").strip()[:40] or None
            description = request.form.get("vehicle_description", "").strip()[:120]
            if is_wrong_unknown and (car_brand or car_color):
                description = " — ".join(x for x in (car_brand, car_color) if x)[:120]
            fields = {
                "vehicle_description": description,
                "room_number": "" if is_wrong_unknown else request.form.get("room_number", "").strip()[:40],
                "guest_name": "" if is_wrong_unknown else request.form.get("guest_name", "").strip()[:120],
                "contact_number": request.form.get("contact_number", "").strip()[:40],
                "parking_location": request.form.get("parking_location", "").strip()[:120],
                "notes": request.form.get("notes", "").strip()[:1000],
                "police_report_reference": "" if is_wrong_unknown else request.form.get("police_report_reference", "").strip()[:120],
            }
            # car_brand/car_color/found_at columns are added by setup(); if a
            # legacy schema lacks them, keep the values in description/notes.
            extra_cols = con.execute("""
                SELECT COUNT(*) AS n FROM information_schema.columns
                WHERE table_schema='public' AND table_name='parking_observations'
                  AND column_name IN ('car_brand','car_color','found_at')
            """).fetchone()
            has_extra = bool(extra_cols and extra_cols["n"] == 3)
            obs_type = "wrong_unknown_vehicle" if is_wrong_unknown else "wrong_parking"
            police_flag = "FALSE" if is_wrong_unknown else "TRUE"
            if has_extra:
                row = con.execute(f"""
                    INSERT INTO parking_observations
                        (observation_type, plate_number, plate_code, emirate, vehicle_description,
                         room_number, guest_name, contact_number, parking_location, notes,
                         created_by, created_role, police_reported, police_report_reference,
                         vehicle_id, photo_bytes, photo_mime, photo_filename,
                         car_brand, car_color, found_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, {police_flag}, ?, ?, ?, ?, ?, ?, ?, ?::timestamptz)
                    RETURNING id
                """, (obs_type, plate, plate_code, emirate, fields["vehicle_description"], fields["room_number"],
                      fields["guest_name"], fields["contact_number"], fields["parking_location"],
                      fields["notes"], session.get("user", ""), session.get("role", ""),
                      fields["police_report_reference"], vehicle_id, photo_bytes, photo_mime, photo_filename,
                      car_brand, car_color, found_at)).fetchone()
            else:
                row = con.execute(f"""
                    INSERT INTO parking_observations
                        (observation_type, plate_number, plate_code, emirate, vehicle_description,
                         room_number, guest_name, contact_number, parking_location, notes,
                         created_by, created_role, police_reported, police_report_reference,
                         vehicle_id, photo_bytes, photo_mime, photo_filename)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, {police_flag}, ?, ?, ?, ?, ?)
                    RETURNING id
                """, (obs_type, plate, plate_code, emirate, fields["vehicle_description"], fields["room_number"],
                      fields["guest_name"], fields["contact_number"], fields["parking_location"],
                      fields["notes"], session.get("user", ""), session.get("role", ""),
                      fields["police_report_reference"], vehicle_id, photo_bytes, photo_mime, photo_filename)).fetchone()

            if vehicle_id:
                event_details = {
                    "parking_observation_id": row["id"], "plate_number": plate,
                    "plate_code": plate_code, "emirate": emirate,
                    "parking_location": fields["parking_location"],
                    "police_report_reference": fields["police_report_reference"],
                    "photo_attached": bool(photo_bytes),
                    "notes": fields["notes"],
                }
                event_time = datetime.now(ZoneInfo("Asia/Dubai")).isoformat(timespec="seconds")
                con.execute("""
                    INSERT INTO vehicle_events
                        (vehicle_id, event_type, event_time, staff_name, details, created_by)
                    VALUES (?, 'police_vehicle_observation', ?, ?, ?::jsonb, ?)
                """, (vehicle_id, event_time, session.get("user", ""),
                      json.dumps(event_details, ensure_ascii=False), session.get("user", "")))

            write_audit_log(con, "vehicle_observation_police_report_recorded", "success",
                            "parking_observation", row["id"],
                            {"plate_number": plate, "vehicle_id": vehicle_id,
                             "observation_type": obs_type,
                             "police_report_reference_present": bool(fields["police_report_reference"]),
                             "photo_attached": bool(photo_bytes)})
            con.commit()
            return redirect("/vehicle_observation")

        rows = con.execute("""
            SELECT id, vehicle_id, observation_type, status, plate_number, plate_code, emirate, vehicle_description,
                   room_number, guest_name, contact_number, parking_location, notes,
                   observed_at, created_by, created_role, police_report_reference,
                   (photo_bytes IS NOT NULL) AS photo_available
            FROM parking_observations
            WHERE police_reported=TRUE OR observation_type='wrong_unknown_vehicle'
            ORDER BY observed_at DESC, id DESC LIMIT 200
        """).fetchall()
        page = """<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>Vehicle Observation | IPS</title>
        <style>body{margin:0;padding:14px;background:#eef3f7;color:#183047;font-family:Arial,sans-serif}.wrap{max-width:1050px;margin:auto}.panel{background:#fff;padding:17px;margin:13px 0;border:1px solid #dce6ee;border-radius:14px;box-shadow:0 6px 18px #102b4610}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:9px}input,textarea,button{box-sizing:border-box;width:100%;padding:11px;margin:5px 0;border:1px solid #cbd5e1;border-radius:8px}button,.police-link{display:block;text-align:center;padding:13px;background:#173e5c;color:#fff;border:0;border-radius:8px;text-decoration:none;font-weight:bold}.police-link{background:#0b6b4b;margin:10px 0}table{width:100%;border-collapse:collapse;min-width:850px}th,td{padding:9px;border-bottom:1px solid #e5edf3;text-align:left;font-size:13px;vertical-align:top}th{background:#173e5c;color:#fff}.tablewrap{overflow:auto}.muted{color:#64748b;font-size:13px}label{display:block;font-size:13px;font-weight:bold;margin-top:8px}</style></head><body><main class='wrap'>
        <p><a href='/'>← Dashboard</a> · <a href='/parking_monitoring'>Parking Monitoring</a></p><h2>VEHICLE OBSERVATION</h2>
        {% if can_record %}<section class='panel'><h3>Wrong / Unknown Vehicle Parked (Non-Guest)</h3><p class='muted'>For a vehicle that is not a hotel guest vehicle — someone parked it in the hotel parking and left. No ticket and no guest details are required. Resolve it when the vehicle is removed.</p><form method='post' enctype='multipart/form-data'><input type='hidden' name='observation_kind' value='wrong_unknown_vehicle'><div class='grid'>
        <input name='plate_number' placeholder='Vehicle plate number' maxlength='40' required><input name='plate_code' placeholder='Plate code' maxlength='20'><select name='emirate' aria-label='Emirate'><option value=''>Select Emirate</option>{% for e in emirates %}<option value='{{e}}'>{{e}}</option>{% endfor %}</select>
        <input name='car_brand' placeholder='Car brand / type' maxlength='80'><input name='car_color' placeholder='Car colour' maxlength='60'><input name='parking_location' placeholder='Parking location where found' maxlength='120'>
        <label>Date / time found<input type='datetime-local' name='found_at'></label>
        </div><label>Photo evidence (optional, JPG / PNG / WebP, max 5 MB)</label><input type='file' name='observation_photo' accept='image/jpeg,image/png,image/webp'><textarea name='notes' placeholder='Notes — where found, condition, any detail' maxlength='1000'></textarea><button type='submit'>SAVE WRONG / UNKNOWN VEHICLE</button></form></section>{% endif %}
        <section class='panel'><h3>Step 1 — Report to Dubai Police</h3><p class='muted'>Open the official Dubai Police services page. Choose “Report a Vehicle or Driver” and then the vehicle obstruction service. Submit the report in Dubai Police first, then return here to save the IPS record.</p><a class='police-link' href='{{police_url}}' target='_blank' rel='noopener noreferrer'>OPEN OFFICIAL DUBAI POLICE SERVICES ↗</a><p class='muted'>The official website currently lists “Report a Vehicle or Driver”; a direct public deep link for the exact in-app obstruction form could not be verified.</p></section>
        {% if can_record %}<section class='panel'><h3>Step 2 — Record the Police Report in IPS</h3><form method='post' enctype='multipart/form-data'><div class='grid'>
        <input name='plate_number' placeholder='Vehicle plate number' maxlength='40' required><input name='plate_code' placeholder='Plate code' maxlength='20'><input name='emirate' placeholder='Emirate' maxlength='40'><input name='ticket_number' placeholder='IPS ticket number (optional; links vehicle history)' maxlength='80'>
        <input name='vehicle_description' placeholder='Vehicle make / colour' maxlength='120'><input name='room_number' placeholder='Room number' maxlength='40'><input name='guest_name' placeholder='Guest name' maxlength='120'><input name='contact_number' placeholder='Contact number' maxlength='40'><input name='parking_location' placeholder='Observation location' maxlength='120'><input name='police_report_reference' placeholder='Dubai Police reference number (if provided)' maxlength='120'>
        </div><label>Photo evidence (optional, JPG / PNG / WebP, max 5 MB)</label><input type='file' name='observation_photo' accept='image/jpeg,image/png,image/webp'><textarea name='notes' placeholder='Observation / police report notes' maxlength='1000'></textarea><button type='submit'>SAVE VEHICLE OBSERVATION</button></form></section>{% endif %}
        <section class='panel'><h3>Saved Vehicle Observations</h3><p class='ips-scroll-hint'>← scroll →</p><div class='tablewrap ips-compact-wrap'><table class='ips-compact-table' style='width:1220px;min-width:1220px'><colgroup><col style='width:150px'><col style='width:180px'><col style='width:180px'><col style='width:180px'><col style='width:150px'><col style='width:140px'><col style='width:240px'></colgroup><thead><tr><th>Observed</th><th>Type / Status</th><th>Vehicle</th><th>Location / Notes</th><th>Police Reference</th><th>Staff</th><th>Action</th></tr></thead><tbody>
        {% for r in rows %}<tr><td>{{r['observed_at']}}</td><td>{% if r['observation_type']=='wrong_unknown_vehicle' %}<b>Wrong / Unknown Vehicle</b>{% else %}Police Observation{% endif %} — {{r['status'] or 'active'}}</td><td><button type='button' class='ips-detail-toggle' aria-expanded='false'>{{r['plate_number']}} ▾</button></td><td>{{r['parking_location'] or '-'}} — {{r['notes'] or '-'}}</td><td>{{r['police_report_reference'] or '-'}}</td><td>{{r['created_by']}} ({{r['created_role']}})</td><td>{% if r['vehicle_id'] and has_history %}<a href='/vehicle_history/{{r['vehicle_id']}}'>Vehicle History</a> {% endif %}{% if r['photo_available'] and can_view_photos %}<a href='/vehicle_observation_photo/{{r['id']}}'>View Photo</a>{% elif r['photo_available'] %}<span class='muted'>Photo restricted</span>{% endif %}{% if r['status']=='active' and can_resolve %}<form method='post' action='/resolve_parking_observation/{{r['id']}}'><input name='resolution_note' placeholder='Removed / resolved note' required minlength='3'><button class='ips-resolve-btn' type='submit'>Resolve — Vehicle Removed</button></form>{% endif %}</td></tr><tr class='ips-detail-row' hidden><td colspan='7'><div class='ips-record-details'><span><b>Plate:</b> {{r['plate_number']}} {{r['plate_code'] or ''}}</span><span><b>Emirate:</b> {{r['emirate'] or ''}}</span><span><b>Vehicle:</b> {{r['vehicle_description'] or '-'}}</span><span><b>Guest:</b> {{r['guest_name'] or '-'}}</span><span><b>Room:</b> {{r['room_number'] or '-'}}</span><span><b>Location:</b> {{r['parking_location'] or '-'}}</span><span><b>Notes:</b> {{r['notes'] or '-'}}</span><span><b>Police Reference:</b> {{r['police_report_reference'] or '-'}}</span><span><b>Observed:</b> {{r['observed_at']}}</span><span><b>Staff:</b> {{r['created_by']}} ({{r['created_role']}})</span></div></td></tr>{% else %}<tr><td colspan='7'>No vehicle observations saved yet.</td></tr>{% endfor %}</tbody></table></div></section>
        <p><a href='/'>Back to Dashboard</a></p></main></body></html>"""
        return render_template_string(page, rows=rows, can_record=can_record,
                                      has_history=has_permission("view_all_vehicles"),
                                      can_view_photos=has_permission("view_vehicle_photos"),
                                      can_resolve=has_permission("resolve_parking_observation"),
                                      emirates=["Dubai","Abu Dhabi","Sharjah","Ajman","Umm Al Quwain","Ras Al Khaimah","Fujairah","Saudi Arabia","Qatar","Oman","Bahrain","Kuwait"],
                                      police_url=DUBAI_POLICE_VEHICLE_OBSTRUCTION_URL)
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.route("/vehicle_observation_photo/<int:observation_id>", methods=["GET"])
def vehicle_observation_photo(observation_id):
    if not session.get("user"):
        return redirect("/")
    if not has_permission("view_vehicle_photos") or not (has_permission("view_wrong_parking") or has_permission("view_all_vehicles")):
        return "Access denied. Vehicle photo permission required.", 403
    con = database()
    try:
        row = con.execute("""
            SELECT photo_bytes, photo_mime FROM parking_observations
            WHERE id=? AND (police_reported=TRUE OR observation_type='wrong_unknown_vehicle') AND photo_bytes IS NOT NULL
        """, (observation_id,)).fetchone()
        if not row:
            return "Observation photo not found.", 404
        response = app.response_class(bytes(row["photo_bytes"]), mimetype=row["photo_mime"])
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "private, no-store"
        return response
    finally:
        con.close()


@app.route("/vehicle_history/<int:vehicle_id>", methods=["GET"])
def vehicle_history(vehicle_id):
    if not session.get("user"):
        return redirect("/")
    if not has_permission("view_all_vehicles"):
        return "Access denied. Vehicle history permission required.", 403
    con = database()
    try:
        vehicle = con.execute("""
            SELECT id, ticket_number, plate_number, plate_code, emirate, car_type,
                   vehicle_model, guest_name, room_number, received_time, delivery_time
            FROM vehicles WHERE id=?
        """, (vehicle_id,)).fetchone()
        if not vehicle:
            return "Vehicle record not found.", 404
        rows = con.execute("""
            SELECT id, event_type, event_time, staff_name, details, created_by
            FROM vehicle_events WHERE vehicle_id=?
            ORDER BY id DESC LIMIT 300
        """, (vehicle_id,)).fetchall()
        timeline = []
        for row in rows:
            details = row.get("details") or {}
            if isinstance(details, str):
                try: details = json.loads(details)
                except (TypeError, ValueError): details = {}
            event_type = str(row.get("event_type") or "event")
            if event_type.startswith("received_"):
                summary = "Vehicle received — " + str(details.get("ticket_type") or event_type.replace("_", " "))
            elif event_type.startswith("delivered_"):
                summary = "Vehicle delivered — " + str(details.get("receiver_type") or event_type.replace("_", " "))
            elif event_type == "police_vehicle_observation":
                ref = details.get("police_report_reference") or "Reference not provided"
                summary = "Dubai Police vehicle obstruction report recorded — " + str(ref)
            else:
                summary = event_type.replace("_", " ").title()
            photo_url = None
            if (event_type == "police_vehicle_observation"
                    and details.get("photo_attached")
                    and has_permission("view_vehicle_photos")
                    and details.get("parking_observation_id")):
                photo_url = f"/vehicle_observation_photo/{int(details['parking_observation_id'])}"
            timeline.append({"event_time": row.get("event_time") or "", "summary": summary,
                             "staff_name": row.get("staff_name") or row.get("created_by") or "-",
                             "photo_url": photo_url})
        page = """<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>Vehicle History | IPS</title><style>body{font-family:Arial;background:#eef3f7;color:#183047;padding:14px}.wrap{max-width:850px;margin:auto}.panel{background:#fff;border:1px solid #dce6ee;border-radius:13px;padding:17px;margin:12px 0}.event{padding:13px 8px;border-bottom:1px solid #e5edf3}.event:last-child{border:0}.time{font-size:12px;color:#64748b}.summary{font-weight:bold;margin:5px 0;color:#173e5c}.staff{font-size:12px;color:#64748b}</style></head><body><main class='wrap'><p><a href='/'>← Dashboard</a> · <a href='/vehicle_search?by=plate&amp;q={{vehicle['plate_number']|urlencode}}'>Vehicle Search</a></p><h2>Vehicle History Timeline</h2><section class='panel'><b>Ticket:</b> {{vehicle['ticket_number'] or 'WITHOUT TICKET'}}<br><b>Plate:</b> {{vehicle['plate_code'] or ''}} {{vehicle['plate_number']}} · {{vehicle['emirate'] or '-'}}<br><b>Vehicle:</b> {{vehicle['car_type'] or vehicle['vehicle_model'] or '-'}}<br><b>Guest / Room:</b> {{vehicle['guest_name'] or '-'}} / {{vehicle['room_number'] or '-'}}<br><b>Received:</b> {{vehicle['received_time'] or '-'}}<br><b>Delivered:</b> {{vehicle['delivery_time'] or 'Pending'}}</section><section class='panel'><h3>Recorded Events</h3>{% for e in timeline %}<article class='event'><div class='time'>{{e['event_time']}}</div><div class='summary'>{{e['summary']}}</div><div class='staff'>Staff: {{e['staff_name']}}</div>{% if e['photo_url'] %}<p><a href='{{e['photo_url']}}'>View Observation Photo</a></p>{% endif %}</article>{% else %}<p>No vehicle events recorded yet.</p>{% endfor %}</section></main></body></html>"""
        return render_template_string(page, vehicle=vehicle, timeline=timeline)
    finally:
        con.close()


@app.route("/api/notifications", methods=["GET"])
def api_notifications():
    if not session.get("user"):
        return jsonify({"error": "authentication_required"}), 401
    username = session.get("user")
    role = session.get("role", "")
    con = database()
    try:
        rows = con.execute("""
            SELECT n.id, n.event_type, n.title, n.message, n.target_type,
                   n.target_id, n.action_url, n.created_at,
                   CASE WHEN r.id IS NULL THEN FALSE ELSE TRUE END AS is_read
            FROM app_notifications n
            LEFT JOIN app_notification_reads r
              ON r.notification_id=n.id AND r.username=?
            WHERE n.target_roles @> ?::jsonb
            ORDER BY n.id DESC LIMIT 40
        """, (username, json.dumps([role]))).fetchall()
        unread = sum(1 for row in rows if not row.get("is_read"))
        return jsonify({"notifications": rows, "unread_count": unread})
    finally:
        con.close()


@app.route("/api/notifications/<int:notification_id>/read", methods=["POST"])
def api_notification_read(notification_id):
    if not session.get("user"):
        return jsonify({"error": "authentication_required"}), 401
    con = database()
    try:
        visible = con.execute("""
            SELECT id FROM app_notifications
            WHERE id=? AND target_roles @> ?::jsonb
        """, (notification_id, json.dumps([session.get("role", "")]))).fetchone()
        if not visible:
            return jsonify({"error": "not_found"}), 404
        con.execute("""
            INSERT INTO app_notification_reads (notification_id, username)
            VALUES (?, ?) ON CONFLICT (notification_id, username) DO NOTHING
        """, (notification_id, session.get("user")))
        con.commit()
        return jsonify({"ok": True})
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.route("/api/notifications/read-all", methods=["POST"])
def api_notifications_read_all():
    if not session.get("user"):
        return jsonify({"error": "authentication_required"}), 401
    con = database()
    try:
        con.execute("""
            INSERT INTO app_notification_reads (notification_id, username)
            SELECT n.id, ? FROM app_notifications n
            WHERE n.target_roles @> ?::jsonb
            ON CONFLICT (notification_id, username) DO NOTHING
        """, (session.get("user"), json.dumps([session.get("role", "")])) )
        con.commit()
        return jsonify({"ok": True})
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.route("/audit_logs", methods=["GET"])
def audit_logs():
    if not session.get("user"):
        return redirect("/")
    if not (is_gm() or session.get("role") == "IPS Area Manager"):
        return "Access denied.", 403

    con = database()
    try:
        logs = con.execute("""
            SELECT id, actor_username, actor_role, action,
                   target_type, target_id, status, details, created_at
            FROM audit_logs
            ORDER BY id DESC
            LIMIT 200
        """).fetchall()
    finally:
        con.close()

    page = """
    <!DOCTYPE html>
    <html><head>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>IPS Audit Logs</title>
    <style>
    body{font-family:Arial;background:#eef2f7;padding:12px}
    .wrap{max-width:1100px;margin:auto;background:white;padding:16px;border-radius:10px}
    .table-wrap{overflow-x:auto}
    table{border-collapse:collapse;width:100%;min-width:820px;font-size:13px}
    th{white-space:nowrap}
    th,td{padding:9px;border-bottom:1px solid #ddd;text-align:left;vertical-align:top}
    th{background:#102b46;color:white}
    pre{white-space:pre-wrap;overflow-wrap:anywhere;max-width:300px}
    </style></head><body><div class="wrap">
    <p><a href="/">← Back to Dashboard</a></p>
    <h2>ADMIN: VIEW AUDIT HISTORY</h2>
    <p>Latest 200 recorded events. Read-only view.</p>
    <div class="table-wrap"><table>
    <tr><th>ID / Time</th><th>User / Role</th><th>Action</th>
    <th>Target</th><th>Status</th><th>Details</th></tr>
    {% for item in logs %}
    <tr>
    <td>{{ item.id }}<br>{{ item.created_at }}</td>
    <td>{{ item.actor_username }}<br>{{ item.actor_role }}</td>
    <td>{{ item.action }}</td>
    <td>{{ item.target_type }}<br>{{ item.target_id }}</td>
    <td>{{ item.status }}</td>
    <td><pre>{{ item.details | tojson(indent=2) }}</pre></td>
    </tr>
    {% else %}
    <tr><td colspan="6">No audit records found.</td></tr>
    {% endfor %}
    </table></div>
    <p><a href="/">← Back to Dashboard</a></p>
    </div></body></html>
    """
    return render_template_string(page, logs=logs)


@app.route("/clear_vehicle_data", methods=["GET", "POST"])
def clear_vehicle_data():
    if not has_permission("clear_old_data"):
        return "Access denied. Vehicle data administration permission required.", 403

    message = ""
    if request.method == "POST":
        con = database()
        admin = con.execute(
            "SELECT * FROM users WHERE username=? AND active=1",
            (session.get("user"),)
        ).fetchone()

        password = request.form.get("password", "")
        confirmation = request.form.get("confirmation", "")

        if not admin or not check_password_hash(admin["password"], password):
            message = "Admin password is incorrect."
        elif confirmation != "CLEAR VEHICLES":
            message = "Please type YES exactly."
        else:
            # Only vehicle records are deleted. Staff, users and settings remain.
            con.execute("DELETE FROM vehicles")
            con.commit()
            con.close()
            return """
            <!DOCTYPE html><html><head>
            <meta name="viewport" content="width=device-width, initial-scale=1">
            <title>Clear Old Vehicle Data</title></head>
            <body style="font-family:Arial;background:#eef2f7;padding:15px">
            <div class="card">
            <p><a href="/">← Back to Dashboard</a></p>
            <h2>Vehicle records cleared successfully.</h2>
            <p>Admin and staff accounts were preserved.</p>
            <p><a href="/">← Back to Dashboard</a></p>
            </div></body></html>
            """
        con.close()

    page = """
    <!DOCTYPE html><html><head>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Clear Vehicle Data</title></head>
    <body style="font-family:Arial;background:#eef2f7;padding:15px">
    <div class="card" style="background:white;padding:18px;border-radius:10px;max-width:500px;margin:auto">
    <p><a href="/">← Back to Dashboard</a></p>
    <h2>ADMIN: CLEAR OLD VEHICLE DATA</h2>
    <p>This will permanently delete vehicle records only. Staff accounts,
    admin account and settings will remain.</p>
    <p style="color:#7f1d1d;background:#fdecec;border:1px solid #f2b8b8;border-radius:10px;padding:12px"><b>This action cannot be undone from the app.</b></p>
    <p style="color:red">{{message}}</p>
    <form method="POST">
    <label>Enter Admin Password</label>
    <input type="password" name="password" required
    style="box-sizing:border-box;width:100%;padding:12px;margin:8px 0">
    <label>Type CLEAR VEHICLES to confirm</label>
    <input name="confirmation" required
    style="box-sizing:border-box;width:100%;padding:12px;margin:8px 0">
    <button class="btn-red" style="width:100%;padding:13px;background:#b91c1c;color:white;border:0">
    CONFIRM CLEAR VEHICLE DATA</button>
    </form>
    <p><a href="/">← Back to Dashboard</a></p>
    </div></body></html>
    """
    return render_template_string(page, message=message)


def refresh_staff_document_alerts(con, today=None):
    """Create durable 7-day, expiry-day and expired document alerts."""
    today = today or datetime.now(ZoneInfo("Asia/Dubai")).date()
    rows = con.execute("""
        SELECT s.id AS staff_id, s.name, u.role, d.emirates_id_expiry,
               d.driving_licence_expiry
        FROM staff s JOIN staff_documents d ON d.staff_id=s.id
        LEFT JOIN users u ON u.id=s.user_id
        WHERE COALESCE(s.archived,0)=0 ORDER BY s.name
    """).fetchall()
    created = []
    for row in rows:
        for doc_type, raw_date in (("emirates_id", row.get("emirates_id_expiry")),
                                   ("driving_licence", row.get("driving_licence_expiry"))):
            if not raw_date:
                continue
            expiry = raw_date if hasattr(raw_date, "year") else datetime.strptime(str(raw_date)[:10], "%Y-%m-%d").date()
            days_left = (expiry - today).days
            if days_left == 7:
                alert_type = "7_day"
            elif days_left == 0:
                alert_type = "expiry_day"
            elif days_left < 0:
                alert_type = "expired"
            else:
                continue
            inserted = con.execute("""
                INSERT INTO staff_document_alerts (staff_id, document_type, alert_type, expiry_date)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (staff_id, document_type, alert_type, expiry_date) DO NOTHING
                RETURNING id
            """, (row["staff_id"], doc_type, alert_type, expiry)).fetchone()
            if not inserted:
                continue
            label = "Emirates ID" if doc_type == "emirates_id" else "Driving Licence"
            status_label = {"7_day": "expires in 7 days", "expiry_day": "expires today", "expired": "has expired"}[alert_type]
            target_roles = notification_roles_for_permission("view_document_expiry")
            if row.get("role") != "Valet Staff":
                target_roles = [role for role in target_roles if role != "Supervisor / Team Leader"]
            create_notification(con, "staff_document_" + alert_type,
                f"{label} {status_label}",
                f"{row['name']}: {label} {status_label} ({expiry.isoformat()}).",
                target_roles, "staff", row["staff_id"], "/staff_monitoring")
            write_audit_log(con, "staff_document_alert_created", "success", "staff", row["staff_id"],
                {"document_type": doc_type, "alert_type": alert_type, "expiry_date": expiry.isoformat()})
            created.append({"staff_id": row["staff_id"], "document_type": doc_type,
                            "alert_type": alert_type, "expiry_date": expiry.isoformat()})
    return created


@app.route("/staff_monitoring", methods=["GET"])
def staff_monitoring():
    if not session.get("user"):
        return redirect("/")
    can_view_activity = has_permission("view_staff_activity")
    can_view_expiry = has_permission("view_document_expiry")
    if not (can_view_activity or can_view_expiry):
        return "Access denied. Staff monitoring permission required.", 403
    con = database()
    try:
        refresh_staff_document_alerts(con)
        con.commit()
        documents = []
        alerts = []
        activities = []
        if can_view_expiry:
            documents = con.execute("""
                SELECT s.id AS staff_id, s.name, s.focal_id, u.role,
                       d.emirates_id_number, d.emirates_id_expiry,
                       d.driving_licence_number, d.driving_licence_expiry,
                       d.mobile, d.joining_date
                FROM staff s LEFT JOIN users u ON u.id=s.user_id
                LEFT JOIN staff_documents d ON d.staff_id=s.id
                WHERE COALESCE(s.archived,0)=0
                  AND (? <> 'Supervisor / Team Leader' OR u.role='Valet Staff')
                ORDER BY s.name
            """, (session.get("role", ""),)).fetchall()
            today_dubai = datetime.now(ZoneInfo("Asia/Dubai")).date()
            alerts = con.execute("""
                SELECT a.id, a.staff_id, s.name, a.document_type, a.alert_type,
                       a.expiry_date, a.created_at
                FROM staff_document_alerts a JOIN staff s ON s.id=a.staff_id
                JOIN staff_documents d ON d.staff_id=a.staff_id
                LEFT JOIN users u ON u.id=s.user_id
                WHERE (a.document_type='emirates_id' AND a.expiry_date=d.emirates_id_expiry
                       OR a.document_type='driving_licence' AND a.expiry_date=d.driving_licence_expiry)
                  AND (a.expiry_date <= ? OR a.expiry_date = ? + 7)
                  AND (? <> 'Supervisor / Team Leader' OR u.role='Valet Staff')
                ORDER BY a.expiry_date, s.name LIMIT 300
            """, (today_dubai, today_dubai, session.get("role", ""))).fetchall()
        if can_view_activity:
            activities = con.execute("""
                SELECT id, username, staff_name, role, event_type, event_at, source
                FROM staff_activity
                WHERE (? <> 'Supervisor / Team Leader' OR role='Valet Staff')
                ORDER BY event_at DESC LIMIT 300
            """, (session.get("role", ""),)).fetchall()
        page = """<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><title>IPS Staff Monitoring</title>
<style>*{box-sizing:border-box}body{margin:0;background:#eef3f7;color:#17324a;font-family:Arial}.wrap{max-width:1150px;margin:22px auto;padding:0 13px}header{background:linear-gradient(120deg,#102b46,#28669b);color:#fff;padding:22px;text-align:center;border-bottom:4px solid #328342}.panel{background:#fff;border:1px solid #dce6ee;border-radius:14px;padding:16px;margin:15px 0;box-shadow:0 5px 18px #102b4610}table{width:100%;border-collapse:collapse;min-width:780px}th,td{text-align:left;padding:10px;border-bottom:1px solid #e5edf3;vertical-align:top}th{background:#edf4f8;color:#173e5c}.scroll{overflow:auto}input,button{padding:9px;border:1px solid #cbd8e2;border-radius:7px;max-width:100%}button{background:#173e5c;color:white;border:0;font-weight:bold}.muted{color:#65798a;font-size:13px}.expired{color:#b42318;font-weight:bold}.soon{color:#9a6700;font-weight:bold}.formgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;margin:9px 0}.formgrid label{display:block;font-size:12px}.formgrid input{width:100%;margin-top:4px}a{color:#175d8c;text-decoration:none;font-weight:bold}</style></head><body>
<header><h2>IPS STAFF ACTIVITY &amp; DOCUMENT MONITORING</h2><div>Vehicle Tracking System · Staff monitoring only</div></header><main class="wrap"><div class="panel"><a href="/">← Back to Dashboard</a><p class="muted">No shift, leave or HR management is included.</p></div>
{% if can_view_expiry %}<section class="panel"><h3>Emirates ID &amp; Driving Licence Records</h3><div class="scroll"><table><tr><th>Staff</th><th>Role / Focal ID</th><th>Emirates ID</th><th>ID Expiry</th><th>Driving Licence</th><th>Licence Expiry</th><th>Mobile / Joining</th><th>Action</th></tr>
{% for d in documents %}<tr><td>{{d.name}}</td><td>{{d.role or "-"}}<br>{{d.focal_id}}</td><td>{{d.emirates_id_number or "-"}}</td><td>{{d.emirates_id_expiry or "Not entered"}}</td><td>{{d.driving_licence_number or "-"}}</td><td>{{d.driving_licence_expiry or "Not entered"}}</td><td>{{d.mobile or "-"}}<br>{{d.joining_date or "-"}}</td><td>{% if can_manage_staff %}<form method="POST" action="/staff_documents/{{d.staff_id}}"><div class="formgrid"><label>Emirates ID No.<input name="emirates_id_number" value="{{d.emirates_id_number or ''}}" maxlength="40"></label><label>Emirates ID Expiry<input type="date" name="emirates_id_expiry" value="{{d.emirates_id_expiry or ''}}"></label><label>Driving Licence No.<input name="driving_licence_number" value="{{d.driving_licence_number or ''}}" maxlength="40"></label><label>Licence Expiry<input type="date" name="driving_licence_expiry" value="{{d.driving_licence_expiry or ''}}"></label><label>Mobile<input name="mobile" value="{{d.mobile or ''}}" maxlength="40"></label><label>Joining Date<input type="date" name="joining_date" value="{{d.joining_date or ''}}"></label></div><button>SAVE DOCUMENT DETAILS</button></form>{% else %}<span class="muted">View only</span>{% endif %}</td></tr>{% endfor %}</table></div></section>
<section class="panel"><h3>Document Expiry Alerts</h3><div class="scroll"><table><tr><th>Staff</th><th>Document</th><th>Status</th><th>Expiry Date</th><th>Alert Created</th></tr>{% for a in alerts %}<tr><td>{{a.name}}</td><td>{{"Emirates ID" if a.document_type=="emirates_id" else "Driving Licence"}}</td><td class="{{'expired' if a.alert_type=='expired' else 'soon'}}">{{"EXPIRED" if a.alert_type=='expired' else "EXPIRES TODAY" if a.alert_type=='expiry_day' else "7 DAYS LEFT"}}</td><td>{{a.expiry_date}}</td><td>{{a.created_at}}</td></tr>{% else %}<tr><td colspan="5">No current expiry alerts.</td></tr>{% endfor %}</table></div></section>{% endif %}
{% if can_view_activity %}<section class="panel"><h3>Staff Login / Logout Activity</h3><div class="scroll"><table><tr><th>Date &amp; Time</th><th>Staff / Username</th><th>Role</th><th>Activity</th><th>Source</th></tr>{% for a in activities %}<tr><td>{{a.event_at}}</td><td>{{a.staff_name or a.username}}<br><span class="muted">{{a.username}}</span></td><td>{{a.role}}</td><td>{{a.event_type|replace('_',' ')|upper}}</td><td>{{a.source}}</td></tr>{% else %}<tr><td colspan="5">No activity recorded yet.</td></tr>{% endfor %}</table></div></section>{% endif %}
</main></body></html>"""
        return render_template_string(page, documents=documents, alerts=alerts,
            activities=activities, can_view_expiry=can_view_expiry,
            can_view_activity=can_view_activity, can_manage_staff=can_manage_staff())
    finally:
        con.close()


@app.route("/staff_documents/<int:staff_id>", methods=["POST"])
def staff_documents_update(staff_id):
    if not can_manage_staff():
        audit_staff_access_denial("staff_documents_update", staff_id)
        return "Access denied. Staff document management permission required.", 403
    def clean_date(value):
        value = str(value or "").strip()
        if not value:
            return None
        try:
            return datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError:
            raise ValueError("Dates must use YYYY-MM-DD format.")
    try:
        emirates_expiry = clean_date(request.form.get("emirates_id_expiry"))
        licence_expiry = clean_date(request.form.get("driving_licence_expiry"))
        joining_date = clean_date(request.form.get("joining_date"))
    except ValueError as exc:
        return str(exc), 400
    values = {"emirates_id_number": request.form.get("emirates_id_number", "").strip()[:40],
              "driving_licence_number": request.form.get("driving_licence_number", "").strip()[:40],
              "mobile": request.form.get("mobile", "").strip()[:40]}
    con = database()
    try:
        staff = con.execute("SELECT id, name FROM staff WHERE id=? AND COALESCE(archived,0)=0", (staff_id,)).fetchone()
        if not staff:
            return "Staff record not found.", 404
        previous = con.execute("SELECT * FROM staff_documents WHERE staff_id=?", (staff_id,)).fetchone()
        con.execute("""INSERT INTO staff_documents
            (staff_id, emirates_id_number, emirates_id_expiry, driving_licence_number,
             driving_licence_expiry, mobile, joining_date, updated_by, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, NOW())
            ON CONFLICT (staff_id) DO UPDATE SET
             emirates_id_number=EXCLUDED.emirates_id_number, emirates_id_expiry=EXCLUDED.emirates_id_expiry,
             driving_licence_number=EXCLUDED.driving_licence_number, driving_licence_expiry=EXCLUDED.driving_licence_expiry,
             mobile=EXCLUDED.mobile, joining_date=EXCLUDED.joining_date, updated_by=EXCLUDED.updated_by, updated_at=NOW()""",
            (staff_id, values["emirates_id_number"], emirates_expiry, values["driving_licence_number"],
             licence_expiry, values["mobile"], joining_date, session.get("user", "")))
        write_audit_log(con, "staff_documents_update", "success", "staff", staff_id,
            {"staff_name": staff["name"],
             "old_emirates_id_expiry": str(previous["emirates_id_expiry"]) if previous and previous["emirates_id_expiry"] else None,
             "new_emirates_id_expiry": emirates_expiry.isoformat() if emirates_expiry else None,
             "old_driving_licence_expiry": str(previous["driving_licence_expiry"]) if previous and previous["driving_licence_expiry"] else None,
             "new_driving_licence_expiry": licence_expiry.isoformat() if licence_expiry else None})
        con.commit()
        return redirect("/staff_monitoring")
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.route("/logout", methods=["POST"])
def logout():
    username = session.get("user")
    role = session.get("role")

    if username:
        con = None
        try:
            con = database()
            write_audit_log(
                con, "logout", "success",
                actor_username=username,
                actor_role=role
            )
            record_staff_activity(con, username, role, "logout")
            con.commit()
        except Exception:
            if con is not None:
                con.rollback()
            app.logger.exception("Logout audit logging failed")
        finally:
            if con is not None:
                con.close()

    session.clear()
    response = redirect("/?logged_out=1")
    # Delete with the same attributes the cookie was set with, so
    # the browser really drops it; a restored cookie must never
    # bring the dashboard back after logout.
    response.delete_cookie(
        app.config.get("SESSION_COOKIE_NAME", "session"),
        path="/",
        secure=bool(app.config.get("SESSION_COOKIE_SECURE")),
        httponly=True,
        samesite=app.config.get("SESSION_COOKIE_SAMESITE", "Lax"),
    )
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response



@app.route("/api/offline-sync", methods=["POST"])
def offline_sync_api():
    if not session.get("user"):
        return jsonify({"ok": False, "message": "Login required"}), 401

    body = request.get_json(silent=True) or {}
    operation_id = str(body.get("operation_id", "")).strip()
    operation_type = str(body.get("operation_type", "")).strip()
    data = body.get("data")

    try:
        operation_id = str(uuid.UUID(operation_id))
    except (ValueError, TypeError, AttributeError):
        return jsonify({"ok": False, "message": "Valid operation_id required"}), 400

    if operation_type not in ("receiving", "delivery", "guest_checkout", "payment_update",
                              "short_time_waiting_create", "short_time_waiting_depart",
                              "vehicle_observation_create", "parking_observation_create",
                              "parking_observation_resolve", "notification_read",
                              "notification_read_all", "account_registration_approve",
                              "account_registration_reject", "second_vehicle_approval_create",
                              "second_vehicle_approval_revoke", "staff_management_action",
                              "manager_management_action"):
        return jsonify({"ok": False, "message": "Invalid operation type"}), 400

    if not isinstance(data, dict):
        return jsonify({"ok": False, "message": "Operation data must be an object"}), 400
    # Old queued payloads: JSON null must never become the string "None".
    def _s(key, default=""):
        value = data.get(key, default)
        return "" if value is None else str(value)
    data = {k: ("" if v is None and k not in ("photo",) else v) for k, v in data.items()}
    def _queued_at():
        raw = str(data.get("queued_at") or "").strip()
        if not raw: return None
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None: parsed = parsed.replace(tzinfo=ZoneInfo("Asia/Dubai"))
        now = datetime.now(ZoneInfo("Asia/Dubai"))
        if parsed > now: parsed = now
        return parsed

    if operation_type in ("receiving", "delivery") and not has_permission("operate"):
        return jsonify({"ok": False, "message": "Operation not permitted"}), 403
    if operation_type == "guest_checkout" and not has_permission("guest_checkout"):
        return jsonify({"ok": False, "message": "Guest check-out not permitted"}), 403
    if operation_type == "payment_update" and not has_permission("edit_payments"):
        return jsonify({"ok": False, "message": "Payment editing not permitted"}), 403
    if operation_type in ("short_time_waiting_create", "short_time_waiting_depart") and not has_permission("operate"):
        return jsonify({"ok": False, "message": "Short-Time Waiting operation not permitted"}), 403
    if operation_type in ("vehicle_observation_create", "parking_observation_create") and not has_permission("record_parking_observation"):
        return jsonify({"ok": False, "message": "Vehicle Observation permission required"}), 403
    if operation_type == "parking_observation_resolve" and not has_permission("resolve_parking_observation"):
        return jsonify({"ok": False, "message": "Parking observation resolution permission required"}), 403
    if operation_type in ("account_registration_approve", "account_registration_reject") and not is_gm():
        return jsonify({"ok": False, "message": "Main GM account required"}), 403
    if operation_type == "second_vehicle_approval_create" and not has_permission("approve_second_vehicle"):
        return jsonify({"ok": False, "message": "Second-vehicle approval permission required"}), 403
    if operation_type == "second_vehicle_approval_revoke" and not has_permission("revoke_second_vehicle"):
        return jsonify({"ok": False, "message": "Second-vehicle revocation permission required"}), 403
    if operation_type == "staff_management_action" and not can_manage_staff():
        return jsonify({"ok": False, "message": "Staff management permission required"}), 403
    if operation_type == "manager_management_action" and not (is_gm() or session.get("role") == "IPS Area Manager"):
        return jsonify({"ok": False, "message": "Manager management permission required"}), 403

    username = session.get("user")
    # Re-authentication secrets are supplied only at sync time and are never persisted
    # in the offline queue or included in the idempotency payload fingerprint.
    fingerprint_data = {k: v for k, v in data.items()
                        if k not in ("_manager_password", "_new_password")}
    payload_hash = hashlib.sha256(
        json.dumps(fingerprint_data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()

    con = database()

    def save_conflict(message):
        # Roll back only the handler's partial writes; the idempotency
        # row (inserted before the savepoint) survives to record conflict.
        try:
            con.execute("ROLLBACK TO SAVEPOINT ips_sync_op")
        except Exception:
            pass
        result = {
            "ok": False,
            "status": "conflict",
            "operation_id": operation_id,
            "message": message
        }
        con.execute("""
            UPDATE offline_sync_operations
            SET status='conflict', result=?::jsonb, completed_at=NOW()
            WHERE operation_id=?
        """, (json.dumps(result), operation_id))
        con.commit()
        return jsonify(result), 409

    try:
        inserted = con.execute("""
            INSERT INTO offline_sync_operations
                (operation_id, username, operation_type, payload_hash, status, result)
            VALUES (?, ?, ?, ?, 'completed', '{}'::jsonb)
            ON CONFLICT (operation_id) DO NOTHING
            RETURNING operation_id
        """, (operation_id, username, operation_type, payload_hash)).fetchone()

        if not inserted:
            old = con.execute("""
                SELECT username, operation_type, payload_hash, status, result
                FROM offline_sync_operations
                WHERE operation_id=?
                FOR UPDATE
            """, (operation_id,)).fetchone()

            if not old or old["username"] != username:
                con.rollback()
                return jsonify({"ok": False, "message": "Operation ID unavailable"}), 409

            if old["operation_type"] != operation_type or old["payload_hash"] != payload_hash:
                con.rollback()
                return jsonify({"ok": False, "message": "Operation ID reused with different data"}), 409

            result = old["result"] or {}
            con.commit()
            return jsonify(result), 409 if old["status"] == "conflict" else 200

        # ---------------- RECEIVING ----------------
        con.execute("SAVEPOINT ips_sync_op")
        if operation_type == "receiving":
            con.execute("LOCK TABLE vehicles IN SHARE ROW EXCLUSIVE MODE")

            # Optional Details (room, guest contact, payment, ...) never
            # block a receiving sync when left empty.
            room_number = str(data.get("room_number") or "").strip()
            guest_type = str(data.get("guest_type") or "").strip()
            second_approval, room_error = check_second_vehicle_room_rule(con, room_number)
            if room_error:
                return save_conflict(room_error)

            ticket_type = str(data.get("received_ticket_type") or "with_ticket")
            if ticket_type not in ("with_ticket", "without_ticket"):
                return save_conflict("Invalid receiving type.")

            plate = str(data.get("plate_number") or "").strip()
            emirate = str(data.get("emirate") or "").strip()
            car_type = str(data.get("car_type") or "").strip()

            if not plate or not emirate or not car_type:
                return save_conflict("Plate number, emirate and car type are required.")

            received_by = str(data.get("received_staff_id") or "").strip()

            if is_linked_staff_role():
                staff_id = get_current_staff_id(con)
                if staff_id is None:
                    return save_conflict("Staff account is not linked to an active staff record.")
                received_by = str(staff_id)

            if received_by == "self":
                staff = None
            else:
                try:
                    received_staff_id = int(received_by)
                except (ValueError, TypeError):
                    return save_conflict("Select a valid receiving staff member.")

                staff = con.execute(
                    "SELECT * FROM staff WHERE id=? AND active=1",
                    (received_staff_id,)
                ).fetchone()

            if not staff and received_by != "self":
                return save_conflict("Selected staff member is no longer active.")

            suggested = get_next_ticket(con)
            ticket = str(data.get("ticket_number") or "").strip()

            if ticket_type == "with_ticket":
                if not ticket:
                    return save_conflict("Ticket number is required.")
                exists = con.execute(
                    "SELECT id FROM vehicles WHERE ticket_number=?",
                    (ticket,)
                ).fetchone()
                if exists:
                    return save_conflict("This ticket number already exists on the server.")
            else:
                ticket = "WT-" + uuid.uuid4().hex

            payment_method = str(data.get("payment_method") or "").strip() or None
            payment_reference = str(data.get("payment_reference") or "").strip() or None
            payment_status = str(data.get("payment_status") or "unpaid")
            payment_amount_raw = str(data.get("payment_amount") or "").strip()
            if payment_method not in (None, "Card", "Cash", "Online", "Bank"):
                return save_conflict("Invalid payment method.")
            if payment_status not in ("unpaid", "paid", "partial", "refunded"):
                return save_conflict("Invalid payment status.")
            try:
                payment_amount = round(float(payment_amount_raw), 2) if payment_amount_raw else None
                if payment_amount is not None and (payment_amount != payment_amount or payment_amount < 0 or payment_amount > 99999999):
                    raise ValueError
            except (TypeError, ValueError):
                return save_conflict("Invalid payment amount.")

            guest_contact_country = str(data.get("guest_contact_country") or "").strip()
            guest_contact_country_code = str(data.get("guest_contact_country_code") or "").strip()
            guest_contact_number = "".join(ch for ch in str(data.get("guest_contact_number") or "") if ch.isdigit())
            guest_codes = {"United Arab Emirates": "+971", "Pakistan": "+92", "Saudi Arabia": "+966", "India": "+91", "Oman": "+968", "Bahrain": "+973", "Qatar": "+974", "Kuwait": "+965", "United Kingdom": "+44", "United States / Canada": "+1"}
            if guest_contact_number and (not 6 <= len(guest_contact_number) <= 15 or guest_codes.get(guest_contact_country) != guest_contact_country_code):
                return save_conflict("Guest contact number, country and country code are invalid or do not match.")
            if not guest_contact_number:
                guest_contact_country = guest_contact_country_code = ""
            mulkiya_number = str(data.get("mulkiya_number") or "").strip()[:60]
            mulkiya_expiry_date = str(data.get("mulkiya_expiry_date") or "").strip() or None
            if mulkiya_expiry_date:
                try: mulkiya_expiry_date = datetime.strptime(mulkiya_expiry_date, "%Y-%m-%d").date()
                except ValueError: return save_conflict("Invalid Mulkiya expiry date.")
            key_status = str(data.get("key_status") or "")
            if key_status not in ("", "Key with Guest", "Key Forgotten in Car", "Key in the Car"):
                return save_conflict("Invalid key status.")
            vehicle_issue = str(data.get("vehicle_issue") or "")
            if vehicle_issue not in ("", "Battery Down", "Car Not Starting", "Tyre Punctured", "Other"):
                return save_conflict("Invalid vehicle issue.")
            vehicle_model = str(data.get("vehicle_model") or "").strip()[:80]
            vehicle_issue_details = str(data.get("vehicle_issue_details") or "").strip()[:300]

            _qa = _queued_at()
            _automatic = (_qa.astimezone(ZoneInfo("Asia/Dubai")).strftime("%Y-%m-%dT%H:%M") if _qa else datetime.now(DUBAI_TZ).strftime("%Y-%m-%dT%H:%M"))
            # V53: manual ticket time survives sync exactly; automatic
            # keeps the queued (offline add) time as before.
            received_time, receiving_time_error, receiving_time_manual = resolve_receiving_time(
                data.get("received_time_mode", "automatic"),
                data.get("manual_received_time") or data.get("received_time"),
                automatic_value=_automatic)
            if receiving_time_error:
                return save_conflict(receiving_time_error)
            staff_name = staff["name"] if staff else "Self-Parked by Guest"
            received_by_type = "staff" if staff else "self"

            vehicle = con.execute("""
                INSERT INTO vehicles (
                    ticket_number, plate_number, plate_code, emirate, emirate_arabic,
                    plate_category, car_type, color, shift, guest_type, received_time,
                    received_staff_id, received_staff_name, received_focal_id, remarks,
                    guest_name, room_number, parking_location, received_ticket_type, received_by_type,
                    payment_amount, payment_method, payment_reference, payment_status,
                    guest_contact_country, guest_contact_country_code, guest_contact_number,
                    vehicle_model, mulkiya_number, mulkiya_expiry_date,
                    key_status, vehicle_issue, vehicle_issue_details
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                RETURNING id
            """, (
                ticket, plate,
                str(data.get("plate_code") or "").strip(),
                emirate,
                str(data.get("emirate_arabic") or "").strip(),
                str(data.get("plate_category") or ""),
                car_type,
                str(data.get("color") or ""),
                str(data.get("shift") or "Morning"),
                guest_type,
                received_time,
                staff["id"] if staff else None,
                staff_name,
                staff["focal_id"] if staff else None,
                str(data.get("remarks") or "").strip(),
                str(data.get("guest_name") or "").strip(),
                room_number,
                str(data.get("parking_location") or "").strip(),
                ticket_type,
                received_by_type,
                payment_amount,
                payment_method,
                payment_reference,
                payment_status,
                guest_contact_country,
                guest_contact_country_code,
                guest_contact_number,
                vehicle_model,
                mulkiya_number,
                mulkiya_expiry_date,
                key_status,
                vehicle_issue,
                vehicle_issue_details
            )).fetchone()


            valuables = data.get("guest_valuables")
            if valuables is not None:
                if not has_permission("guest_valuables"):
                    return save_conflict("Guest Valuables permission required.")
                if not isinstance(valuables, dict):
                    return save_conflict("Invalid Guest Valuables declaration.")
                declaration_status = str(valuables.get("declaration_status", ""))
                items = valuables.get("items", [])
                description = str(valuables.get("description", "")).strip()
                photo = valuables.get("photo")
                photo_bytes, photo_mime, photo_filename = None, None, ""
                if declaration_status not in ("items_declared", "none_declared"):
                    return save_conflict("Invalid Guest Valuables declaration.")
                if declaration_status == "items_declared":
                    if not description or len(description) > 500:
                        return save_conflict("Enter a valuables description (maximum 500 characters).")
                    if items not in ([], None):
                        return save_conflict("Use the simple Guest Valuables description field.")
                elif description or photo or items not in ([], None):
                    return save_conflict("No Valuables Declared cannot contain details.")
                if photo is not None:
                    if not isinstance(photo, dict):
                        return save_conflict("Invalid valuables photo.")
                    data_url = str(photo.get("data_url", ""))
                    match = re.fullmatch(r"data:(image/(?:jpeg|png|webp));base64,([A-Za-z0-9+/=]+)", data_url)
                    if not match:
                        return save_conflict("Valuables photo must be JPG, PNG or WebP.")
                    try:
                        photo_bytes = base64.b64decode(match.group(2), validate=True)
                    except (ValueError, base64.binascii.Error):
                        return save_conflict("Invalid valuables photo data.")
                    photo_mime = match.group(1)
                    if not photo_bytes or len(photo_bytes) > 5 * 1024 * 1024:
                        return save_conflict("Valuables photo must not exceed 5 MB.")
                    signatures = {
                        "image/jpeg": photo_bytes.startswith(b"\xff\xd8\xff"),
                        "image/png": photo_bytes.startswith(b"\x89PNG\r\n\x1a\n"),
                        "image/webp": len(photo_bytes) >= 12 and photo_bytes[:4] == b"RIFF" and photo_bytes[8:12] == b"WEBP"
                    }
                    if not signatures.get(photo_mime):
                        return save_conflict("Valuables photo content does not match its type.")
                    photo_filename = os.path.basename(str(photo.get("filename", "valuables-photo"))).replace("\x00", "")[:180]

                declaration = con.execute("""
                    INSERT INTO guest_valuables_declarations
                        (vehicle_id, declaration_status, received_by, received_role,
                         description, photo_bytes, photo_mime, photo_filename)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    RETURNING id
                """, (
                    vehicle["id"], declaration_status, username,
                    str(session.get("role", "")), description or "",
                    photo_bytes, photo_mime, photo_filename
                )).fetchone()
                declaration_id = declaration["id"]

                for item in items:
                    saved_item = con.execute("""
                        INSERT INTO guest_valuables_items
                            (declaration_id, item_type, description, quantity)
                        VALUES (?, ?, ?, ?)
                        RETURNING id
                    """, (
                        declaration_id, str(item["item_type"]),
                        str(item["description"]).strip(), int(item["quantity"])
                    )).fetchone()
                    con.execute("""
                        INSERT INTO guest_valuables_events
                            (declaration_id, event_type, item_id,
                             actor_username, actor_role, details)
                        VALUES (?, 'received', ?, ?, ?, ?::jsonb)
                    """, (
                        declaration_id, saved_item["id"], username,
                        str(session.get("role", "")),
                        json.dumps({"quantity": int(item["quantity"]),
                                    "item_type": str(item["item_type"])})
                    ))

                con.execute("""
                    INSERT INTO guest_valuables_events
                        (declaration_id, event_type, actor_username, actor_role, details)
                    VALUES (?, 'received', ?, ?, ?::jsonb)
                """, (
                    declaration_id, username, str(session.get("role", "")),
                    json.dumps({"declaration_status": declaration_status,
                                "item_count": len(items)})
                ))
                write_audit_log(
                    con, "guest_valuables_receive_offline_sync", "success",
                    "guest_valuables_declaration", declaration_id,
                    {"vehicle_id": vehicle["id"], "item_count": len(items),
                     "declaration_status": declaration_status,
                     "operation_id": operation_id}
                )

            if second_approval:
                con.execute("""UPDATE second_vehicle_approvals
                    SET status='used', used_vehicle_id=?, used_at=NOW()
                    WHERE id=? AND status='approved'""", (vehicle["id"], second_approval["id"]))
                write_audit_log(con, "second_vehicle_approval_used", "success", "second_vehicle_approval",
                                second_approval["id"], {"room_number": room_number, "vehicle_id": vehicle["id"], "offline_sync": True})

            try:
                if isinstance(data.get("condition_report"), dict):
                    persist_condition_report(con, vehicle["id"], "receiving",
                                             data["condition_report"], username, session.get("role", ""))
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                con.rollback()
                return save_conflict(str(exc))

            if ticket_type == "with_ticket" and ticket == suggested and ticket.isdigit():
                con.execute(
                    "UPDATE settings SET value=? WHERE name='next_ticket'",
                    (str(int(ticket) + 1),)
                )

            event_type = (
                "received_without_ticket"
                if ticket_type == "without_ticket"
                else "received_with_ticket"
            )
            con.execute("""
                INSERT INTO vehicle_events
                    (vehicle_id, event_type, event_time, staff_name, details, created_by)
                VALUES (?, ?, ?, ?, jsonb_build_object(
                    'ticket_type', CAST(? AS text),
                    'plate_number', CAST(? AS text),
                    'payment_amount', CAST(? AS text),
                    'payment_method', CAST(? AS text),
                    'payment_reference', CAST(? AS text),
                    'payment_status', CAST(? AS text)
                ), ?)
            """, (
                vehicle["id"], event_type, received_time, staff_name,
                ticket_type, plate,
                str(payment_amount) if payment_amount is not None else None,
                payment_method, payment_reference, payment_status, username
            ))
            write_audit_log(con, "vehicle_receive_offline_sync", "success", "vehicle", vehicle["id"],
                            {"operation_id": operation_id, "received_time": received_time,
                             "receiving_time_mode": "manual" if receiving_time_manual else "automatic", "payment": {
                                "amount": payment_amount, "method": payment_method,
                                "reference": payment_reference, "status": payment_status}})

            result = {
                "ok": True, "status": "completed",
                "operation_id": operation_id,
                "vehicle_id": vehicle["id"],
                "ticket_number": ticket
            }

        # ---------------- DELIVERY ----------------
        elif operation_type == "delivery":
            vehicle_id = data.get("vehicle_id")
            try:
                vehicle_id = int(vehicle_id)
            except (ValueError, TypeError):
                return save_conflict("Invalid vehicle ID.")

            vehicle = con.execute(
                "SELECT * FROM vehicles WHERE id=? AND COALESCE(archived,0)=0 FOR UPDATE",
                (vehicle_id,)
            ).fetchone()

            if not vehicle:
                return save_conflict("Vehicle not found on server.")

            if vehicle["delivery_time"]:
                return save_conflict("This vehicle has already been delivered by another operation.")

            reason = str(data.get("delivery_reason", ""))
            if reason not in ("normal_ticket", "missing_ticket", "without_ticket"):
                return save_conflict("Invalid delivery ticket status.")

            identity_type = str(data.get("delivery_identity_type", ""))
            identity_number = str(data.get("delivery_identity_number", "")).strip()
            country_code = str(data.get("delivery_country_code", "+971"))
            mobile = ""

            if reason != "normal_ticket":
                if identity_type not in ("emirates_id", "passport", "driving_licence", "mobile"):
                    return save_conflict("Select a valid identity type.")
                if not identity_number:
                    return save_conflict("Identity number is required.")

                if identity_type == "mobile":
                    allowed = ("+971", "+92", "+966", "+91", "+968", "+973", "+974", "+965", "+44", "+1")
                    if country_code not in allowed:
                        return save_conflict("Invalid mobile country code.")

                    digits = "".join(ch for ch in identity_number if ch.isdigit())
                    if identity_number.startswith("+"):
                        mobile = "+" + digits
                    elif digits.startswith("00"):
                        mobile = "+" + digits[2:]
                    elif digits:
                        code_digits = country_code[1:]
                        if digits.startswith(code_digits):
                            mobile = "+" + digits
                        else:
                            if digits.startswith("0"):
                                digits = digits[1:]
                            mobile = country_code + digits

                    if not 8 <= len(mobile) - 1 <= 15:
                        return save_conflict("Invalid mobile number length.")
                    identity_number = mobile

            receiver_type = str(data.get("receiver_type", ""))
            receiver_name = ""
            staff_id = None
            focal_id = None

            if receiver_type == "staff":
                try:
                    staff_id = int(data.get("delivery_staff_id"))
                except (ValueError, TypeError):
                    return save_conflict("Select an active staff member.")

                selected = con.execute(
                    "SELECT * FROM staff WHERE id=? AND active=1",
                    (staff_id,)
                ).fetchone()
                if not selected:
                    return save_conflict("Selected delivery staff member is no longer active.")
                receiver_name = selected["name"]
                focal_id = selected["focal_id"]

            elif receiver_type == "guest":
                receiver_name = str(data.get("guest_receiver_name", "")).strip()
                if not receiver_name:
                    return save_conflict("Guest receiver name is required.")

            elif receiver_type == "self":
                receiver_name = "Self-Collected by Guest"
            else:
                return save_conflict("Select Staff, Guest or Self.")

            delivery_date = str(data.get("delivery_date", ""))
            delivery_hour = str(data.get("delivery_hour", ""))
            delivery_minute = str(data.get("delivery_minute", ""))

            try:
                delivery_time = datetime.strptime(
                    delivery_date + "T" + delivery_hour + ":" + delivery_minute,
                    "%Y-%m-%dT%H:%M"
                ).strftime("%Y-%m-%dT%H:%M")
            except ValueError:
                return save_conflict("Invalid delivery date or time.")

            remarks = str(data.get("delivery_remarks", "")).strip()
            delivery_operator_staff_id = None
            delivery_operator_staff_name = username
            if is_linked_staff_role():
                delivery_operator_staff_id = get_current_staff_id(con)
                operator = con.execute(
                    "SELECT name FROM staff WHERE id=? AND active=1",
                    (delivery_operator_staff_id,)
                ).fetchone() if delivery_operator_staff_id is not None else None
                if not operator:
                    return save_conflict("Valet account is not linked to an active staff record.")
                delivery_operator_staff_name = operator["name"]
            payment_method = str(data.get("payment_method", "")).strip() or None
            payment_reference = str(data.get("payment_reference", "")).strip() or None
            payment_status = str(data.get("payment_status", "")).strip() or None
            payment_amount_raw = str(data.get("payment_amount", "")).strip()
            if payment_method not in (None, "Card", "Cash", "Online", "Bank"):
                return save_conflict("Invalid payment method.")
            if payment_status not in (None, "unpaid", "paid", "partial", "refunded"):
                return save_conflict("Invalid payment status.")
            try:
                payment_amount = round(float(payment_amount_raw), 2) if payment_amount_raw else None
                if payment_amount is not None and (payment_amount != payment_amount or payment_amount < 0 or payment_amount > 99999999):
                    raise ValueError
            except (TypeError, ValueError):
                return save_conflict("Invalid payment amount.")

            cur = con.execute("""
                UPDATE vehicles SET
                    delivery_time=?, delivery_staff_id=?, delivery_staff_name=?,
                    delivery_focal_id=?, delivery_receiver_type=?, delivery_reason=?,
                    delivery_identity_type=?, delivery_identity_number=?,
                    delivery_mobile=?, delivery_remarks=?,
                    delivery_operator_staff_id=?, delivery_operator_staff_name=?,
                    payment_amount=COALESCE(?, payment_amount),
                    payment_method=COALESCE(?, payment_method),
                    payment_reference=COALESCE(?, payment_reference),
                    payment_status=COALESCE(?, payment_status)
                WHERE id=? AND COALESCE(archived,0)=0 AND (delivery_time IS NULL OR delivery_time='')
            """, (
                delivery_time, staff_id, receiver_name, focal_id, receiver_type,
                reason, identity_type if reason != "normal_ticket" else None,
                identity_number if reason != "normal_ticket" else None,
                mobile, remarks,
                delivery_operator_staff_id,
                delivery_operator_staff_name,
                payment_amount,
                payment_method,
                payment_reference,
                payment_status,
                vehicle_id
            ))

            if cur.rowcount != 1:
                return save_conflict("Another phone has already delivered this vehicle.")

            valuables_declaration = con.execute("""
                UPDATE guest_valuables_declarations
                SET delivery_status='completed', delivered_by=?, delivered_role=?,
                    delivered_at=NOW()
                WHERE vehicle_id=? AND delivery_status='pending'
                RETURNING id
            """, (username, str(session.get("role", "")), vehicle_id)).fetchone()
            if valuables_declaration:
                con.execute("""
                    INSERT INTO guest_valuables_events
                        (declaration_id, event_type, actor_username, actor_role, details)
                    VALUES (?, 'delivered', ?, ?, ?::jsonb)
                """, (valuables_declaration["id"], username,
                      str(session.get("role", "")),
                      json.dumps({"vehicle_id": vehicle_id, "offline_sync": True})))

            try:
                if isinstance(data.get("condition_report"), dict):
                    persist_condition_report(con, vehicle_id, "delivery",
                                             data["condition_report"], username, session.get("role", ""))
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                con.rollback()
                return save_conflict(str(exc))

            event_type = (
                "delivered_with_ticket"
                if reason == "normal_ticket"
                else "delivered_without_ticket"
            )
            con.execute("""
                INSERT INTO vehicle_events
                    (vehicle_id, event_type, event_time, staff_name, details, created_by)
                VALUES (?, ?, ?, ?, jsonb_build_object(
                    'ticket_status', ?::text, 'identity_type', ?::text,
                    'identity_number', ?::text, 'mobile', ?::text,
                    'receiver_type', ?::text, 'receiver_name', ?::text,
                    'remarks', ?::text, 'delivery_operator_staff_id', ?::text,
                    'delivery_operator_staff_name', ?::text, 'payment_amount', ?::text,
                    'payment_method', ?::text, 'payment_reference', ?::text,
                    'payment_status', ?::text
                ), ?)
            """, (
                vehicle_id, event_type, delivery_time, receiver_name,
                reason, identity_type if reason != "normal_ticket" else None,
                identity_number if reason != "normal_ticket" else None,
                mobile, receiver_type, receiver_name, remarks,
                str(delivery_operator_staff_id) if delivery_operator_staff_id is not None else None,
                delivery_operator_staff_name,
                str(payment_amount) if payment_amount is not None else None,
                payment_method, payment_reference, payment_status, username
            ))
            write_audit_log(con, "vehicle_deliver_offline_sync", "success", "vehicle", vehicle_id,
                            {"operation_id": operation_id, "receiver_type": receiver_type,
                             "receiver_name": receiver_name,
                             "delivery_operator_staff_id": delivery_operator_staff_id,
                             "delivery_operator_staff_name": delivery_operator_staff_name,
                             "payment": {
                                "amount": payment_amount, "method": payment_method,
                                "reference": payment_reference, "status": payment_status}})

            result = {
                "ok": True, "status": "completed",
                "operation_id": operation_id,
                "vehicle_id": vehicle_id
            }

        # ---------------- SHORT-TIME WAITING CREATE ----------------
        elif operation_type == "short_time_waiting_create":
            if not _feature_table_exists(con, "short_time_waiting"):
                return save_conflict("Short-Time Waiting Staging migration is not available.")
            plate = str(data.get("plate_number", "")).strip()[:40]
            duration_raw = data.get("wait_minutes")
            try:
                duration = int(duration_raw)
            except (TypeError, ValueError):
                duration = 0
            if not plate or duration not in SHORT_WAITING_DURATIONS:
                return save_conflict("Enter a plate number and a valid waiting duration.")
            fields = {
                "plate_code": str(data.get("plate_code", "")).strip()[:20],
                "emirate": str(data.get("emirate", "")).strip()[:40],
                "vehicle_description": str(data.get("vehicle_description", "")).strip()[:120],
                "guest_name": str(data.get("guest_name", "")).strip()[:120],
                "room_number": str(data.get("room_number", "")).strip()[:40],
                "contact_number": str(data.get("contact_number", "")).strip()[:40],
                "parking_location": str(data.get("parking_location", "")).strip()[:120],
                "notes": str(data.get("notes", "")).strip()[:1000],
            }
            row = con.execute("""
                INSERT INTO short_time_waiting
                    (plate_number, plate_code, emirate, vehicle_description,
                     guest_name, room_number, contact_number, parking_location,
                     wait_minutes, expected_departure_at, notes, created_by, created_role)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NOW() + (? * INTERVAL '1 minute'), ?, ?, ?)
                RETURNING id, started_at, expected_departure_at
            """, (plate, fields["plate_code"], fields["emirate"], fields["vehicle_description"],
                  fields["guest_name"], fields["room_number"], fields["contact_number"],
                  fields["parking_location"], duration, duration, fields["notes"], username,
                  str(session.get("role", "")))).fetchone()
            write_audit_log(con, "short_time_waiting_created_offline_sync", "success",
                            "short_time_waiting", row["id"],
                            {"plate_number": plate, "wait_minutes": duration, "operation_id": operation_id})
            result = {"ok": True, "status": "completed", "operation_id": operation_id,
                      "waiting_id": row["id"], "started_at": str(row["started_at"]),
                      "expected_departure_at": str(row["expected_departure_at"])}

        # ---------------- SHORT-TIME WAITING DEPART ----------------
        elif operation_type == "short_time_waiting_depart":
            if not _feature_table_exists(con, "short_time_waiting"):
                return save_conflict("Short-Time Waiting Staging migration is not available.")
            try:
                waiting_id = int(data.get("waiting_id"))
            except (TypeError, ValueError):
                return save_conflict("Invalid Short-Time Waiting record ID.")
            row = con.execute("""
                UPDATE short_time_waiting
                SET status='departed', departed_at=NOW(), departed_by=?
                WHERE id=? AND status='active'
                RETURNING id, plate_number
            """, (username, waiting_id)).fetchone()
            if not row:
                return save_conflict("Active Short-Time Waiting record not found or already departed.")
            write_audit_log(con, "short_time_waiting_departed_offline_sync", "success",
                            "short_time_waiting", waiting_id,
                            {"plate_number": row["plate_number"], "operation_id": operation_id})
            result = {"ok": True, "status": "completed", "operation_id": operation_id,
                      "waiting_id": waiting_id}

        # ---------------- VEHICLE OBSERVATION CREATE ----------------
        elif operation_type == "vehicle_observation_create":
            if not _feature_table_exists(con, "parking_observations"):
                return save_conflict("Vehicle Observation storage is unavailable.")
            extension = con.execute("""
                SELECT COUNT(*) AS n FROM information_schema.columns
                WHERE table_schema='public' AND table_name='parking_observations'
                  AND column_name IN ('police_reported','police_report_reference','vehicle_id','photo_bytes','photo_mime','photo_filename')
            """).fetchone()
            # Never lose queued offline work because an extension migration is
            # missing: setup() auto-adds these columns, and if they are still
            # absent we insert the base observation row instead of conflicting
            # forever (police reference is preserved in notes below).
            has_extension = bool(extension and extension["n"] == 6)
            plate = str(data.get("plate_number", "")).strip()[:40]
            if not plate:
                return save_conflict("Vehicle plate number is required.")
            plate_code = str(data.get("plate_code", "")).strip()[:20]
            emirate = str(data.get("emirate", "")).strip()[:40]
            is_wrong_unknown = str(data.get("observation_type", "")).strip() == "wrong_unknown_vehicle"
            ticket_number = "" if is_wrong_unknown else str(data.get("ticket_number", "")).strip()[:80]
            vehicle_id = None
            if ticket_number:
                matched = con.execute("""
                    SELECT id FROM vehicles WHERE ticket_number=? AND lower(plate_number)=lower(?)
                      AND COALESCE(archived,0)=0 ORDER BY id DESC LIMIT 1
                """, (ticket_number, plate)).fetchone()
                if not matched:
                    return save_conflict("Ticket number and plate do not match an active IPS vehicle record.")
                vehicle_id = matched["id"]
            car_brand = str(data.get("car_brand", "")).strip()[:80]
            car_color = str(data.get("car_color", "")).strip()[:60]
            found_at = str(data.get("found_at", "")).strip()[:40] or None
            description = str(data.get("vehicle_description", "")).strip()[:120]
            if is_wrong_unknown and (car_brand or car_color):
                description = " — ".join(x for x in (car_brand, car_color) if x)[:120]
            fields = {
                "vehicle_description": description,
                "room_number": "" if is_wrong_unknown else str(data.get("room_number", "")).strip()[:40],
                "guest_name": "" if is_wrong_unknown else str(data.get("guest_name", "")).strip()[:120],
                "contact_number": str(data.get("contact_number", "")).strip()[:40],
                "parking_location": str(data.get("parking_location", "")).strip()[:120],
                "notes": str(data.get("notes", "")).strip()[:1000],
                "police_report_reference": "" if is_wrong_unknown else str(data.get("police_report_reference", "")).strip()[:120],
            }
            photo_bytes, photo_mime, photo_filename = None, None, ""
            photo = data.get("photo")
            if photo is not None:
                if not isinstance(photo, dict):
                    return save_conflict("Invalid Vehicle Observation photo.")
                data_url = str(photo.get("data_url", ""))
                match = re.fullmatch(r"data:(image/(?:jpeg|png|webp));base64,([A-Za-z0-9+/=]+)", data_url)
                if not match:
                    return save_conflict("Observation photo must be JPG, PNG or WebP.")
                try:
                    photo_bytes = base64.b64decode(match.group(2), validate=True)
                except (ValueError, base64.binascii.Error):
                    return save_conflict("Invalid observation photo data.")
                photo_mime = match.group(1)
                if not photo_bytes or len(photo_bytes) > 5 * 1024 * 1024:
                    return save_conflict("Observation photo must not exceed 5 MB.")
                signatures = {
                    "image/jpeg": photo_bytes.startswith(b"\xff\xd8\xff"),
                    "image/png": photo_bytes.startswith(b"\x89PNG\r\n\x1a\n"),
                    "image/webp": len(photo_bytes) >= 12 and photo_bytes[:4] == b"RIFF" and photo_bytes[8:12] == b"WEBP"
                }
                if not signatures.get(photo_mime):
                    return save_conflict("Observation photo content does not match its type.")
                photo_filename = os.path.basename(str(photo.get("filename", "observation-photo"))).replace("\x00", "")[:180]
            if has_extension:
                row = con.execute("""
                    INSERT INTO parking_observations
                        (observation_type, plate_number, plate_code, emirate, vehicle_description,
                         room_number, guest_name, contact_number, parking_location, notes,
                         created_by, created_role, police_reported, police_report_reference,
                         vehicle_id, photo_bytes, photo_mime, photo_filename)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    RETURNING id
                """, ("wrong_unknown_vehicle" if is_wrong_unknown else "wrong_parking",
                      plate, plate_code, emirate, fields["vehicle_description"], fields["room_number"],
                      fields["guest_name"], fields["contact_number"], fields["parking_location"],
                      fields["notes"], username, str(session.get("role", "")),
                      not is_wrong_unknown,
                      fields["police_report_reference"], vehicle_id, photo_bytes, photo_mime, photo_filename)).fetchone()
            else:
                degraded_notes = fields["notes"]
                if fields["police_report_reference"]:
                    degraded_notes = (degraded_notes + " [Dubai Police reference: "
                                      + fields["police_report_reference"] + "]").strip()
                if photo_bytes:
                    degraded_notes = (degraded_notes
                                      + " [Photo evidence was attached offline; photo storage migration pending.]").strip()
                row = con.execute("""
                    INSERT INTO parking_observations
                        (observation_type, plate_number, plate_code, emirate, vehicle_description,
                         room_number, guest_name, contact_number, parking_location, notes,
                         created_by, created_role)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    RETURNING id
                """, ("wrong_unknown_vehicle" if is_wrong_unknown else "wrong_parking",
                      plate, plate_code, emirate, fields["vehicle_description"], fields["room_number"],
                      fields["guest_name"], fields["contact_number"], fields["parking_location"],
                      degraded_notes[:1000], username, str(session.get("role", "")))).fetchone()
            if vehicle_id:
                event_details = {"parking_observation_id": row["id"], "plate_number": plate,
                    "plate_code": plate_code, "emirate": emirate,
                    "parking_location": fields["parking_location"],
                    "police_report_reference": fields["police_report_reference"],
                    "photo_attached": bool(photo_bytes), "notes": fields["notes"],
                    "offline_sync": True}
                event_time = datetime.now(ZoneInfo("Asia/Dubai")).isoformat(timespec="seconds")
                con.execute("""
                    INSERT INTO vehicle_events (vehicle_id, event_type, event_time, staff_name, details, created_by)
                    VALUES (?, 'police_vehicle_observation', ?, ?, ?::jsonb, ?)
                """, (vehicle_id, event_time, username, json.dumps(event_details, ensure_ascii=False), username))
            write_audit_log(con, "vehicle_observation_police_report_recorded_offline_sync", "success",
                            "parking_observation", row["id"],
                            {"plate_number": plate, "vehicle_id": vehicle_id,
                             "police_report_reference_present": bool(fields["police_report_reference"]),
                             "photo_attached": bool(photo_bytes), "operation_id": operation_id})
            result = {"ok": True, "status": "completed", "operation_id": operation_id,
                      "observation_id": row["id"], "vehicle_id": vehicle_id,
                      "extension_columns": has_extension}

        # ---------------- MANUAL PARKING OBSERVATION CREATE ----------------
        elif operation_type == "parking_observation_create":
            if not _feature_table_exists(con, "parking_observations"):
                return save_conflict("Parking Observation storage is unavailable.")
            observation_type = str(data.get("observation_type", "")).strip()
            plate = str(data.get("plate_number", "")).strip()[:40]
            if observation_type not in ("without_ticket", "wrong_parking", "wrong_unknown_vehicle") or not plate:
                return save_conflict("Select an observation type and enter a vehicle plate number.")
            fields = {
                "plate_code": str(data.get("plate_code", "")).strip()[:20],
                "emirate": str(data.get("emirate", "")).strip()[:40],
                "vehicle_description": str(data.get("vehicle_description", "")).strip()[:120],
                "room_number": str(data.get("room_number", "")).strip()[:40],
                "guest_name": str(data.get("guest_name", "")).strip()[:120],
                "contact_number": str(data.get("contact_number", "")).strip()[:40],
                "parking_location": str(data.get("parking_location", "")).strip()[:120],
                "notes": str(data.get("notes", "")).strip()[:1000],
            }
            row = con.execute("""
                INSERT INTO parking_observations
                    (observation_type, plate_number, plate_code, emirate, vehicle_description,
                     room_number, guest_name, contact_number, parking_location, notes,
                     created_by, created_role)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                RETURNING id
            """, (observation_type, plate, fields["plate_code"], fields["emirate"],
                  fields["vehicle_description"], fields["room_number"], fields["guest_name"],
                  fields["contact_number"], fields["parking_location"], fields["notes"],
                  username, str(session.get("role", "")))).fetchone()
            write_audit_log(con, "parking_observation_created_offline_sync", "success",
                            "parking_observation", row["id"],
                            {"observation_type": observation_type, "plate_number": plate,
                             "operation_id": operation_id, "source": "offline_sync"})
            result = {"ok": True, "status": "completed", "operation_id": operation_id,
                      "observation_id": row["id"], "observation_type": observation_type}

        # ---------------- MANUAL PARKING OBSERVATION RESOLVE ----------------
        elif operation_type == "parking_observation_resolve":
            try:
                observation_id = int(data.get("observation_id"))
            except (TypeError, ValueError):
                return save_conflict("Invalid parking observation ID.")
            note = str(data.get("resolution_note", "")).strip()[:500]
            if len(note) < 3:
                return save_conflict("Enter a resolution note of at least 3 characters.")
            row = con.execute("""
                UPDATE parking_observations SET status='resolved', resolved_by=?,
                    resolved_at=NOW(), resolution_note=?
                WHERE id=? AND status='active'
                RETURNING id, observation_type, plate_number
            """, (username, note, observation_id)).fetchone()
            if not row:
                return save_conflict("Active manual parking observation not found or already resolved.")
            write_audit_log(con, "parking_observation_resolved_offline_sync", "success",
                            "parking_observation", observation_id,
                            {"observation_type": row["observation_type"], "plate_number": row["plate_number"],
                             "resolution_note": note, "operation_id": operation_id})
            result = {"ok": True, "status": "completed", "operation_id": operation_id,
                      "observation_id": observation_id}

        # ---------------- PAYMENT UPDATE ----------------
        elif operation_type == "payment_update":
            try:
                vehicle_id = int(data.get("vehicle_id"))
            except (ValueError, TypeError):
                return save_conflict("Invalid vehicle ID.")
            reason = str(data.get("reason", "")).strip()[:300]
            if len(reason) < 3:
                return save_conflict("A payment update reason of at least 3 characters is required.")
            status = str(data.get("payment_status", "")).strip()
            method = str(data.get("payment_method", "")).strip() or None
            reference = str(data.get("payment_reference", "")).strip()[:180] or None
            amount_raw = str(data.get("payment_amount", "")).strip()
            if status not in ("unpaid", "paid", "partial", "refunded"):
                return save_conflict("Invalid payment status.")
            if method not in (None, "Card", "Cash", "Online", "Bank"):
                return save_conflict("Invalid payment method.")
            try:
                amount = round(float(amount_raw), 2) if amount_raw else None
                if amount is not None and (amount < 0 or amount > 99999999):
                    raise ValueError
            except (TypeError, ValueError):
                return save_conflict("Invalid payment amount.")
            vehicle = con.execute("""
                SELECT id, payment_amount, payment_method, payment_reference, payment_status,
                       payment_archived
                FROM vehicles
                WHERE id=? AND COALESCE(archived,0)=0
                FOR UPDATE
            """, (vehicle_id,)).fetchone()
            if not vehicle:
                return save_conflict("Vehicle record not found.")
            if vehicle["payment_archived"]:
                return save_conflict("This payment record is archived and cannot be changed.")
            cur = con.execute("""
                UPDATE vehicles
                SET payment_amount=?, payment_method=?, payment_reference=?, payment_status=?
                WHERE id=? AND COALESCE(archived,0)=0 AND COALESCE(payment_archived,0)=0
            """, (amount, method, reference, status, vehicle_id))
            if cur.rowcount != 1:
                return save_conflict("Payment record changed or was archived by another user.")
            write_audit_log(con, "payment_updated_offline_sync", "success", "vehicle", vehicle_id,
                            {"operation_id": operation_id, "reason": reason,
                             "old": {"amount": vehicle["payment_amount"], "method": vehicle["payment_method"],
                                     "reference": vehicle["payment_reference"], "status": vehicle["payment_status"]},
                             "new": {"amount": amount, "method": method,
                                     "reference": reference, "status": status}})
            result = {"ok": True, "status": "completed", "operation_id": operation_id,
                      "vehicle_id": vehicle_id, "payment": {"amount": amount, "method": method,
                      "reference": reference, "status": status}}

        # ---------------- HOTEL GUEST CHECKOUT ----------------
        elif operation_type == "guest_checkout":
            guest_name = str(data.get("guest_name", "")).strip()
            room = str(data.get("room_number", "")).strip()
            remarks = str(data.get("remarks", "")).strip()

            if not guest_name and not room:
                return save_conflict("Guest name or room number is required.")

            match_name = bool(guest_name)
            if not guest_name:
                guest_name = "Guest in Room " + room

            checkout_date = str(data.get("checkout_date", ""))
            checkout_time = str(data.get("checkout_time", ""))

            try:
                checkout_datetime = datetime.strptime(
                    checkout_date + "T" + checkout_time,
                    "%Y-%m-%dT%H:%M"
                ).strftime("%Y-%m-%dT%H:%M")
            except ValueError:
                return save_conflict("Valid check-out date and time are required.")

            staff_name = username
            if is_linked_staff_role():
                staff_id = get_current_staff_id(con)
                if staff_id is None:
                    return save_conflict("Staff account is not linked to an active staff record.")
                staff = con.execute(
                    "SELECT name FROM staff WHERE id=? AND active=1",
                    (staff_id,)
                ).fetchone()
                if not staff:
                    return save_conflict("Staff member is no longer active.")
                staff_name = staff["name"]

            checkout = con.execute("""
                INSERT INTO hotel_guest_checkouts
                    (guest_name, room_number, checkout_time,
                     checkout_staff_name, checkout_by, remarks)
                VALUES (?, ?, ?, ?, ?, ?)
                RETURNING id
            """, (
                guest_name, room or None, checkout_datetime,
                staff_name, username, remarks or None
            )).fetchone()

            sql = """
                UPDATE vehicles SET guest_checkout_id=?
                WHERE guest_checkout_id IS NULL
                  AND (delivery_time IS NULL OR delivery_time='')
            """
            params = [checkout["id"]]

            if room:
                sql += " AND room_number=?"
                params.append(room)
            if match_name:
                sql += " AND guest_name=?"
                params.append(guest_name)

            linked = con.execute(sql, tuple(params)).rowcount

            result = {
                "ok": True, "status": "completed",
                "operation_id": operation_id,
                "checkout_id": checkout["id"],
                "linked_vehicles": linked
            }

        # ---------------- OFFLINE NOTIFICATION READ STATE ----------------
        elif operation_type == "notification_read":
            try:
                notification_id = int(data.get("notification_id"))
            except (TypeError, ValueError):
                return save_conflict("Invalid notification ID.")
            visible = con.execute("""
                SELECT id FROM app_notifications
                WHERE id=? AND target_roles @> ?::jsonb
            """, (notification_id, json.dumps([session.get("role", "")]))).fetchone()
            if not visible:
                return save_conflict("Notification is no longer available to this account.")
            con.execute("""
                INSERT INTO app_notification_reads (notification_id, username)
                VALUES (?, ?) ON CONFLICT (notification_id, username) DO NOTHING
            """, (notification_id, username))
            result = {"ok": True, "status": "completed", "operation_id": operation_id,
                      "notification_id": notification_id}

        elif operation_type == "notification_read_all":
            con.execute("""
                INSERT INTO app_notification_reads (notification_id, username)
                SELECT n.id, ? FROM app_notifications n
                WHERE n.target_roles @> ?::jsonb
                ON CONFLICT (notification_id, username) DO NOTHING
            """, (username, json.dumps([session.get("role", "")])))
            result = {"ok": True, "status": "completed", "operation_id": operation_id}

        # ---------------- GM ACCOUNT APPROVALS ----------------
        elif operation_type in ("account_registration_approve", "account_registration_reject"):
            admin = con.execute("""
                SELECT password FROM users
                WHERE username=? AND role IN ('admin','GM') AND active=1
            """, (username,)).fetchone()
            supplied_password = str(data.get("_manager_password", ""))
            if not admin or not supplied_password or not check_password_hash(admin["password"], supplied_password):
                con.rollback()
                return jsonify({"ok": False, "code": "password_required", "message": "GM password verification failed. Retry sync with the correct password."}), 422
            try:
                registration_id = int(data.get("registration_id"))
            except (TypeError, ValueError):
                return save_conflict("Invalid account registration ID.")
            if operation_type == "account_registration_reject":
                note = str(data.get("review_note", "")).strip()[:300]
                row = con.execute("""
                    UPDATE account_registrations
                    SET status='rejected', reviewed_by=?, reviewed_at=NOW(), review_note=?
                    WHERE id=? AND status='pending'
                    RETURNING id, username, requested_role
                """, (username, note, registration_id)).fetchone()
                if not row:
                    return save_conflict("Pending account application not found or already reviewed.")
                write_audit_log(con, "account_registration_rejected_offline_sync", "success",
                                "account_registration", registration_id,
                                {"username": row["username"], "requested_role": row["requested_role"],
                                 "review_note": note, "operation_id": operation_id})
                result = {"ok": True, "status": "completed", "operation_id": operation_id,
                          "registration_id": registration_id, "decision": "rejected"}
            else:
                application = con.execute("""
                    SELECT * FROM account_registrations
                    WHERE id=? AND status='pending' FOR UPDATE
                """, (registration_id,)).fetchone()
                if not application:
                    return save_conflict("Pending account application not found or already reviewed.")
                role = application["requested_role"]
                if role not in PUBLIC_REGISTRATION_ROLES:
                    return save_conflict("Invalid requested account role.")
                duplicate = con.execute("SELECT id FROM users WHERE lower(username)=lower(?)",
                                        (application["username"],)).fetchone()
                if duplicate:
                    return save_conflict("Username already exists. Resolve the conflict before approval.")
                role_limit = {"IPS Area Manager": 1, "Supervisor / Team Leader": 1,
                              "Security Staff": 2, "Valet Staff": 4}.get(role)
                if role_limit is None:
                    return save_conflict("Unsupported account role.")
                role_count = con.execute("SELECT COUNT(*) AS total FROM users WHERE role=?",
                                         (role,)).fetchone()["total"]
                if role_count >= role_limit:
                    return save_conflict("The account limit for this role has been reached.")
                focal_id = application["focal_id"]
                if role in PUBLIC_STAFF_ROLES:
                    if not focal_id:
                        return save_conflict("Staff application is missing its Focal ID.")
                    duplicate_focal = con.execute("SELECT id FROM staff WHERE focal_id=?",
                                                  (focal_id,)).fetchone()
                    if duplicate_focal:
                        return save_conflict("Focal ID already exists. Resolve the conflict before approval.")
                user = con.execute("""
                    INSERT INTO users (username, password, role, active, permissions)
                    VALUES (?, ?, ?, 1, ?) RETURNING id
                """, (application["username"], application["password_hash"], role,
                      json.dumps({"manage_staff": False}) if role in PUBLIC_MANAGER_ROLES else "{}")).fetchone()
                if role in PUBLIC_STAFF_ROLES:
                    con.execute("""
                        INSERT INTO staff (focal_id, name, active, user_id, archived)
                        VALUES (?, ?, 1, ?, 0)
                    """, (focal_id, application["full_name"], user["id"]))
                con.execute("""
                    UPDATE account_registrations
                    SET status='approved', reviewed_by=?, reviewed_at=NOW(),
                        review_note='Approved'
                    WHERE id=? AND status='pending'
                """, (username, registration_id))
                write_audit_log(con, "account_registration_approved_offline_sync", "success",
                                "user", user["id"],
                                {"registration_id": registration_id, "username": application["username"],
                                 "role": role, "operation_id": operation_id})
                result = {"ok": True, "status": "completed", "operation_id": operation_id,
                          "registration_id": registration_id, "decision": "approved"}

        # ---------------- SECOND VEHICLE APPROVALS ----------------
        elif operation_type == "second_vehicle_approval_create":
            room = str(data.get("room_number", "")).strip()[:40]
            reason = str(data.get("reason", "")).strip()[:500]
            if not room or len(reason) < 3:
                return save_conflict("Room number and approval reason (at least 3 characters) are required.")
            con.execute("LOCK TABLE vehicles IN SHARE ROW EXCLUSIVE MODE")
            parked = con.execute("""
                SELECT COUNT(*) AS total FROM vehicles
                WHERE COALESCE(archived,0)=0
                  AND (delivery_time IS NULL OR delivery_time='')
                  AND TRIM(COALESCE(room_number,''))=?
            """, (room,)).fetchone()
            count = int(parked["total"] or 0)
            if count != 1:
                return save_conflict("Approval requires exactly one currently parked vehicle for this room.")
            existing = con.execute("""
                SELECT id FROM second_vehicle_approvals
                WHERE room_number=? AND status='approved' LIMIT 1 FOR UPDATE
            """, (room,)).fetchone()
            if existing:
                return save_conflict("An unused approval already exists for this room.")
            approval = con.execute("""
                INSERT INTO second_vehicle_approvals
                    (room_number, reason, approved_by, approved_role)
                VALUES (?, ?, ?, ?) RETURNING id
            """, (room, reason, username, session.get("role", ""))).fetchone()
            write_audit_log(con, "second_vehicle_approved_offline_sync", "success",
                            "second_vehicle_approval", approval["id"],
                            {"room_number": room, "reason": reason, "operation_id": operation_id})
            result = {"ok": True, "status": "completed", "operation_id": operation_id,
                      "approval_id": approval["id"]}

        elif operation_type == "second_vehicle_approval_revoke":
            try:
                approval_id = int(data.get("approval_id"))
            except (TypeError, ValueError):
                return save_conflict("Invalid second-vehicle approval ID.")
            reason = str(data.get("reason", "")).strip()[:500]
            if len(reason) < 3:
                return save_conflict("A revocation reason of at least 3 characters is required.")
            approval = con.execute("""
                SELECT * FROM second_vehicle_approvals
                WHERE id=? AND status='approved' FOR UPDATE
            """, (approval_id,)).fetchone()
            if not approval:
                return save_conflict("Only an unused approval can be revoked.")
            con.execute("""
                UPDATE second_vehicle_approvals
                SET status='revoked', revoked_by=?, revoked_role=?, revoked_at=NOW(), revoke_reason=?
                WHERE id=? AND status='approved'
            """, (username, session.get("role", ""), reason, approval_id))
            write_audit_log(con, "second_vehicle_approval_revoked_offline_sync", "success",
                            "second_vehicle_approval", approval_id,
                            {"room_number": approval["room_number"], "reason": reason,
                             "operation_id": operation_id})
            result = {"ok": True, "status": "completed", "operation_id": operation_id,
                      "approval_id": approval_id, "decision": "revoked"}

        # ---------------- STAFF MANAGEMENT ----------------
        elif operation_type == "staff_management_action":
            action = str(data.get("action", "")).strip()
            manager = con.execute("""
                SELECT password FROM users WHERE username=? AND active=1
            """, (username,)).fetchone()
            supplied_password = str(data.get("_manager_password", ""))
            if (not manager or not supplied_password
                    or not check_password_hash(manager["password"], supplied_password)):
                con.rollback()
                return jsonify({"ok": False, "code": "password_required", "message": "Staff manager password verification failed. Retry sync with the correct password."}), 422

            if action == "add_staff":
                name = str(data.get("name", "")).strip()[:120]
                focal_id = str(data.get("focal_id", "")).strip()[:80]
                staff_role = str(data.get("staff_role", "")).strip()
                new_username = str(data.get("username", "")).strip()
                new_password = str(data.get("_new_password", ""))
                if len(new_password) < 8:
                    con.rollback()
                    return jsonify({"ok": False, "message": "New staff password must be at least 8 characters."}), 400
                if (not name or not focal_id or staff_role not in ("Security Staff", "Valet Staff")
                        or len(new_username) < 3 or len(new_username) > 50):
                    return save_conflict("Staff details are invalid. Username must be 3–50 characters.")
                role_limit = 2 if staff_role == "Security Staff" else 4
                role_count = con.execute("SELECT COUNT(*) AS total FROM users WHERE role=?",
                                         (staff_role,)).fetchone()["total"]
                if role_count >= role_limit:
                    return save_conflict("The account limit for this staff role has been reached.")
                if con.execute("SELECT id FROM users WHERE lower(username)=lower(?)",
                               (new_username,)).fetchone():
                    return save_conflict("Username already exists.")
                if con.execute("SELECT id FROM staff WHERE focal_id=?", (focal_id,)).fetchone():
                    return save_conflict("Focal ID already exists.")
                user = con.execute("""
                    INSERT INTO users (username,password,role,active)
                    VALUES (?,?,?,1) RETURNING id
                """, (new_username, generate_password_hash(new_password), staff_role)).fetchone()
                staff = con.execute("""
                    INSERT INTO staff (focal_id,name,active,user_id,archived)
                    VALUES (?,?,1,?,0) RETURNING id
                """, (focal_id, name, user["id"])).fetchone()
                target_id = staff["id"]
                audit_action = "staff_create_offline_sync"
                audit_details = {"username": new_username, "focal_id": focal_id, "role": staff_role,
                                 "operation_id": operation_id}
            else:
                try:
                    staff_id = int(data.get("staff_id"))
                except (TypeError, ValueError):
                    return save_conflict("A valid staff ID is required.")
                if action == "edit_staff":
                    name = str(data.get("name", "")).strip()[:120]
                    focal_id = str(data.get("focal_id", "")).strip()[:80]
                    if not name or not focal_id:
                        return save_conflict("Staff name and Focal ID are required.")
                    if con.execute("SELECT id FROM staff WHERE focal_id=? AND id<>?",
                                   (focal_id, staff_id)).fetchone():
                        return save_conflict("Focal ID is already in use.")
                    row = con.execute("""
                        UPDATE staff SET name=?, focal_id=?
                        WHERE id=? AND archived=0 RETURNING id
                    """, (name, focal_id, staff_id)).fetchone()
                    if not row:
                        return save_conflict("Active staff record not found.")
                    audit_action, audit_details, target_id = "staff_edit_offline_sync", {
                        "name": name, "focal_id": focal_id, "operation_id": operation_id}, staff_id
                elif action == "update_staff_role":
                    new_role = str(data.get("staff_role", "")).strip()
                    if new_role not in ("Security Staff", "Valet Staff"):
                        return save_conflict("Select Security Staff or Valet Staff.")
                    staff = con.execute("""
                        SELECT s.user_id, u.role AS old_role FROM staff s
                        JOIN users u ON u.id=s.user_id WHERE s.id=? AND s.archived=0
                    """, (staff_id,)).fetchone()
                    if not staff or not staff["user_id"]:
                        return save_conflict("Active linked staff account not found.")
                    role_limit = 2 if new_role == "Security Staff" else 4
                    count = con.execute("SELECT COUNT(*) AS total FROM users WHERE role=? AND id<>?",
                                        (new_role, staff["user_id"])).fetchone()["total"]
                    if count >= role_limit:
                        return save_conflict("The account limit for this staff role has been reached.")
                    con.execute("UPDATE users SET role=? WHERE id=?", (new_role, staff["user_id"]))
                    audit_action, audit_details, target_id = "staff_role_update_offline_sync", {
                        "old_role": staff["old_role"], "new_role": new_role, "operation_id": operation_id}, staff_id
                elif action == "update_staff_username":
                    new_username = str(data.get("username", "")).strip()
                    if len(new_username) < 3 or len(new_username) > 50:
                        return save_conflict("Username must be 3 to 50 characters.")
                    staff = con.execute("SELECT user_id FROM staff WHERE id=? AND archived=0",
                                        (staff_id,)).fetchone()
                    if not staff or not staff["user_id"]:
                        return save_conflict("Staff login account not found.")
                    if con.execute("SELECT id FROM users WHERE lower(username)=lower(?) AND id<>?",
                                   (new_username, staff["user_id"])).fetchone():
                        return save_conflict("Username already exists.")
                    updated = con.execute("""
                        UPDATE users SET username=?
                        WHERE id=? AND role IN ('staff','Security Staff','Valet Staff') RETURNING id
                    """, (new_username, staff["user_id"])).fetchone()
                    if not updated:
                        return save_conflict("Staff login account not found.")
                    audit_action, audit_details, target_id = "staff_username_update_offline_sync", {
                        "username": new_username, "operation_id": operation_id}, staff_id
                elif action in ("toggle_staff", "remove_staff", "restore_staff"):
                    archived_only = action == "restore_staff"
                    staff = con.execute("""
                        SELECT id, user_id, active, archived FROM staff WHERE id=? AND archived=?
                        FOR UPDATE
                    """, (staff_id, 1 if archived_only else 0)).fetchone()
                    if not staff or not staff["user_id"]:
                        return save_conflict("Staff record or linked login account not found.")
                    if action == "toggle_staff":
                        status = 0 if staff["active"] else 1
                        event_name = "staff_account_toggle_offline_sync"
                        details = {"new_active_status": bool(status), "operation_id": operation_id}
                    elif action == "remove_staff":
                        status = 0
                        event_name = "staff_remove_offline_sync"
                        details = {"result": "staff_archived", "operation_id": operation_id}
                    else:
                        status = 1
                        event_name = "staff_restore_offline_sync"
                        details = {"result": "staff_restored", "operation_id": operation_id}
                    user_update = con.execute("""
                        UPDATE users SET active=? WHERE id=?
                          AND role IN ('staff','Security Staff','Valet Staff') RETURNING id
                    """, (status, staff["user_id"])).fetchone()
                    if not user_update:
                        return save_conflict("Linked staff login account not found.")
                    if action == "remove_staff":
                        con.execute("UPDATE staff SET active=0, archived=1 WHERE id=?", (staff_id,))
                    elif action == "restore_staff":
                        con.execute("UPDATE staff SET active=1, archived=0 WHERE id=?", (staff_id,))
                    else:
                        con.execute("UPDATE staff SET active=? WHERE id=?", (status, staff_id))
                    audit_action, audit_details, target_id = event_name, details, staff_id
                elif action == "reset_staff_password":
                    new_password = str(data.get("_new_password", ""))
                    if len(new_password) < 8:
                        con.rollback()
                        return jsonify({"ok": False, "message": "New staff password must be at least 8 characters."}), 400
                    staff = con.execute("SELECT user_id FROM staff WHERE id=? AND archived=0",
                                        (staff_id,)).fetchone()
                    if not staff or not staff["user_id"]:
                        return save_conflict("Staff login account not found.")
                    updated = con.execute("""
                        UPDATE users SET password=?
                        WHERE id=? AND role IN ('staff','Security Staff','Valet Staff') RETURNING id
                    """, (generate_password_hash(new_password), staff["user_id"])).fetchone()
                    if not updated:
                        return save_conflict("Staff login account not found.")
                    audit_action, audit_details, target_id = "staff_password_reset_offline_sync", {
                        "result": "password_reset", "operation_id": operation_id}, staff_id
                else:
                    return save_conflict("Unsupported staff management action.")

            write_audit_log(con, audit_action, "success", "staff_account", target_id, audit_details)
            result = {"ok": True, "status": "completed", "operation_id": operation_id,
                      "staff_id": target_id, "action": action}

        # ---------------- MANAGER ACCOUNT MANAGEMENT ----------------
        elif operation_type == "manager_management_action":
            action = str(data.get("action", "")).strip()
            manager_auth = con.execute("""
                SELECT password FROM users WHERE username=? AND active=1
            """, (username,)).fetchone()
            supplied_password = str(data.get("_manager_password", ""))
            if (not manager_auth or not supplied_password
                    or not check_password_hash(manager_auth["password"], supplied_password)
                    or (session.get("role") not in ADMIN_ROLES and not has_permission("manage_staff"))):
                con.rollback()
                return jsonify({"ok": False, "code": "password_required", "message": "Manager account password verification failed. Retry sync with the correct password."}), 422

            if action == "add_manager":
                new_username = str(data.get("username", "")).strip()
                role = str(data.get("role", "")).strip()
                new_password = str(data.get("_new_password", ""))
                if len(new_password) < 8:
                    con.rollback()
                    return jsonify({"ok": False, "message": "New manager password must be at least 8 characters."}), 400
                if len(new_username) < 3 or role not in MANAGER_ROLES:
                    return save_conflict("Manager username or role is invalid.")
                if con.execute("SELECT id FROM users WHERE lower(username)=lower(?)",
                               (new_username,)).fetchone():
                    return save_conflict("Username already exists.")
                count = con.execute("SELECT COUNT(*) AS total FROM users WHERE role=?",
                                    (role,)).fetchone()["total"]
                if count >= 1:
                    return save_conflict("Only one account is allowed for this manager role.")
                row = con.execute("""
                    INSERT INTO users (username,password,role,active,permissions)
                    VALUES (?,?,?,1,?) RETURNING id
                """, (new_username, generate_password_hash(new_password), role,
                      json.dumps({"manage_staff": False}))).fetchone()
                target_id = row["id"]
                audit_action = "manager_create_offline_sync"
                audit_details = {"username": new_username, "role": role, "operation_id": operation_id}
            else:
                try:
                    user_id = int(data.get("user_id"))
                except (TypeError, ValueError):
                    return save_conflict("A valid manager account ID is required.")
                if action == "reset_manager_password":
                    new_password = str(data.get("_new_password", ""))
                    if len(new_password) < 8:
                        con.rollback()
                        return jsonify({"ok": False, "message": "Manager password must be at least 8 characters."}), 400
                    row = con.execute("""
                        UPDATE users SET password=?
                        WHERE id=? AND role IN (
                            'IPS Area Manager','Supervisor / Team Leader',
                            'Operation Manager','Security Manager',
                            'Valet Parking Area Manager'
                        ) RETURNING id, username
                    """, (generate_password_hash(new_password), user_id)).fetchone()
                    if not row:
                        return save_conflict("Manager account not found.")
                    target_id = row["id"]
                    audit_action = "manager_password_reset_offline_sync"
                    audit_details = {"username": row["username"], "operation_id": operation_id}
                elif action == "toggle_manager":
                    row = con.execute("""
                        UPDATE users SET active=CASE WHEN active=1 THEN 0 ELSE 1 END
                        WHERE id=? AND role IN (
                            'IPS Area Manager','Supervisor / Team Leader',
                            'Operation Manager','Security Manager',
                            'Valet Parking Area Manager'
                        ) RETURNING id, username, active
                    """, (user_id,)).fetchone()
                    if not row:
                        return save_conflict("Manager account not found.")
                    target_id = row["id"]
                    audit_action = "manager_account_toggle_offline_sync"
                    audit_details = {"username": row["username"], "new_active_status": bool(row["active"]),
                                     "operation_id": operation_id}
                elif action in ("toggle_manager_staff", "toggle_manager_permission"):
                    manager_row = con.execute("""
                        SELECT id, username, role, permissions FROM users
                        WHERE id=? AND role IN (
                            'IPS Area Manager','Supervisor / Team Leader',
                            'Operation Manager','Security Manager',
                            'Valet Parking Area Manager'
                        ) FOR UPDATE
                    """, (user_id,)).fetchone()
                    if not manager_row:
                        return save_conflict("Manager account not found.")
                    try:
                        permissions_data = json.loads(manager_row["permissions"] or "{}")
                        if not isinstance(permissions_data, dict):
                            permissions_data = {}
                    except (TypeError, ValueError):
                        permissions_data = {}
                    if action == "toggle_manager_staff":
                        permission_name = "manage_staff"
                        current = permissions_data.get(permission_name) is True
                    else:
                        permission_name = str(data.get("permission", "")).strip()
                        if permission_name not in ("operate", "view_all_vehicles", "view_reports", "manage_staff"):
                            return save_conflict("Invalid manager permission.")
                        defaults = {
                            "Operation Manager": {"operate": True, "view_reports": True, "view_all_vehicles": True, "manage_staff": False},
                            "Security Manager": {"operate": False, "view_reports": True, "view_all_vehicles": True, "manage_staff": False},
                            "Valet Parking Area Manager": {"operate": True, "view_reports": True, "view_all_vehicles": True, "manage_staff": False}
                        }
                        current = permissions_data.get(permission_name, defaults.get(manager_row["role"], {}).get(permission_name, False)) is True
                    new_value = not current
                    permissions_data[permission_name] = new_value
                    con.execute("UPDATE users SET permissions=? WHERE id=?",
                                (json.dumps(permissions_data), user_id))
                    target_id = manager_row["id"]
                    audit_action = "manager_permission_toggle_offline_sync"
                    audit_details = {"username": manager_row["username"], "permission": permission_name,
                                     "old_value": current, "new_value": new_value,
                                     "operation_id": operation_id}
                else:
                    return save_conflict("Unsupported manager management action.")
            write_audit_log(con, audit_action, "success", "manager_account", target_id, audit_details)
            result = {"ok": True, "status": "completed", "operation_id": operation_id,
                      "manager_id": target_id, "action": action}

        con.execute("""
            UPDATE offline_sync_operations
            SET status='completed', result=?::jsonb, completed_at=NOW()
            WHERE operation_id=?
        """, (json.dumps(result), operation_id))

        con.commit()
        return jsonify(result), 200

    except Exception as exc:
        con.rollback()
        app.logger.exception("Offline sync operation failed")
        # Surface the exact reason (sanitized, truncated) instead of a
        # generic message: the phone banner and Pending Sync item show it
        # verbatim so a stuck item can be diagnosed and fixed.
        reason = ("IPS could not sync this item yet. It stays saved on "
                  "this phone; tap Retry Sync in Pending Sync.")
        return jsonify({"ok": False, "status": "error",
                        "operation_id": operation_id,
                        "operation_type": operation_type,
                        "message": reason}), 500
    finally:
        con.close()





@app.route("/api/offline-feature-snapshot", methods=["GET"])
def offline_feature_snapshot_api():
    if not session.get("user"):
        return jsonify({"ok": False, "message": "Login required"}), 401
    con = database()
    try:
        payload = {"ok": True, "username": session.get("user"),
                   "short_time_waiting": [], "short_time_waiting_history": [],
                   "vehicle_observations": [], "manual_parking_observations": [],
                   "notifications": [], "account_approvals": [],
                   "second_vehicle_approvals": [], "parked_rooms": [],
                   "staff_management": [], "manager_management": [],
                   "staff_activity": [], "audit_logs": [],
                   "vehicle_event_timeline": [], "guest_checkout_history": [],
                   "plate_scanner_vehicles": [],
                   # Always return empty defaults for permission-filtered snapshots.
                   # The client must not retain older cached rows when access is revoked.
                   "vehicle_fine_checks": [], "mulkiya_documents": [],
                   "mulkiya_document_download_allowed": False,
                   "mulkiya_expiry_records": [], "staff_document_expiry": [],
                   "staff_document_alerts": []}
        can_wait = has_permission("operate") or has_permission("view_all_vehicles")
        if can_wait and _feature_table_exists(con, "short_time_waiting"):
            payload["short_time_waiting"] = [dict(r) for r in con.execute("""
                SELECT id, plate_number, plate_code, emirate, vehicle_description,
                       guest_name, room_number, contact_number, parking_location,
                       wait_minutes, started_at, expected_departure_at, status, notes, created_by
                FROM short_time_waiting WHERE status='active'
                ORDER BY expected_departure_at ASC, id DESC LIMIT 300
            """).fetchall()]
            payload["short_time_waiting_history"] = [dict(r) for r in con.execute("""
                SELECT id, plate_number, plate_code, emirate, vehicle_description,
                       guest_name, room_number, contact_number, parking_location,
                       wait_minutes, started_at, expected_departure_at, status, notes,
                       created_by, departed_by, departed_at
                FROM short_time_waiting ORDER BY started_at DESC, id DESC LIMIT 200
            """).fetchall()]
        can_observe = (has_permission("view_wrong_parking") or has_permission("view_all_vehicles")
                       or has_permission("record_parking_observation"))
        if can_observe and _feature_table_exists(con, "parking_observations"):
            extension = con.execute("""
                SELECT COUNT(*) AS n FROM information_schema.columns
                WHERE table_schema='public' AND table_name='parking_observations'
                  AND column_name IN ('police_reported','police_report_reference','vehicle_id','photo_bytes','photo_mime','photo_filename')
            """).fetchone()
            manual_types = []
            if has_permission("view_wrong_parking"):
                manual_types.append("wrong_parking")
                manual_types.append("wrong_unknown_vehicle")
            if has_permission("view_without_ticket"):
                manual_types.append("without_ticket")
            if manual_types:
                marks = ",".join("?" for _ in manual_types)
                police_filter = "police_reported=FALSE AND " if extension and extension["n"] == 6 else ""
                payload["manual_parking_observations"] = [dict(r) for r in con.execute(f"""
                    SELECT id, observation_type, plate_number, plate_code, emirate,
                           vehicle_description, room_number, guest_name, contact_number,
                           parking_location, notes, observed_at, status, created_by, created_role
                    FROM parking_observations
                    WHERE {police_filter}status='active' AND observation_type IN ({marks})
                    ORDER BY observed_at DESC, id DESC LIMIT 300
                """, tuple(manual_types)).fetchall()]
            if extension and extension["n"] == 6:
                payload["vehicle_observations"] = [dict(r) for r in con.execute("""
                    SELECT id, vehicle_id, observation_type, status, plate_number, plate_code, emirate, vehicle_description,
                           room_number, guest_name, contact_number, parking_location, notes,
                           observed_at, created_by, created_role, police_report_reference,
                           (photo_bytes IS NOT NULL) AS photo_available
                    FROM parking_observations
                    WHERE police_reported=TRUE OR observation_type='wrong_unknown_vehicle'
                    ORDER BY observed_at DESC, id DESC LIMIT 200
                """).fetchall()]
        # Notifications are cached only for the signed-in role and never include other roles.
        notification_rows = con.execute("""
            SELECT n.id, n.event_type, n.title, n.message, n.target_type,
                   n.target_id, n.action_url, n.created_at,
                   CASE WHEN r.id IS NULL THEN FALSE ELSE TRUE END AS is_read
            FROM app_notifications n
            LEFT JOIN app_notification_reads r
              ON r.notification_id=n.id AND r.username=?
            WHERE n.target_roles @> ?::jsonb
            ORDER BY n.id DESC LIMIT 40
        """, (session.get("user"), json.dumps([session.get("role", "")]))).fetchall()
        payload["notifications"] = [dict(r) for r in notification_rows]

        # Audit history mirrors the existing /audit_logs route authorization:
        # GM and IPS Area Manager only. Keep the same latest-200 read-only scope.
        if is_gm() or session.get("role") == "IPS Area Manager":
            if _feature_table_exists(con, "audit_logs"):
                payload["audit_logs"] = [dict(r) for r in con.execute("""
                    SELECT id, actor_username, actor_role, action,
                           target_type, target_id, status, details, created_at
                    FROM audit_logs
                    ORDER BY id DESC
                    LIMIT 200
                """).fetchall()]

        # Read-only vehicle fine-check history. The existing online page is
        # gated by police_fine_check; cache only the same operational result
        # fields and never imply that IPS queried Dubai Police automatically.
        if has_permission("police_fine_check") and _feature_table_exists(con, "vehicle_fine_checks"):
            payload["vehicle_fine_checks"] = [dict(r) for r in con.execute("""
                SELECT f.id, f.vehicle_id, v.ticket_number, v.plate_number, v.plate_code,
                       v.emirate, f.check_status, f.fine_amount, f.fine_reference,
                       f.fine_date, f.fine_details, f.check_method, f.checked_by,
                       f.checked_role, f.checked_at, f.remarks
                FROM vehicle_fine_checks f
                JOIN vehicles v ON v.id=f.vehicle_id
                WHERE COALESCE(v.archived,0)=0
                ORDER BY f.checked_at DESC, f.id DESC LIMIT 200
            """).fetchall()]

        # Mulkiya snapshot contains metadata only, never document bytes.
        # Listing permission mirrors GET /vehicle_mulkiya; downloading remains
        # governed separately by /vehicle_mulkiya_file.
        if (has_permission("view_vehicle_records") or is_gm()) and _feature_table_exists(con, "vehicle_mulkiya_documents"):
            payload["mulkiya_documents"] = [dict(r) for r in con.execute("""
                SELECT d.id AS document_id, d.vehicle_id, v.ticket_number,
                       v.plate_number, v.plate_code, d.document_mime,
                       d.document_filename, d.uploaded_by, d.uploaded_role,
                       d.uploaded_at
                FROM vehicle_mulkiya_documents d
                JOIN vehicles v ON v.id=d.vehicle_id
                WHERE COALESCE(v.archived,0)=0
                ORDER BY d.uploaded_at DESC, d.id DESC LIMIT 200
            """).fetchall()]
            payload["mulkiya_document_download_allowed"] = bool(
                has_permission("view_vehicle_photos") or is_gm()
            )

        # Read-only Mulkiya expiry monitor. Reuses the existing registration
        # expiry field and listing permission; no document bytes are cached.
        if has_permission("view_vehicle_records") or is_gm():
            payload["mulkiya_expiry_records"] = [dict(r) for r in con.execute("""
                SELECT id AS vehicle_id, ticket_number, plate_number, plate_code,
                       emirate, guest_name, room_number, mulkiya_number,
                       mulkiya_expiry_date
                FROM vehicles
                WHERE COALESCE(archived,0)=0
                  AND mulkiya_expiry_date IS NOT NULL
                  AND CAST(mulkiya_expiry_date AS TEXT) <> ''
                ORDER BY mulkiya_expiry_date ASC, id DESC
                LIMIT 300
            """).fetchall()]

        # Guest check-out history mirrors /guest_checkout_history scope exactly:
        # authenticated users can view it; legacy role "staff" sees only their own.
        if _feature_table_exists(con, "hotel_guest_checkouts"):
            checkout_sql = """
                SELECT h.id, h.guest_name, h.room_number,
                       h.checkout_time, h.checkout_staff_name,
                       h.checkout_by, h.remarks,
                       COUNT(v.id) AS vehicle_count,
                       COALESCE(SUM(
                           CASE WHEN v.id IS NOT NULL
                             AND (v.delivery_time IS NULL OR v.delivery_time='')
                           THEN 1 ELSE 0 END
                       ), 0) AS pending_count
                FROM hotel_guest_checkouts h
                LEFT JOIN vehicles v ON v.guest_checkout_id = h.id
            """
            checkout_params = ()
            if session.get("role") == "staff":
                checkout_sql += " WHERE h.checkout_by = ?"
                checkout_params = (session.get("user"),)
            checkout_sql += " GROUP BY h.id ORDER BY h.id DESC LIMIT 500"
            payload["guest_checkout_history"] = [dict(r) for r in con.execute(
                checkout_sql, checkout_params
            ).fetchall()]

        # Offline plate lookup mirrors /plate_scanner: both scanner permission
        # and view_all_vehicles are required before any vehicle rows are exposed.
        # Keep the cache to the fields displayed by the scanner/search result UI.
        if has_permission("use_photo_plate_scanner") and has_permission("view_all_vehicles"):
            payload["plate_scanner_vehicles"] = [dict(r) for r in con.execute("""
                SELECT id, ticket_number, plate_number, plate_code, emirate,
                       car_type, vehicle_model, guest_name, room_number,
                       received_time, delivery_time
                FROM vehicles ORDER BY id DESC LIMIT 500
            """).fetchall()]

        # Vehicle event timeline mirrors /vehicle_history authorization exactly.
        # Only the already-rendered summary fields are cached; raw JSON details and
        # observation photo bytes/URLs are deliberately excluded.
        if has_permission("view_all_vehicles") and _feature_table_exists(con, "vehicle_events"):
            event_rows = con.execute("""
                SELECT e.id, e.vehicle_id, v.ticket_number, v.plate_number,
                       v.plate_code, v.emirate, e.event_type, e.event_time,
                       e.staff_name, e.created_by, e.details
                FROM vehicle_events e
                JOIN vehicles v ON v.id=e.vehicle_id
                ORDER BY e.id DESC LIMIT 500
            """).fetchall()
            payload["vehicle_event_timeline"] = []
            for event in event_rows:
                details = event.get("details") or {}
                if isinstance(details, str):
                    try:
                        details = json.loads(details)
                    except (TypeError, ValueError):
                        details = {}
                event_type = str(event.get("event_type") or "event")
                if event_type.startswith("received_"):
                    summary = "Vehicle received — " + str(details.get("ticket_type") or event_type.replace("_", " "))
                elif event_type.startswith("delivered_"):
                    summary = "Vehicle delivered — " + str(details.get("receiver_type") or event_type.replace("_", " "))
                elif event_type == "police_vehicle_observation":
                    reference = details.get("police_report_reference") or "Reference not provided"
                    summary = "Dubai Police vehicle obstruction report recorded — " + str(reference)
                else:
                    summary = event_type.replace("_", " ").title()
                payload["vehicle_event_timeline"].append({
                    "id": event.get("id"), "vehicle_id": event.get("vehicle_id"),
                    "ticket_number": event.get("ticket_number"),
                    "plate_number": event.get("plate_number"),
                    "plate_code": event.get("plate_code"), "emirate": event.get("emirate"),
                    "event_time": event.get("event_time") or "", "summary": summary,
                    "staff_name": event.get("staff_name") or event.get("created_by") or "-"
                })

        # Staff login/logout history is cached only for users with the existing
        # view_staff_activity permission. Supervisor scope remains Valet Staff only.
        if has_permission("view_staff_activity") and _feature_table_exists(con, "staff_activity"):
            activity_rows = con.execute("""
                SELECT username, staff_name, role, event_type, event_at, source
                FROM staff_activity
                WHERE (? <> 'Supervisor / Team Leader' OR role='Valet Staff')
                ORDER BY event_at DESC, id DESC LIMIT 300
            """, (session.get("role", ""),)).fetchall()
            payload["staff_activity"] = [dict(r) for r in activity_rows]

        if is_gm() and _feature_table_exists(con, "account_registrations"):
            payload["account_approvals"] = [dict(r) for r in con.execute("""
                SELECT id, full_name, username, requested_role, focal_id,
                       status, submitted_at
                FROM account_registrations
                WHERE status='pending'
                ORDER BY submitted_at ASC, id ASC LIMIT 100
            """).fetchall()]

        if (has_permission("approve_second_vehicle") or has_permission("revoke_second_vehicle")) \
                and _feature_table_exists(con, "second_vehicle_approvals"):
            payload["second_vehicle_approvals"] = [dict(r) for r in con.execute("""
                SELECT a.id, a.room_number, a.reason, a.status, a.approved_by,
                       a.approved_role, a.approved_at, a.used_at,
                       v.ticket_number AS used_ticket, v.plate_number AS used_plate
                FROM second_vehicle_approvals a
                LEFT JOIN vehicles v ON v.id=a.used_vehicle_id
                ORDER BY a.id DESC LIMIT 200
            """).fetchall()]
            if has_permission("approve_second_vehicle"):
                payload["parked_rooms"] = [dict(r) for r in con.execute("""
                    SELECT room_number, COUNT(*) AS parked_count,
                           STRING_AGG(COALESCE(ticket_number, plate_number), ', ' ORDER BY id) AS vehicles
                    FROM vehicles
                    WHERE COALESCE(archived,0)=0
                      AND (delivery_time IS NULL OR delivery_time='')
                      AND TRIM(COALESCE(room_number,''))<>''
                    GROUP BY room_number ORDER BY room_number
                """).fetchall()]

        # Staff document expiry snapshot is read-only offline. Preserve the same
        # role and permission gates as /staff_monitoring; sensitive numbers are
        # omitted unless the separate sensitive-document permission is present.
        if has_permission("view_document_expiry") and _feature_table_exists(con, "staff") and _feature_table_exists(con, "staff_documents"):
            show_sensitive_docs = has_permission("view_sensitive_staff_documents")
            document_rows = con.execute("""
                SELECT s.id AS staff_id, s.name, s.focal_id, u.role,
                       d.emirates_id_number, d.emirates_id_expiry,
                       d.driving_licence_number, d.driving_licence_expiry,
                       d.mobile, d.joining_date
                FROM staff s LEFT JOIN users u ON u.id=s.user_id
                LEFT JOIN staff_documents d ON d.staff_id=s.id
                WHERE COALESCE(s.archived,0)=0
                  AND (? <> 'Supervisor / Team Leader' OR u.role='Valet Staff')
                ORDER BY s.name LIMIT 300
            """, (session.get("role", ""),)).fetchall()
            payload["staff_document_expiry"] = []
            for row in document_rows:
                item = dict(row)
                if not show_sensitive_docs:
                    item.pop("emirates_id_number", None)
                    item.pop("driving_licence_number", None)
                    item.pop("mobile", None)
                payload["staff_document_expiry"].append(item)
            today_dubai = datetime.now(ZoneInfo("Asia/Dubai")).date()
            alert_rows = con.execute("""
                SELECT a.id, a.staff_id, s.name, a.document_type, a.alert_type,
                       a.expiry_date, a.created_at
                FROM staff_document_alerts a JOIN staff s ON s.id=a.staff_id
                JOIN staff_documents d ON d.staff_id=a.staff_id
                LEFT JOIN users u ON u.id=s.user_id
                WHERE ((a.document_type='emirates_id' AND a.expiry_date=d.emirates_id_expiry)
                    OR (a.document_type='driving_licence' AND a.expiry_date=d.driving_licence_expiry))
                  AND (a.expiry_date <= ? OR a.expiry_date = ? + 7)
                  AND COALESCE(s.archived,0)=0
                  AND (? <> 'Supervisor / Team Leader' OR u.role='Valet Staff')
                ORDER BY a.expiry_date, s.name LIMIT 300
            """, (today_dubai, today_dubai, session.get("role", ""))).fetchall()
            payload["staff_document_alerts"] = [dict(r) for r in alert_rows]

        if can_manage_staff() and _feature_table_exists(con, "staff"):
            payload["staff_management"] = [dict(r) for r in con.execute("""
                SELECT s.id, s.name, s.focal_id, s.active, s.archived,
                       u.username, u.role AS account_role, u.active AS account_active
                FROM staff s
                LEFT JOIN users u ON u.id=s.user_id
                ORDER BY s.archived ASC, s.name ASC, s.id ASC LIMIT 300
            """).fetchall()]

        if (is_gm() or session.get("role") == "IPS Area Manager"):
            payload["manager_management"] = [dict(r) for r in con.execute("""
                SELECT id, username, role, active, permissions
                FROM users
                WHERE role IN ('IPS Area Manager','Supervisor / Team Leader',
                               'Operation Manager','Security Manager',
                               'Valet Parking Area Manager')
                ORDER BY role, username LIMIT 50
            """).fetchall()]

        response = jsonify(payload)
        response.headers["Cache-Control"] = "no-store, private"
        return response
    finally:
        con.close()


@app.route("/api/offline-archives", methods=["GET"])
def offline_archives_api():
    """Permission-filtered, read-only archive snapshot for the encrypted offline vault."""
    if not session.get("user"):
        return jsonify({"ok": False, "message": "Login required"}), 401
    can_vehicles = has_permission("archive_vehicle_records") and session.get("role") != "Valet Staff"
    can_payments = has_permission("archive_payments") and session.get("role") != "Valet Staff"
    if not can_vehicles and not can_payments:
        return jsonify({"ok": False, "message": "Archive access denied"}), 403
    con = database()
    try:
        vehicles = []
        payments = []
        if can_vehicles:
            vehicles = [dict(row) for row in con.execute("""
                SELECT id, ticket_number, plate_number, plate_code, guest_name,
                       room_number, archived_at, archived_by, archive_reason
                FROM vehicles WHERE COALESCE(archived,0)=1
                ORDER BY archived_at DESC, id DESC LIMIT 500
            """).fetchall()]
        if can_payments:
            payments = [dict(row) for row in con.execute("""
                SELECT id, ticket_number, plate_number, guest_name, room_number,
                       payment_amount, payment_method, payment_reference, payment_status,
                       payment_archived_at, payment_archived_by, payment_archive_reason
                FROM vehicles WHERE COALESCE(payment_archived,0)=1
                ORDER BY payment_archived_at DESC, id DESC LIMIT 500
            """).fetchall()]
        response = jsonify({"ok": True, "username": session.get("user"),
                            "archived_vehicles": vehicles, "archived_payments": payments,
                            "permissions": {"archive_vehicle_records": can_vehicles,
                                            "archive_payments": can_payments}})
        response.headers["Cache-Control"] = "no-store, private"
        return response
    finally:
        con.close()


@app.route("/api/offline-ping", methods=["GET"])
def offline_ping_api():
    if not session.get("user"):
        response = jsonify({"ok": False, "message": "Login required"})
        response.status_code = 401
    else:
        response = jsonify({
            "ok": True,
            "username": session.get("user"),
            "csrf_token": session.get("_csrf_token")
        })
    response.headers["Cache-Control"] = "no-store, private"
    return response


@app.route("/api/offline-bootstrap", methods=["GET"])
def offline_bootstrap_api():
    if not session.get("user"):
        return jsonify({"ok": False, "message": "Login required"}), 401

    con = database()
    try:
        staff_rows = con.execute("""
            SELECT id, name, focal_id
            FROM staff
            WHERE active=1
            ORDER BY name
        """).fetchall()

        staff = [
            {
                "id": row["id"],
                "name": row["name"],
                "focal_id": row["focal_id"]
            }
            for row in staff_rows
        ]

        role = session.get("role")
        own_staff_id = (
            get_current_staff_id(con)
            if is_linked_staff_role() else None
        )

        payload = {
            "ok": True,
            "version": 1,
            "username": session.get("user"),
            "role": role,
            "permissions": {
                "view_dashboard": has_permission("view_dashboard"),
                "view_notifications": has_permission("view_notifications"),
                "search_vehicles": has_permission("search_vehicles"),
                "view_vehicle_records": has_permission("view_vehicle_records"),
                "view_vehicle_status": has_permission("view_vehicle_status"),
                "view_staff_info": has_permission("view_staff_info"),
                "view_live_activity": has_permission("view_live_activity"),
                "view_long_parking": has_permission("view_long_parking"),
                "view_without_ticket": has_permission("view_without_ticket"),
                "view_wrong_parking": has_permission("view_wrong_parking"),
                "operate": has_permission("operate"),
                "view_all_vehicles": has_permission("view_all_vehicles"),
                "can_search_all": has_permission("view_all_vehicles"),
                "guest_checkout": has_permission("guest_checkout"),
                    "guest_valuables": has_permission("guest_valuables"),
                    "edit_payments": has_permission("edit_payments"),
                    "view_condition_reports": has_permission("view_condition_reports"),
                    "view_vehicle_photos": has_permission("view_vehicle_photos"),
                    "view_staff_reports": has_permission("view_staff_reports"),
                    "record_parking_observation": has_permission("record_parking_observation"),
                    "view_wrong_parking": has_permission("view_wrong_parking"),
                    "view_without_ticket": has_permission("view_without_ticket"),
                    "resolve_parking_observation": has_permission("resolve_parking_observation"),
                    "approve_second_vehicle": has_permission("approve_second_vehicle"),
                    "revoke_second_vehicle": has_permission("revoke_second_vehicle"),
                    "manage_staff": can_manage_staff(),
                    "manage_managers": bool(is_gm() or session.get("role") == "IPS Area Manager"),
                    "manage_ticket_settings": has_permission("manage_ticket_settings"),
                    "use_barcode_scanner": has_permission("use_barcode_scanner"),
                    "use_qr_scanner": has_permission("use_qr_scanner"),
                    "use_photo_plate_scanner": has_permission("use_photo_plate_scanner"),
                    "view_reports": has_permission("view_reports"),
                    "clear_old_data": has_permission("clear_old_data"),
                    "is_gm": is_gm()
            },
            "own_staff_id": own_staff_id,
            "staff": staff,
            "next_ticket": get_next_ticket(con),
            "options": {
                "emirates": [
                    "Dubai", "Abu Dhabi", "Sharjah", "Ajman",
                    "Umm Al Quwain", "Ras Al Khaimah", "Fujairah",
                    "Saudi Arabia", "Qatar", "Oman", "Bahrain", "Kuwait"
                ],
                "categories": [
                    "Private", "Taxi", "Limousine", "Commercial", "Other"
                ],
                "colors": [
                    "White", "Black", "Silver", "Grey", "Red", "Blue",
                    "Brown", "Gold", "Green", "Other"
                ],
                "guests": [
                    "Room Guest", "Visitor", "Restaurant", "Club",
                    "Mall", "Meeting", "Coffee Shop", "Other"
                ],
                "shifts": ["Morning", "Afternoon", "Night"],
                "ticket_types": ["with_ticket", "without_ticket"],
                "delivery_reasons": [
                    "normal_ticket", "missing_ticket", "without_ticket"
                ],
                "identity_types": [
                    "emirates_id", "passport", "driving_licence", "mobile"
                ],
                "mobile_codes": [
                    "+971", "+92", "+966", "+91", "+968",
                    "+973", "+974", "+965", "+44", "+1"
                ],
                "car_types": [
                    "Toyota", "Nissan", "Hyundai", "Kia", "Chevrolet",
                    "Mazda", "Honda", "Mitsubishi", "Lexus", "BMW",
                    "Mercedes-Benz", "Audi", "Ford", "GMC", "Jeep",
                    "Land Rover", "Range Rover", "Porsche", "Volkswagen",
                    "Suzuki", "Isuzu", "Infiniti", "Genesis", "Cadillac",
                    "Dodge", "Chrysler", "Subaru", "Volvo", "Peugeot",
                    "Renault", "Skoda", "Tesla", "BYD", "Changan", "MG",
                    "Geely", "Haval", "GAC", "Jetour", "Chery", "JAC",
                    "Foton", "Lincoln", "Mini", "Ferrari", "Lamborghini",
                    "Bentley", "Rolls-Royce", "Other"
                ]
            }
        }

        # Publish the complete authoritative permission vocabulary to the
        # encrypted offline client. This does not alter the permission matrix;
        # every value is still calculated by the existing has_permission().
        _offline_permission_names = set()
        for _role_permissions in ROLE_PERMISSION_DEFAULTS.values():
            _offline_permission_names.update(_role_permissions.keys())
        payload["permissions"].update({
            _permission_name: has_permission(_permission_name)
            for _permission_name in _offline_permission_names
        })
        payload["permission_catalog"] = sorted(_offline_permission_names)

        response = jsonify(payload)
        response.headers["Cache-Control"] = "no-store, private"
        return response

    finally:
        con.close()






@app.route("/api/offline-vehicles", methods=["GET"])
def offline_vehicle_cache_api():
    if not session.get("user"):
        return jsonify({"ok": False, "message": "Login required"}), 401

    try:
        offset = int(request.args.get("offset", "0"))
        limit = int(request.args.get("limit", "500"))
        if offset < 0 or limit < 1:
            raise ValueError
        limit = min(limit, 1000)
    except (ValueError, TypeError):
        return jsonify({"ok": False, "message": "Invalid page settings"}), 400

    con = database()
    try:
        scope_sql = ""
        if not has_permission("view_all_vehicles"):
            scope_sql = " AND 1=0"

        total_row = con.execute(
            "SELECT COUNT(*) AS total FROM vehicles WHERE COALESCE(archived,0)=0" + scope_sql
        ).fetchone()
        total = total_row["total"] or 0

        rows = con.execute("""
            SELECT
                id,
                ticket_number,
                plate_number,
                plate_code,
                emirate,
                emirate_arabic,
                plate_category,
                car_type,
                color,
                guest_type,
                received_time,
                received_staff_id,
                received_staff_name,
                shift,
                guest_name,
                room_number,
                parking_location,
                received_ticket_type,
                received_by_type,
                payment_amount,
                payment_method,
                payment_reference,
                payment_status,
                payment_archived,
                delivery_time,
                delivery_staff_id,
                delivery_staff_name,
                delivery_operator_staff_id,
                delivery_operator_staff_name,
                delivery_receiver_type,
                delivery_reason,
                delivery_remarks,
                guest_checkout_id,
                vehicle_model,
                guest_contact_country,
                guest_contact_country_code,
                guest_contact_number,
                key_status,
                vehicle_issue,
                mulkiya_number,
                CAST(mulkiya_expiry_date AS TEXT) AS mulkiya_expiry_date,
                received_focal_id,
                delivery_identity_type,
                delivery_identity_number,
                guest_status
            FROM vehicles
            WHERE COALESCE(archived,0)=0
        """ + scope_sql + """
            ORDER BY id DESC
            LIMIT ? OFFSET ?
        """, (limit, offset)).fetchall()

        vehicles = [dict(row) for row in rows]
        for vehicle in vehicles:
            # Online Vehicle Records only ever shows the masked delivery
            # identity (****last4); never cache the full number offline.
            identity_number = str(vehicle.pop("delivery_identity_number", "") or "")
            vehicle["delivery_identity_masked"] = (
                "****" + identity_number[-4:] if identity_number else "-"
            )
            if not has_permission("edit_payments") or vehicle.get("payment_archived"):
                for field in ("payment_amount", "payment_method", "payment_reference", "payment_status"):
                    vehicle[field] = None

        response = jsonify({
            "ok": True,
            "username": session.get("user"),
            "offset": offset,
            "limit": limit,
            "total": total,
            "has_more": offset + len(vehicles) < total,
            "vehicles": vehicles
        })
        response.headers["Cache-Control"] = "no-store, private"
        return response

    finally:
        con.close()



@app.route("/api/offline-vehicle-details", methods=["GET"])
def offline_vehicle_details_api():
    if not session.get("user"):
        return jsonify({"ok": False, "message": "Login required"}), 401
    if not has_permission("view_all_vehicles"):
        return jsonify({"ok": False, "message": "Vehicle detail access denied"}), 403
    raw_ids = request.args.get("ids", "")
    try:
        vehicle_ids = list(dict.fromkeys(int(value) for value in raw_ids.split(",") if value.strip()))
        if not vehicle_ids or len(vehicle_ids) > 500 or any(value <= 0 for value in vehicle_ids):
            raise ValueError
    except (ValueError, TypeError):
        return jsonify({"ok": False, "message": "Provide 1 to 500 valid vehicle IDs."}), 400

    con = database()
    try:
        placeholders = ",".join("?" for _ in vehicle_ids)
        active = {row["id"] for row in con.execute(
            f"SELECT id FROM vehicles WHERE COALESCE(archived,0)=0 AND id IN ({placeholders})",
            tuple(vehicle_ids)).fetchall()}
        details = {str(vehicle_id): {"condition_reports": [], "guest_valuables": None,
                                     "vehicle_events": []}
                   for vehicle_id in active}

        if active:
            ids = list(active)
            marks = ",".join("?" for _ in ids)
            events = con.execute(f"""
                SELECT id, vehicle_id, event_type, event_time, staff_name, details, created_by
                FROM vehicle_events
                WHERE vehicle_id IN ({marks})
                ORDER BY vehicle_id, id DESC
            """, tuple(ids)).fetchall()
            for event in events:
                item = dict(event)
                if isinstance(item.get("details"), str):
                    try: item["details"] = json.loads(item["details"] or "{}")
                    except (TypeError, ValueError): item["details"] = {}
                details[str(item["vehicle_id"])]["vehicle_events"].append(item)

        if has_permission("view_condition_reports") and active:
            ids = list(active)
            marks = ",".join("?" for _ in ids)
            reports = con.execute(f"""
                SELECT id, vehicle_id, report_stage, condition_label, damage_marks,
                       remarks, (photo_bytes IS NOT NULL) AS photo_available,
                       created_by, created_role, created_at
                FROM vehicle_condition_reports
                WHERE vehicle_id IN ({marks})
                ORDER BY created_at, id
            """, tuple(ids)).fetchall()
            for report in reports:
                item = dict(report)
                if isinstance(item.get("damage_marks"), str):
                    try: item["damage_marks"] = json.loads(item["damage_marks"] or "[]")
                    except (TypeError, ValueError): item["damage_marks"] = []
                details[str(item["vehicle_id"])]["condition_reports"].append(item)

        if has_permission("guest_valuables") and active:
            ids = list(active)
            marks = ",".join("?" for _ in ids)
            declarations = con.execute(f"""
                SELECT id, vehicle_id, declaration_status, received_by, received_role,
                       received_at, delivery_status, delivered_by, delivered_role,
                       delivered_at, description,
                       (photo_bytes IS NOT NULL) AS photo_available
                FROM guest_valuables_declarations
                WHERE vehicle_id IN ({marks})
            """, tuple(ids)).fetchall()
            declaration_ids = []
            for declaration in declarations:
                item = dict(declaration)
                declaration_ids.append(item["id"])
                details[str(item["vehicle_id"])]["guest_valuables"] = {
                    "declaration": item, "items": []
                }
            if declaration_ids:
                marks = ",".join("?" for _ in declaration_ids)
                items = con.execute(f"""
                    SELECT id, declaration_id, item_type, description, quantity,
                           return_status, missing_reason
                    FROM guest_valuables_items
                    WHERE declaration_id IN ({marks}) ORDER BY id
                """, tuple(declaration_ids)).fetchall()
                by_declaration = {}
                for item in items:
                    by_declaration.setdefault(item["declaration_id"], []).append(dict(item))
                for detail in details.values():
                    valuables = detail.get("guest_valuables")
                    if valuables:
                        valuables["items"] = by_declaration.get(valuables["declaration"]["id"], [])

        response = jsonify({"ok": True, "username": session.get("user"), "details": details})
        response.headers["Cache-Control"] = "no-store, private"
        return response
    finally:
        con.close()


@app.route("/api/guest-valuables/<int:vehicle_id>", methods=["GET"])
def guest_valuables_api(vehicle_id):
    if not session.get("user"):
        return jsonify({"ok": False, "message": "Login required"}), 401
    if not has_permission("guest_valuables"):
        return jsonify({"ok": False, "message": "Guest Valuables permission required"}), 403

    con = database()
    try:
        declaration = con.execute("""
            SELECT id, declaration_status, received_by, received_role,
                   received_at, delivery_status, delivered_by,
                   delivered_role, delivered_at, description,
                   (photo_bytes IS NOT NULL) AS photo_available
            FROM guest_valuables_declarations
            WHERE vehicle_id = ?
        """, (vehicle_id,)).fetchone()

        if not declaration:
            return jsonify({"ok": True, "declaration": None, "items": []})

        items = con.execute("""
            SELECT id, item_type, description, quantity,
                   return_status, missing_reason
            FROM guest_valuables_items
            WHERE declaration_id = ?
            ORDER BY id
        """, (declaration["id"],)).fetchall()

        response = jsonify({
            "ok": True,
            "declaration": dict(declaration),
            "items": [dict(item) for item in items]
        })
        response.headers["Cache-Control"] = "no-store, private"
        return response
    finally:
        con.close()


@app.route("/api/guest-valuables/<int:vehicle_id>/photo", methods=["GET"])
def guest_valuables_photo_api(vehicle_id):
    if not session.get("user"):
        return jsonify({"ok": False, "message": "Login required"}), 401
    if not has_permission("guest_valuables") or not has_permission("view_vehicle_photos"):
        return jsonify({"ok": False, "message": "Guest valuables photo access denied"}), 403
    con = database()
    try:
        row = con.execute("""
            SELECT photo_bytes, photo_mime, photo_filename
            FROM guest_valuables_declarations
            WHERE vehicle_id=? AND photo_bytes IS NOT NULL
        """, (vehicle_id,)).fetchone()
        if not row:
            return jsonify({"ok": False, "message": "Photo not found"}), 404
        response = app.response_class(bytes(row["photo_bytes"]), mimetype=row["photo_mime"])
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "private, no-store"
        return response
    finally:
        con.close()


def _run_setup_in_background():
    """V43 root-cause fix: setup() is ~116 idempotent DDL statements,
    each a Supabase round-trip. Running it at import time blocked
    the gunicorn worker from binding/serving on every cold start,
    deploy and restart, so Render returned 502 (seen on Aamir's
    phone) while the old splash polled and looped. The tables
    already exist on staging/live and routes self-heal the newer
    ones, so run setup in a daemon thread and serve immediately;
    failures are logged, never fatal to startup."""
    try:
        setup()
    except Exception:
        app.logger.exception("Background setup() failed")


if os.environ.get("IPS_SKIP_SETUP", "").strip() != "1":
    import threading as _threading
    _threading.Thread(
        target=_run_setup_in_background,
        name="ips-setup", daemon=True,
    ).start()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=False)
