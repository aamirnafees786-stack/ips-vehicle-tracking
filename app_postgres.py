from flask import Flask, request, redirect, session, render_template_string, send_from_directory
import os
import sys
import json
import psycopg
from psycopg.rows import dict_row
from getpass import getpass
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime

app = Flask(__name__)
SECRET_KEY = os.environ.get("FLASK_SECRET_KEY")
if not SECRET_KEY:
    if not sys.stdin.isatty():
        raise RuntimeError("FLASK_SECRET_KEY environment variable is required.")
    SECRET_KEY = os.urandom(32)
app.secret_key = SECRET_KEY

SUPABASE_HOST = "aws-1-ap-northeast-1.pooler.supabase.com"
SUPABASE_PORT = 5432
SUPABASE_DB = "postgres"
SUPABASE_USER = "postgres.tzjbmtqodhoesivqnldq"

SUPABASE_PASSWORD = os.environ.get("SUPABASE_DB_PASSWORD")
if not SUPABASE_PASSWORD:
    if not sys.stdin.isatty():
        raise RuntimeError("SUPABASE_DB_PASSWORD environment variable is required.")
    SUPABASE_PASSWORD = getpass("Supabase database password: ")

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
            host=SUPABASE_HOST,
            port=SUPABASE_PORT,
            dbname=SUPABASE_DB,
            user=SUPABASE_USER,
            password=SUPABASE_PASSWORD,
            sslmode="require",
            connect_timeout=10,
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

def automatic_daily_backup(response):
    if response.mimetype == "text/html":
        html = response.get_data(as_text=True)
        if "<!-- IPS PWA -->" not in html:
            pwa_head = '''
<!-- IPS PWA -->
<meta name="theme-color" content="#102b46">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<link rel="manifest" href="/static/manifest.webmanifest">
<link rel="apple-touch-icon" href="/static/icons/ips-180.png">
'''
            pwa_script = '''
<script>
if ("serviceWorker" in navigator) {
  window.addEventListener("load", function () {
    navigator.serviceWorker.register("/service-worker.js")
      .catch(function (error) {
        console.error("IPS service worker registration failed:", error);
      });
  });
}
</script>
'''
            if "</head>" in html:
                html = html.replace("</head>", pwa_head + "</head>", 1)
            if "</body>" in html:
                html = html.replace("</body>", pwa_script + "</body>", 1)
            response.set_data(html)
    return response

@app.after_request
def run_automatic_backup(response):
    return automatic_daily_backup(response)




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

@app.route("/.well-known/assetlinks.json")
def android_assetlinks():
    return send_from_directory(
        os.path.join(app.root_path, ".well-known"),
        "assetlinks.json",
        mimetype="application/json"
    )


@app.before_request
def verify_logged_in_account():
    # Static assets do not need a database login check.
    if request.endpoint in ("static", "android_assetlinks"):
        return None

    username = session.get("user")
    if not username:
        return None

    con = database()
    try:
        user = con.execute(
            "SELECT active, role, permissions FROM users WHERE username=?",
            (username,)
        ).fetchone()
    finally:
        con.close()

    if not user or not user["active"]:
        session.clear()
        return redirect("/")

    session["role"] = user["role"]
    try:
        permissions = json.loads(user["permissions"] or "{}")
        session["permissions"] = permissions if isinstance(permissions, dict) else {}
    except (TypeError, ValueError):
        session["permissions"] = {}

    return None


def setup():
    con = database()
    try:
        con.execute("ALTER TABLE staff ADD COLUMN IF NOT EXISTS archived INTEGER NOT NULL DEFAULT 0")
        con.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS permissions TEXT NOT NULL DEFAULT '{}'")
        con.execute(
            """INSERT INTO users (username, password, role, active)
               VALUES (?, ?, ?, 1)
               ON CONFLICT (username) DO NOTHING""",
            ("admin", generate_password_hash("Admin@12345"), "admin")
        )
        con.execute(
            "INSERT INTO locations (name) VALUES (?) ON CONFLICT (name) DO NOTHING",
            ("Main Hotel",)
        )
        con.execute(
            "INSERT INTO settings (name, value) VALUES (?, ?) ON CONFLICT (name) DO NOTHING",
            ("next_ticket", "1")
        )
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def is_gm():
    return session.get("role") in ("admin", "GM")


def has_permission(permission):
    if is_gm():
        return True

    role = session.get("role")
    permissions = session.get("permissions") or {}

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
        },
        "staff": {
            "operate": True, "view_reports": True,
            "view_all_vehicles": False, "manage_staff": False
        }
    }

    if permission in permissions:
        return permissions[permission] is True

    return defaults.get(role, {}).get(permission, False)

def get_current_user_id(con):
    row = con.execute(
        "SELECT id FROM users WHERE username=? AND active=1",
        (session.get("user"),)
    ).fetchone()
    return row["id"] if row else None


def get_current_staff_id(con):
    if session.get("role") != "staff":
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


def can_manage_staff():
    return is_gm() or has_permission("manage_staff")


def verify_staff_manager_password(con):
    user = con.execute(
        "SELECT password, role, permissions FROM users WHERE username=? AND active=1",
        (session.get("user"),)
    ).fetchone()

    if not user:
        return False

    allowed = user["role"] in ("admin", "GM")

    if not allowed:
        try:
            permissions = json.loads(user["permissions"] or "{}")
            allowed = isinstance(permissions, dict) and permissions.get("manage_staff") is True
        except (TypeError, ValueError):
            allowed = False

    password = request.form.get("admin_password", "")
    return bool(allowed and check_password_hash(user["password"], password))

PAGE = """
<!DOCTYPE html>
<html>
<head>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>IPS Vehicle Tracking</title>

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

</style>

</head>
<body>
<div class="box">
<header class="brand-header">
<img src="/static/ips_logo.png" alt="Integrated Parking Services IPS Logo">
<div>
<div class="brand-title">Vehicle Tracking System</div>
<div class="brand-subtitle">INTEGRATED PARKING SERVICES · UAE</div>
</div>
</header>

{% if error %}<p id="loginError" style="color:red">{{error}}</p>{% endif %}
{% if message %}<p style="color:green">{{message}}</p>{% endif %}

{% if not session.get('user') %}
<form method="POST" action="/" id="loginForm">
<input name="username" placeholder="Username" required>
<input name="password" type="password" placeholder="Password" required>
<button type="submit">Login</button>
</form>
{% else %}

<div class="user-welcome">
<span class="welcome-red">Welcome, <b class="username-blue">{{session['user']}}</b></span>
<span class="role-green">ROLE: {{session['role']}}</span>
</div>
<a href="/scan"><button type="button">CENTRAL BARCODE SCANNER</button></a>
<a href="/logout" class="logout-btn" onclick="return ipsLogout(event)">⏻ LOGOUT</a>
<div class="stats">
<div class="stat">Total Received Cars<strong>{{total_received}}</strong></div>
<div class="stat">Currently Parked<strong>{{parked_count}}</strong></div>
<div class="stat">Total Delivered<strong>{{delivered_count}}</strong></div>
</div>
<hr>

<h3>Vehicle Receiving</h3>
<form method="POST" action="/receive">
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
<p class="small">Scanned ticket number ya next suggested number.</p>
</div>
<div>
<label>Plate Number</label>
<input name="plate_number" required>
</div>
<div>
<label>Plate Code</label>
<input name="plate_code">
</div>
<div>
<label>Emirate / Country</label>
<select name="emirate" required>
<option value="">Select</option>
{% for x in emirates %}<option>{{x}}</option>{% endfor %}
</select>
</div>
<div>
<label>Plate Category</label>
<select name="plate_category">
{% for x in categories %}<option>{{x}}</option>{% endfor %}
</select>
</div>
<div>
<label>Car Type</label>
<select name="car_type" required>
<option value="">Select Car Brand</option>
{% for brand in ["Toyota","Nissan","Hyundai","Kia","Chevrolet","Mazda","Honda","Mitsubishi","Lexus","BMW","Mercedes-Benz","Audi","Ford","GMC","Jeep","Land Rover","Range Rover","Porsche","Volkswagen","Suzuki","Isuzu","Infiniti","Genesis","Cadillac","Dodge","Chrysler","Subaru","Volvo","Peugeot","Renault","Skoda","Tesla","BYD","Changan","MG","Geely","Haval","GAC","Jetour","Chery","JAC","Foton","Lincoln","Mini","Ferrari","Lamborghini","Bentley","Rolls-Royce","Other"] %}
<option value="{{brand}}">{{brand}}</option>
{% endfor %}
</select>
</div>
<div>
<label>Car Color</label>
<select name="color">
{% for x in colors %}<option>{{x}}</option>{% endfor %}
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
{% for x in guests %}<option>{{x}}</option>{% endfor %}
</select>
</div>
<div>
<label>Received Date & Time</label>
<p class="small">Date and time will be saved automatically when you receive the vehicle.</p>
</div>
<div>
<label>Guest Name (Optional)</label>
<input name="guest_name" placeholder="Guest Name">
</div>
<div>
<label>Room Number (Optional)</label>
<input name="room_number" placeholder="Room Number">
</div>
<div>
<label>Car Parking Location (Optional)</label>
<input name="parking_location" placeholder="Parking Location">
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
<label>Remarks / VPA Details</label>
<textarea name="remarks" rows="2"></textarea>
<button type="submit">Receive Vehicle</button>
</form>

{% if session['role'] in ['admin', 'GM'] %}
<hr>
<h3>Ticket Number Settings</h3>
<form method="POST" action="/ticket_setting">
<label>Set next suggested Ticket Number</label>
<input name="next_ticket" type="number" min="1" value="{{next_ticket}}" required>
<button>Save Ticket Number</button>
</form>

<p><a href="/clear_vehicle_data">ADMIN: CLEAR OLD VEHICLE DATA</a></p>
{% endif %}
{% if has_permission('manage_staff') %}
<hr>
<h3>Staff Management</h3>

<form method="POST" action="/add_staff">
<input name="name" placeholder="Staff Full Name" required>
<input name="focal_id" placeholder="Focal ID" required>
<input name="username" placeholder="Staff Username" required>
<input name="password" type="password" placeholder="Staff Password (min 8 characters)" minlength="8" required>
<input name="admin_password" type="password" placeholder="Your account password" required>
<button>Add Staff</button>
</form>


<div class="tablewrap ips-vehicle-records-table">
<table>
<tr><th>Staff</th><th>Username</th><th>Status</th><th>Action</th></tr>
{% for s in all_staff %}
<tr>
<td>
<strong>{{s['name']}}</strong><br>
<small>Focal ID: {{s['focal_id']}}</small>
</td>
<td>{{s['username'] or ''}}</td>
<td>{{'Active' if s['active'] else 'Inactive'}}</td>
<td>
<details>
<summary style="cursor:pointer;background:#0284c7;color:white;padding:9px;border-radius:6px;text-align:center">Manage / Change Status</summary>

<div style="padding:10px;min-width:210px">

<form method="POST" action="/edit_staff/{{s['id']}}">
<strong>Edit Staff Details</strong>
<input name="name" value="{{s['name']}}" placeholder="Staff Full Name" required>
<input name="focal_id" value="{{s['focal_id']}}" placeholder="Focal ID" required>
<input type="password" name="admin_password" placeholder="Your account password" required>
<button type="submit">Save Name / Focal ID</button>
</form>

<hr>

<form method="POST" action="/update_staff_username/{{s['id']}}">
<strong>Change Username</strong>
<input name="username" placeholder="New username" required>
<input type="password" name="admin_password" placeholder="Your account password" required>
<button type="submit">Update Username</button>
</form>

<hr>

<form method="POST" action="/reset_staff_password/{{s['id']}}">
<strong>Reset Password</strong>
<input type="password" name="password" placeholder="New password (min 8)" minlength="8" required>
<input type="password" name="admin_password" placeholder="Your account password" required>
<button type="submit">Reset Password</button>
</form>

<hr>

<form method="POST" action="/toggle_staff/{{s['id']}}">
<strong>Change Staff Status</strong>
<input type="password" name="admin_password" placeholder="Your account password" required>
<button type="submit">{{'Deactivate Staff' if s['active'] else 'Activate Staff'}}</button>
</form>

<hr>

<form method="POST" action="/remove_staff/{{s['id']}}" onsubmit="return confirm('Archive this staff? Vehicle history will be kept.');">
<strong>Archive Staff</strong>
<input type="password" name="admin_password" placeholder="Your account password" required>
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
<input type="password" name="admin_password" placeholder="Your account password" required>
<button type="submit">Restore Staff</button>
</form>
</details>
</td>
</tr>
{% endfor %}
</table>
</div>

{% endif %}

<hr>

{% if session['role'] in ['admin', 'GM'] %}
<hr>

<h3>Admin Accounts</h3><p>Create and manage up to 3 additional full Admin accounts.</p><a href="/admin_accounts">Open Admin Account Management</a><hr>
<h3>Manager Management</h3>
<p>Create and manage Operation, Security and Valet Parking Area Managers.</p>

<form method="POST" action="/add_manager">
    <input name="username" placeholder="Manager Username" required minlength="3">
    <input name="password" type="password" placeholder="Manager Password (min 8 characters)" required minlength="8">
    <select name="role" required>
        <option value="">Select Manager Role</option>
        <option value="Operation Manager">Operation Manager</option>
        <option value="Security Manager">Security Manager</option>
        <option value="Valet Parking Area Manager">Valet Parking Area Manager</option>
    </select>
    <input type="password" name="admin_password" placeholder="GM Password" required>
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
<strong>Reset Password</strong>
<input type="password" name="password" placeholder="New password (min 8)" minlength="8" required>
<input type="password" name="admin_password" placeholder="GM password" required>
<button type="submit">Reset Password</button>
</form>

<hr>
<form method="POST" action="/toggle_manager/{{m['id']}}">
<input type="password" name="admin_password" placeholder="GM password" required>
<button type="submit">{{'Disable Manager' if m['active'] else 'Enable Manager'}}</button>
</form>

<hr>
<form method="POST" action="/toggle_manager_permission/{{m['id']}}/operate">
<input type="password" name="admin_password" placeholder="GM password" required>
<button type="submit">Toggle Receive / Deliver Permission</button>
</form>
<hr>
<form method="POST" action="/toggle_manager_permission/{{m['id']}}/view_all_vehicles">
<input type="password" name="admin_password" placeholder="GM password" required>
<button type="submit">Toggle All Vehicles Permission</button>
</form>
<hr>
<form method="POST" action="/toggle_manager_permission/{{m['id']}}/view_reports">
<input type="password" name="admin_password" placeholder="GM password" required>
<button type="submit">Toggle Reports Permission</button>
</form>
<hr>
<form method="POST" action="/toggle_manager_permission/{{m['id']}}/manage_staff">
<input type="password" name="admin_password" placeholder="GM password" required>
<button type="submit">Toggle Staff Management Permission</button>
</form>

</div>
</details>
</td>
</tr>
{% endfor %}
</table>
</div>
{% endif %}

{% if has_permission('view_reports') and has_permission('view_all_vehicles') %}
<section class="ips-staff-report">
<h3>Staff-wise Vehicle Report</h3>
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
<section class="ips-quick-links">
<h3>Quick Links &amp; Download Center</h3>
<div class="ips-quick-grid">
<a class="ips-quick-card" href="/guest_checkout"><span class="ips-quick-icon">👤</span><span><b>GUEST CHECK-OUT</b><small>Hotel guest checkout</small></span><span class="ips-quick-arrow">›</span></a>
<a class="ips-quick-card" href="/guest_checkout_history"><span class="ips-quick-icon">📋</span><span><b>GUEST CHECK-OUT HISTORY</b><small>Previous checkout records</small></span><span class="ips-quick-arrow">›</span></a>
<a class="ips-quick-card" href="/scan"><span class="ips-quick-icon">▦</span><span><b>BARCODE / QR SCANNER</b><small>Scan vehicle ticket</small></span><span class="ips-quick-arrow">›</span></a>
<a class="ips-quick-card" href="/reports"><span class="ips-quick-icon">📊</span><span><b>DAILY &amp; MONTHLY REPORTS</b><small>View vehicle reports</small></span><span class="ips-quick-arrow">›</span></a>
<a class="ips-quick-card ips-download-excel" href="/export_excel"><span class="ips-quick-icon">📗</span><span><b>DOWNLOAD EXCEL REPORT</b><small>Export spreadsheet</small></span><span class="ips-quick-arrow">↓</span></a>
<a class="ips-quick-card ips-download-pdf" href="/export_pdf"><span class="ips-quick-icon">📕</span><span><b>DOWNLOAD PDF REPORT</b><small>Export PDF document</small></span><span class="ips-quick-arrow">↓</span></a>
</div>
</section>
<hr>
<section class="ips-dashboard-search">
<h3>Vehicle Search</h3>
<p>Find vehicles quickly using ticket number, plate number, plate code or emirate</p>
<form method="GET" action="/" class="ips-search-form">
<input name="q" value="{{q}}" placeholder="Enter Ticket, Plate Number, Plate Code or Emirate">
<button type="submit">SEARCH VEHICLE</button>
</form>
</section>

<section class="ips-vehicle-records">
<h3>Vehicle Records</h3>
<div class="tablewrap">
<table>
<tr>
<th>Ticket</th><th>Vehicle</th><th>Received</th><th>Received By</th>
<th>Delivery</th><th>Retrieved By</th><th>Status</th><th>Action</th>
</tr>
{% for v in vehicles %}
<tr>
<td>{{'WITHOUT TICKET' if v['received_ticket_type'] == 'without_ticket' else v['ticket_number']}}</td>
<td>{{v['plate_number']}} {{v['plate_code']}}<br>{{v['emirate']}}<br>{{v['car_type']}} / {{v['color']}}<br>Guest: {{v['guest_name'] or '-'}}<br>Room: {{v['room_number'] or '-'}}<br>Parking: {{v['parking_location'] or '-'}}
{% if v['delivery_reason'] and v['delivery_reason'] != 'normal_ticket' %}
<br><b>Delivery Type:</b> {{'Missing / Forgot Ticket' if v['delivery_reason'] == 'missing_ticket' else 'Without Ticket'}}
<br><b>Verification:</b> {{'Emirates ID' if v['delivery_identity_type'] == 'emirates_id' else 'Passport' if v['delivery_identity_type'] == 'passport' else 'Driving Licence' if v['delivery_identity_type'] == 'driving_licence' else 'Mobile Number' if v['delivery_identity_type'] == 'mobile' else '-'}}
<br><b>Number:</b> {{'****' + v['delivery_identity_number'][-4:] if v['delivery_identity_number'] else '-'}}
<br><b>Remarks:</b> {{v['delivery_remarks'] or '-'}}
{% endif %}
</td>
<td>{{v['received_time'].replace('T', ' ')[:16] if v['received_time'] else '-'}}</td>
<td>{{v['received_staff_name']}}<br>{{v['received_focal_id']}}</td>
<td>{{v['delivery_time'].replace('T', ' ')[:16] if v['delivery_time'] else 'Pending'}}</td>
<td>{{v['delivery_staff_name'] or '-'}}</td>
<td>
{% if v['delivery_time'] %}<span class="ips-status ips-status-delivered">Delivered</span>{% else %}<span class="ips-status ips-status-pending">Pending</span>{% endif %}
{% if v['guest_checkout_id'] and not v['delivery_time'] %}
<br><b style="color:#b45309">VEHICLE PENDING - GUEST CHECKED OUT</b>
{% endif %}
{% if session['role'] in ['admin', 'GM'] %}<br>Guest: {{v['guest_status']}}{% endif %}
</td>
<td>
{% if not v['delivery_time'] %}
<a class="ips-deliver-action" href="/deliver/{{v['id']}}">Deliver Vehicle</a>
{% else %}
{{v['hours']}} hours
{% endif %}
</td>
</tr>
{% endfor %}
</table>
</div>
</section>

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
          await playIPSNotes([660, 880, 1040]);
          setTimeout(function(){ window.location.href = "/"; }, 650);
        }else{
          await playIPSNotes([260, 190, 140]);
          let errorBox = document.getElementById("loginError");
          if(!errorBox){
            errorBox = document.createElement("p");
            errorBox.id = "loginError";
            errorBox.style.color = "red";
            loginForm.parentNode.insertBefore(errorBox, loginForm);
          }
          errorBox.textContent = "Incorrect username or password";
          if(button) button.disabled = false;
        }
      }catch(e){
        await playIPSNotes([260, 190, 140]);
        alert("Connection error. Please try again.");
        if(button) button.disabled = false;
      }
    });
  }

  window.ipsLogout = function(event){
    event.preventDefault();
    playIPSNotes([880, 660, 440]);
    setTimeout(function(){ window.location.href = "/logout"; }, 650);
    return false;
  };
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
<p>Barcode scan karein. Vehicle ka Delivery page khul jayega.</p>
<form method="POST" action="/scan_lookup" id="deliveryScanForm">
<input type="hidden" name="ticket" id="deliveryScanTicket">
</form>
<button type="button" onclick="startDeliveryScanner()">SCAN BARCODE FOR DELIVERY</button>
<div id="deliveryReader" style="width:100%;margin-top:10px"></div>
<p id="deliveryScanStatus"></p>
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
    if(!window.Html5Qrcode){status.innerText="Scanner library load nahi hui. Internet check karein.";return;}
    try{
        deliveryScanner=new Html5Qrcode("deliveryReader");
        const cameras=await Html5Qrcode.getCameras();
        if(!cameras.length){status.innerText="Camera nahi mila.";return;}
        const back=cameras.find(c=>/back|rear|environment/i.test(c.label))||cameras[cameras.length-1];
        await deliveryScanner.start(back.id,{fps:15,qrbox:{width:250,height:150}},
            async function(decodedText){
                playScanBeep();
                document.getElementById("deliveryScanTicket").value=decodedText.trim();
                status.innerText="Barcode scanned. Vehicle search ho rahi hai...";
                await deliveryScanner.stop();
                document.getElementById("deliveryScanForm").submit();
            },function(error){});
        status.innerText="Back camera active. Barcode saamne rakhein.";
    }catch(e){status.innerText="Camera error: "+e;}
}
</script>
<h3>Vehicle Details</h3>
<div class="grid">
<div class="detail"><b>Ticket Number</b><br>{{'WITHOUT TICKET' if v['received_ticket_type'] == 'without_ticket' else v['ticket_number']}}</div>
<div class="detail"><b>Plate Number</b><br>{{v['plate_number']}}</div>
<div class="detail"><b>Plate Code</b><br>{{v['plate_code'] or '-'}}</div>
<div class="detail"><b>Emirate / Country</b><br>{{v['emirate']}}</div>
<div class="detail"><b>Plate Category</b><br>{{v['plate_category'] or '-'}}</div>
<div class="detail"><b>Car Type</b><br>{{v['car_type']}}</div>
<div class="detail"><b>Car Color</b><br>{{v['color'] or '-'}}</div>
<div class="detail"><b>Shift</b><br>{{v['shift'] or '-'}}</div>
</div>
<div class="detail"><b>Received Date & Time</b><br>{{v['received_time'].replace('T', ' ')[:16] if v['received_time'] else '-'}}</div>
<div class="detail"><b>Received By</b><br>{{v['received_staff_name'] or v['received_staff'] or '-'}}</div>
<hr>
<h3>Delivery Details</h3>
<form method="POST">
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
  message="Missing details: Identity Type select karein.";
  focus=document.getElementById("deliveryIdentityType");
 }else if(reason!=="normal_ticket" && !identityNumber){
  message="Missing details: Emirates ID, Passport, Licence ya Mobile Number enter karein.";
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

    while con.execute(
        "SELECT id FROM vehicles WHERE ticket_number=?",
        (str(number),)
    ).fetchone():
        number += 1

    return str(number)


@app.route("/", methods=["GET", "POST"])
def home():
    error = ""
    message = ""

    if request.method == "POST":
        con = database()
        user = con.execute(
            "SELECT * FROM users WHERE username=? AND active=1",
            (request.form["username"],)
        ).fetchone()
        con.close()

        if user and check_password_hash(user["password"], request.form["password"]):
            session["user"] = user["username"]
            session["role"] = user["role"]
            return redirect("/?ips_sound=login")
        error = "Incorrect username or password"

    con = database()
    staff = con.execute(
        "SELECT * FROM staff WHERE active=1 ORDER BY name"
    ).fetchall()

    all_staff = []
    if has_permission("manage_staff"):
        all_staff = con.execute("""
            SELECT staff.*, users.username
            FROM staff LEFT JOIN users ON staff.user_id=users.id
            WHERE COALESCE(staff.archived,0)=0
            ORDER BY staff.id DESC
        """).fetchall()

    managers = []
    if is_gm():
        managers = con.execute("""
            SELECT id, username, role, active, permissions
            FROM users
            WHERE role IN (
                'Operation Manager',
                'Security Manager',
                'Valet Parking Area Manager'
            )
            ORDER BY id DESC
        """).fetchall()

    archived_staff = []
    if has_permission("manage_staff"):
        archived_staff = con.execute("""
            SELECT staff.*, users.username
            FROM staff LEFT JOIN users ON staff.user_id=users.id
            WHERE COALESCE(staff.archived,0)=1
            ORDER BY staff.id DESC
        """).fetchall()


    staff_report = []
    if has_permission("view_reports") and has_permission("view_all_vehicles"):
        staff_report = con.execute("""
            SELECT s.name, s.focal_id,
            (SELECT COUNT(*) FROM vehicles v
             WHERE v.received_staff_id=s.id) AS received_count,
            (SELECT COUNT(*) FROM vehicles v
             WHERE v.delivery_staff_id=s.id) AS delivered_count,
            (SELECT COUNT(*) FROM vehicles v
             WHERE v.received_staff_id=s.id
             AND (v.delivery_time IS NULL OR v.delivery_time='')) AS pending_count
            FROM staff s
            ORDER BY s.name
        """).fetchall()

    q = request.args.get("q", "").strip()

    scope_sql = ""
    scope_params = []

    if session.get("role") != "staff" and not has_permission("view_all_vehicles"):
        scope_sql = " AND 1=0"

    if q:
        vehicles = con.execute("""
            SELECT * FROM vehicles
            WHERE 1=1
            """ + scope_sql + """
            AND (
                ticket_number LIKE ? OR plate_number LIKE ?
                OR plate_code LIKE ? OR emirate LIKE ?
                OR guest_name LIKE ? OR room_number LIKE ?
                OR parking_location LIKE ?
            )
            ORDER BY id DESC
        """, tuple(scope_params + ["%" + q + "%"] * 7)).fetchall()
    else:
        vehicles = con.execute(
            "SELECT * FROM vehicles WHERE 1=1" + scope_sql +
            " ORDER BY id DESC LIMIT 100",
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
        WHERE 1=1
    """ + scope_sql, tuple(scope_params)).fetchone()

    total_received = stats["total"] or 0
    parked_count = stats["parked"] or 0
    delivered_count = stats["delivered"] or 0

    next_ticket = get_next_ticket(con)
    con.close()

    scanned_ticket = request.args.get("new_ticket", "").strip()

    return render_template_string(
        PAGE,
        has_permission=has_permission,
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
        total_received=total_received,
        parked_count=parked_count,
        delivered_count=delivered_count,
        q=q,
        now=datetime.now().strftime("%Y-%m-%dT%H:%M"),
        emirates=[
            "Dubai", "Abu Dhabi", "Sharjah", "Ajman",
            "Umm Al Quwain", "Ras Al Khaimah", "Fujairah",
            "Qatar", "Oman", "Bahrain", "Kuwait"
        ],
        categories=["Private", "Taxi", "Limousine", "Commercial", "Other"],
        colors=["White", "Black", "Silver", "Grey", "Red", "Blue",
                "Brown", "Gold", "Green", "Other"],
        guests=["Room Guest", "Visitor", "Restaurant", "Club", "Mall", "Meeting", "Coffee Shop", "Other"]
    )




@app.route("/admin_accounts", methods=["GET"])
def admin_accounts():
    if session.get("role") != "GM":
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
    <p>Existing main GM account is separate. Maximum 3 additional Admin accounts.</p>
    <div class="panel">
    <h3>Admin Accounts: {{ admins|length }} / 3</h3>
    {% if admins|length < 3 %}
    <form method="POST" action="/add_admin_account">
    <input name="username" placeholder="New Admin Username" minlength="3" required>
    <input name="password" type="password" placeholder="New Admin Password (minimum 8 characters)" minlength="8" required>
    <input name="admin_password" type="password" placeholder="Existing GM password" required>
    <button type="submit">Create Admin Account</button>
    </form>
    {% else %}
    <p>All 3 additional Admin accounts have been created.</p>
    {% endif %}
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
    <input type="password" name="admin_password" placeholder="GM password" required>
    <button>Reset Password</button></form>
    <form method="POST" action="/toggle_admin_account/{{a['id']}}">
    <input type="password" name="admin_password" placeholder="GM password" required>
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
    if session.get("role") != "GM":
        return "Access denied. Main GM account only.", 403

    con = database()
    if not verify_admin_password(con):
        con.close()
        return "Incorrect GM password. <a href='/admin_accounts'>Back</a>", 403

    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")

    if len(username) < 3 or len(password) < 8:
        con.close()
        return "Username must be 3+ and password 8+ characters.", 400

    count = con.execute(
        "SELECT COUNT(*) AS total FROM users WHERE role='admin'"
    ).fetchone()["total"]

    if count >= 3:
        con.close()
        return "Maximum 3 additional Admin accounts reached.", 400

    try:
        con.execute("""
            INSERT INTO users (username, password, role, active, permissions)
            VALUES (?, ?, 'admin', 1, ?)
        """, (username, generate_password_hash(password), json.dumps({})))
        con.commit()
    except psycopg.IntegrityError:
        con.rollback()
        con.close()
        return "Username already exists. <a href='/admin_accounts'>Back</a>", 400
    except Exception:
        con.rollback()
        con.close()
        raise

    con.close()
    return redirect("/admin_accounts")


@app.route("/reset_admin_account/<int:user_id>", methods=["POST"])
def reset_admin_account(user_id):
    if session.get("role") != "GM":
        return "Access denied. Main GM account only.", 403

    password = request.form.get("password", "")
    if len(password) < 8:
        return "Password must be at least 8 characters.", 400

    con = database()
    if not verify_admin_password(con):
        con.close()
        return "Incorrect GM password.", 403

    con.execute("""
        UPDATE users SET password=?
        WHERE id=? AND role='admin'
    """, (generate_password_hash(password), user_id))
    con.commit()
    con.close()
    return redirect("/admin_accounts")


@app.route("/toggle_admin_account/<int:user_id>", methods=["POST"])
def toggle_admin_account(user_id):
    if session.get("role") != "GM":
        return "Access denied. Main GM account only.", 403

    con = database()
    if not verify_admin_password(con):
        con.close()
        return "Incorrect GM password.", 403

    con.execute("""
        UPDATE users
        SET active=CASE WHEN active=1 THEN 0 ELSE 1 END
        WHERE id=? AND role='admin'
    """, (user_id,))
    con.commit()
    con.close()
    return redirect("/admin_accounts")


MANAGER_ROLES = (
    "Operation Manager",
    "Security Manager",
    "Valet Parking Area Manager",
)

@app.route("/add_manager", methods=["POST"])
def add_manager():
    if not is_gm():
        return "Access denied. GM only.", 403

    con = database()
    if not verify_admin_password(con):
        con.close()
        return "Incorrect GM password. <a href='/'>Back</a>", 403

    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    role = request.form.get("role", "").strip()

    if len(username) < 3 or len(password) < 8 or role not in MANAGER_ROLES:
        con.close()
        return "Invalid details. Username 3+ and password 8+ characters required. <a href='/'>Back</a>", 400

    try:
        con.execute(
            """INSERT INTO users (username,password,role,active,permissions)
               VALUES (?,?,?,1,?)""",
            (username, generate_password_hash(password), role,
             json.dumps({"manage_staff": False}))
        )
        con.commit()
    except psycopg.IntegrityError:
        con.rollback()
        con.close()
        return "Username already exists. <a href='/'>Back</a>", 400
    except Exception:
        con.rollback()
        con.close()
        raise

    con.close()
    return redirect("/")


@app.route("/reset_manager_password/<int:user_id>", methods=["POST"])
def reset_manager_password(user_id):
    if not is_gm():
        return "Access denied. GM only.", 403

    password = request.form.get("password", "")
    if len(password) < 8:
        return "Password must be at least 8 characters. <a href='/'>Back</a>", 400

    con = database()
    if not verify_admin_password(con):
        con.close()
        return "Incorrect GM password. <a href='/'>Back</a>", 403

    con.execute(
        """UPDATE users SET password=?
           WHERE id=? AND role IN (
             'Operation Manager','Security Manager',
             'Valet Parking Area Manager'
           )""",
        (generate_password_hash(password), user_id)
    )
    con.commit()
    con.close()
    return redirect("/")


@app.route("/toggle_manager/<int:user_id>", methods=["POST"])
def toggle_manager(user_id):
    if not is_gm():
        return "Access denied. GM only.", 403

    con = database()
    if not verify_admin_password(con):
        con.close()
        return "Incorrect GM password. <a href='/'>Back</a>", 403

    con.execute(
        """UPDATE users SET active=CASE WHEN active=1 THEN 0 ELSE 1 END
           WHERE id=? AND role IN (
             'Operation Manager','Security Manager',
             'Valet Parking Area Manager'
           )""",
        (user_id,)
    )
    con.commit()
    con.close()
    return redirect("/")


@app.route("/toggle_manager_staff/<int:user_id>", methods=["POST"])
def toggle_manager_staff(user_id):
    if not is_gm():
        return "Access denied. GM only.", 403

    con = database()
    if not verify_admin_password(con):
        con.close()
        return "Incorrect GM password. <a href='/'>Back</a>", 403

    manager = con.execute(
        """SELECT permissions FROM users
           WHERE id=? AND role IN (
             'Operation Manager','Security Manager',
             'Valet Parking Area Manager'
           )""",
        (user_id,)
    ).fetchone()

    if manager:
        try:
            permissions = json.loads(manager["permissions"] or "{}")
            if not isinstance(permissions, dict):
                permissions = {}
        except (TypeError, ValueError):
            permissions = {}

        permissions["manage_staff"] = not (
            permissions.get("manage_staff") is True
        )
        con.execute(
            "UPDATE users SET permissions=? WHERE id=?",
            (json.dumps(permissions), user_id)
        )
        con.commit()

    con.close()
    return redirect("/")




@app.route("/toggle_manager_permission/<int:user_id>/<permission>", methods=["POST"])
def toggle_manager_permission(user_id, permission):
    if not is_gm():
        return "Access denied. GM only.", 403

    allowed_permissions = (
        "operate", "view_all_vehicles",
        "view_reports", "manage_staff"
    )
    if permission not in allowed_permissions:
        return "Invalid permission.", 400

    con = database()
    if not verify_admin_password(con):
        con.close()
        return "Incorrect GM password. <a href='/'>Back</a>", 403

    manager = con.execute(
        """SELECT role, permissions FROM users
           WHERE id=? AND role IN (
             'Operation Manager','Security Manager',
             'Valet Parking Area Manager'
           )""",
        (user_id,)
    ).fetchone()

    if not manager:
        con.close()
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
        permission,
        defaults.get(manager["role"], {}).get(permission, False)
    )
    permissions_data[permission] = not (current is True)

    con.execute(
        "UPDATE users SET permissions=? WHERE id=?",
        (json.dumps(permissions_data), user_id)
    )
    con.commit()
    con.close()
    return redirect("/")

@app.route("/add_staff", methods=["POST"])
def add_staff():
    if not can_manage_staff():
        return "Access denied. Admin only.", 403

    con = database()
    if not verify_staff_manager_password(con):
        con.close()
        return "Incorrect Admin password. <a href='/'>Back</a>", 403

    name = request.form.get("name", "").strip()
    focal_id = request.form.get("focal_id", "").strip()
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")

    if not name or not focal_id or len(username) < 3 or len(password) < 8:
        con.close()
        return "Check staff details. Username must be 3+ and password 8+ characters. <a href='/'>Back</a>"

    try:
        cur = con.execute(
            "INSERT INTO users (username,password,role,active) VALUES (?,?,?,1)",
            (username, generate_password_hash(password), "staff")
        )
        con.execute(
            "INSERT INTO staff (focal_id,name,active,user_id,archived) VALUES (?,?,1,?,0)",
            (focal_id, name, cur.lastrowid)
        )
        con.commit()
    except psycopg.IntegrityError:
        con.rollback()
        con.close()
        return "Username or Focal ID already exists. <a href='/'>Back</a>"
    except Exception:
        con.rollback()
        con.close()
        raise

    con.close()
    return redirect("/")


@app.route("/edit_staff/<int:staff_id>", methods=["POST"])
def edit_staff(staff_id):
    if not can_manage_staff():
        return "Access denied. Admin only.", 403

    name = request.form.get("name", "").strip()
    focal_id = request.form.get("focal_id", "").strip()
    if not name or not focal_id:
        return "Name and Focal ID are required. <a href='/'>Back</a>"

    con = database()
    if not verify_staff_manager_password(con):
        con.close()
        return "Incorrect Admin password. <a href='/'>Back</a>", 403

    try:
        con.execute(
            "UPDATE staff SET name=?, focal_id=? WHERE id=? AND archived=0",
            (name, focal_id, staff_id)
        )
        con.commit()
    except psycopg.IntegrityError:
        con.rollback()
        con.close()
        return "This Focal ID is already in use. <a href='/'>Back</a>"
    except Exception:
        con.rollback()
        con.close()
        raise

    con.close()
    return redirect("/")


@app.route("/update_staff_username/<int:staff_id>", methods=["POST"])
def update_staff_username(staff_id):
    if not can_manage_staff():
        return "Access denied. Admin only.", 403

    username = request.form.get("username", "").strip()
    if len(username) < 3 or len(username) > 50:
        return "Username must be 3 to 50 characters. <a href='/'>Back</a>"

    con = database()
    if not verify_staff_manager_password(con):
        con.close()
        return "Incorrect Admin password. <a href='/'>Back</a>", 403

    try:
        staff = con.execute(
            "SELECT user_id FROM staff WHERE id=? AND archived=0",
            (staff_id,)
        ).fetchone()
        if not staff or not staff["user_id"]:
            con.close()
            return "Staff account not found. <a href='/'>Back</a>"

        con.execute(
            "UPDATE users SET username=? WHERE id=? AND role='staff'",
            (username, staff["user_id"])
        )
        con.commit()
    except psycopg.IntegrityError:
        con.rollback()
        con.close()
        return "This username is already in use. <a href='/'>Back</a>"
    except Exception:
        con.rollback()
        con.close()
        raise

    con.close()
    return redirect("/")


@app.route("/reset_staff_password/<int:staff_id>", methods=["POST"])
def reset_staff_password(staff_id):
    if not can_manage_staff():
        return "Access denied. Admin only.", 403

    password = request.form.get("password", "")
    if len(password) < 8:
        return "Password must be at least 8 characters. <a href='/'>Back</a>"

    con = database()
    if not verify_staff_manager_password(con):
        con.close()
        return "Incorrect Admin password. <a href='/'>Back</a>", 403

    staff = con.execute(
        "SELECT user_id FROM staff WHERE id=? AND archived=0",
        (staff_id,)
    ).fetchone()
    if not staff or not staff["user_id"]:
        con.close()
        return "Staff account not found. <a href='/'>Back</a>"

    con.execute(
        "UPDATE users SET password=? WHERE id=? AND role='staff'",
        (generate_password_hash(password), staff["user_id"])
    )
    con.commit()
    con.close()
    return redirect("/")


@app.route("/toggle_staff/<int:staff_id>", methods=["POST"])
def toggle_staff(staff_id):
    if not can_manage_staff():
        return "Access denied. Admin only.", 403

    con = database()
    if not verify_staff_manager_password(con):
        con.close()
        return "Incorrect Admin password. <a href='/'>Back</a>", 403

    staff = con.execute(
        "SELECT * FROM staff WHERE id=? AND archived=0",
        (staff_id,)
    ).fetchone()
    if not staff:
        con.close()
        return "Staff account not found. <a href='/'>Back</a>"

    status = 0 if staff["active"] else 1
    con.execute("UPDATE staff SET active=? WHERE id=?", (status, staff_id))
    if staff["user_id"]:
        con.execute(
            "UPDATE users SET active=? WHERE id=? AND role='staff'",
            (status, staff["user_id"])
        )
    con.commit()
    con.close()
    return redirect("/")


@app.route("/remove_staff/<int:staff_id>", methods=["POST"])
def remove_staff(staff_id):
    if not can_manage_staff():
        return "Access denied. Admin only.", 403

    con = database()
    if not verify_staff_manager_password(con):
        con.close()
        return "Incorrect Admin password. <a href='/'>Back</a>", 403

    staff = con.execute(
        "SELECT user_id FROM staff WHERE id=? AND archived=0",
        (staff_id,)
    ).fetchone()
    if not staff:
        con.close()
        return "Staff account not found. <a href='/'>Back</a>"

    con.execute(
        "UPDATE staff SET active=0, archived=1 WHERE id=?",
        (staff_id,)
    )
    if staff["user_id"]:
        con.execute(
            "UPDATE users SET active=0 WHERE id=? AND role='staff'",
            (staff["user_id"],)
        )
    con.commit()
    con.close()
    return redirect("/")


@app.route("/restore_staff/<int:staff_id>", methods=["POST"])
def restore_staff(staff_id):
    if not can_manage_staff():
        return "Access denied. Admin only.", 403

    con = database()
    if not verify_staff_manager_password(con):
        con.close()
        return "Incorrect Admin password. <a href='/'>Back</a>", 403

    staff = con.execute(
        "SELECT user_id FROM staff WHERE id=? AND archived=1",
        (staff_id,)
    ).fetchone()
    if not staff:
        con.close()
        return "Archived staff not found. <a href='/'>Back</a>"

    con.execute(
        "UPDATE staff SET active=1, archived=0 WHERE id=?",
        (staff_id,)
    )
    if staff["user_id"]:
        con.execute(
            "UPDATE users SET active=1 WHERE id=? AND role='staff'",
            (staff["user_id"],)
        )
    con.commit()
    con.close()
    return redirect("/")


@app.route("/ticket_setting", methods=["POST"])
def ticket_setting():
    if not is_gm():
        return redirect("/")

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


@app.route("/receive", methods=["POST"])
def receive():
    if not session.get("user"):
        return redirect("/")
    if not has_permission("operate"):
        return "Access denied. You do not have vehicle receiving permission.", 403

    con = database()
    try:
        received_by = request.form.get("received_staff_id", "")

        if session.get("role") == "staff":
            current_staff_id = get_current_staff_id(con)
            if current_staff_id is None:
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
            return "Please select an active staff member. <a href='/'>Back</a>"

        ticket_type = request.form.get("received_ticket_type", "with_ticket")
        if ticket_type not in ("with_ticket", "without_ticket"):
            return "Invalid receiving type. <a href='/'>Back</a>"

        ticket = request.form.get("ticket_number", "").strip()
        suggested = get_next_ticket(con)

        if ticket_type == "with_ticket":
            if not ticket:
                return "Ticket number required. <a href='/'>Back</a>"

            exists = con.execute(
                "SELECT id FROM vehicles WHERE ticket_number=?",
                (ticket,)
            ).fetchone()
            if exists:
                return "This ticket number already exists. <a href='/'>Back</a>"
        else:
            ticket = "WT-" + datetime.now().strftime("%Y%m%d%H%M%S%f")
            while con.execute(
                "SELECT id FROM vehicles WHERE ticket_number=?",
                (ticket,)
            ).fetchone():
                ticket = "WT-" + datetime.now().strftime("%Y%m%d%H%M%S%f")

        received_time = datetime.now().strftime("%Y-%m-%dT%H:%M")
        staff_name = staff["name"] if staff else "Self-Parked by Guest"
        received_by_type = "staff" if staff else "self"

        con.execute("""
            INSERT INTO vehicles (
                ticket_number, plate_number, plate_code, emirate,
                plate_category, car_type, color, shift, guest_type,
                received_time, received_staff_id, received_staff_name,
                received_focal_id, remarks, guest_name, room_number,
                parking_location, received_ticket_type, received_by_type
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            ticket,
            request.form.get("plate_number", "").strip(),
            request.form.get("plate_code", "").strip(),
            request.form.get("emirate", ""),
            request.form.get("plate_category", ""),
            request.form.get("car_type", "").strip(),
            request.form.get("color", ""),
            request.form.get("shift", "Morning"),
            request.form.get("guest_type", ""),
            received_time,
            staff["id"] if staff else None,
            staff_name,
            staff["focal_id"] if staff else None,
            request.form.get("remarks", "").strip(),
            request.form.get("guest_name", "").strip(),
            request.form.get("room_number", "").strip(),
            request.form.get("parking_location", "").strip(),
            ticket_type,
            received_by_type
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

        con.commit()
        return redirect("/")
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.route("/deliver/<int:vehicle_id>", methods=["GET", "POST"])
def deliver(vehicle_id):
    if not session.get("user"):
        return redirect("/")

    if not has_permission("operate"):
        return "Access denied. You do not have vehicle delivery permission.", 403

    con = database()
    vehicle = con.execute(
        "SELECT * FROM vehicles WHERE id=?", (vehicle_id,)
    ).fetchone()

    if not vehicle:
        con.close()
        return "Vehicle not found"



    if vehicle["delivery_time"]:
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

        if delivery_reason not in ("normal_ticket", "missing_ticket", "without_ticket"):
            con.close()
            return "Please select a valid ticket status. <a href='/'>Back</a>"

        if delivery_reason != "normal_ticket":
            if identity_type not in ("emirates_id", "passport", "driving_licence", "mobile"):
                con.close()
                return "Please select an identity type. <a href='/'>Back</a>"
            if not identity_number:
                con.close()
                return "Identity number or mobile number is required. <a href='/'>Back</a>"
            if identity_type == "mobile":
                allowed_codes = ("+971", "+92", "+966", "+91", "+968", "+973", "+974", "+965", "+44", "+1")
                if country_code not in allowed_codes:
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
                    con.close()
                    return "Please enter a valid mobile number. <a href='/'>Back</a>"
                identity_number = delivery_mobile

        selected = None
        receiver_name = ""
        focal_id = None
        staff_id = None

        if receiver_type == "staff":
            staff_id = request.form.get("delivery_staff_id", "")
            selected = con.execute(
                "SELECT * FROM staff WHERE id=? AND active=1",
                (staff_id,)
            ).fetchone()
            if not selected:
                con.close()
                return "Please select an active staff member. <a href='/'>Back</a>"
            receiver_name = selected["name"]
            focal_id = selected["focal_id"]

        elif receiver_type == "guest":
            receiver_name = request.form.get("guest_receiver_name", "").strip()
            if not receiver_name:
                con.close()
                return "Guest name is required. <a href='/'>Back</a>"

        elif receiver_type == "self":
            receiver_name = "Self-Collected by Guest"

        else:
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
                delivery_remarks=?
            WHERE id=? AND delivery_time IS NULL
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
            vehicle_id
        ))

        if cur.rowcount != 1:
            con.rollback()
            con.close()
            return "Delivery could not be completed. Please refresh and check the vehicle status. <a href='/'>Back</a>", 409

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
                    'remarks', ?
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
            session.get("user", "")
        ))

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




@app.route("/guest_checkout", methods=["GET", "POST"])
def guest_checkout():
    if not session.get("user"):
        return redirect("/")

    con = database()

    if request.method == "POST":
        guest_name = request.form.get("guest_name", "").strip()
        room = request.form.get("room_number", "").strip()
        remarks = request.form.get("remarks", "").strip()

        if not guest_name and not room:
            con.close()
            return "Guest Name or Room Number required. <a href='/guest_checkout'>Back</a>", 400

        match_name = bool(guest_name)
        if not guest_name:
            guest_name = "Guest in Room " + room

        date = request.form.get("checkout_date", "").strip()
        time_value = request.form.get("checkout_time", "").strip()
        hour, minute = time_value.split(":", 1) if ":" in time_value else ("", "")

        if not date or not hour or not minute:
            con.close()
            return "Check-Out date and time required. <a href='/guest_checkout'>Back</a>", 400

        staff_name = session.get("user", "Unknown")
        if session.get("role") == "staff":
            staff_id = get_current_staff_id(con)
            if staff_id is None:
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

        con.execute(sql, tuple(params))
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

    if not has_permission("view_reports"):
        con.close()
        return "Access denied. You do not have report permission.", 403

    vehicle_scope = ""
    scope_params = []

    if session.get("role") == "staff":
        staff_id = get_current_staff_id(con)
        if staff_id is None:
            con.close()
            return "Staff account is not linked to an active staff record.", 403
        vehicle_scope = " AND received_staff_id=?"
        scope_params = [staff_id]

    elif not has_permission("view_all_vehicles"):
        vehicle_scope = " AND 1=0"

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

    if not has_permission("view_reports"):
        return "Access denied. You do not have export permission.", 403

    con = database()
    scope_sql = ""
    scope_params = []

    if session.get("role") == "staff":
        staff_id = get_current_staff_id(con)
        if staff_id is None:
            con.close()
            return "Staff account is not linked to an active staff record.", 403
        scope_sql = " WHERE received_staff_id=?"
        scope_params = [staff_id]
    elif not has_permission("view_all_vehicles"):
        scope_sql = " WHERE 1=0"

    data = con.execute("""
        SELECT ticket_number, plate_number, plate_code, emirate,
               car_type, color, received_time, received_staff_name,
               delivery_time, delivery_staff_name, guest_status
        FROM vehicles
    """ + scope_sql + " ORDER BY CASE WHEN delivery_time IS NULL OR delivery_time = '' THEN 0 ELSE 1 END, id DESC", tuple(scope_params)).fetchall()
    con.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Ticket", "Plate Number", "Plate Code", "Emirate",
        "Car Type", "Color", "Received Time", "Received By",
        "Delivery Time", "Delivered By", "Status"
    ])

    for v in data:
        writer.writerow([
            v["ticket_number"], v["plate_number"], v["plate_code"],
            v["emirate"], v["car_type"], v["color"],
            v["received_time"], v["received_staff_name"],
            v["delivery_time"], v["delivery_staff_name"],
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

    from io import BytesIO
    from xml.sax.saxutils import escape
    from flask import make_response
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.enums import TA_CENTER
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

    if not has_permission("view_reports"):
        return "Access denied. You do not have export permission.", 403

    con = database()
    scope_sql = ""
    scope_params = []

    if session.get("role") == "staff":
        staff_id = get_current_staff_id(con)
        if staff_id is None:
            con.close()
            return "Staff account is not linked to an active staff record.", 403
        scope_sql = " WHERE received_staff_id=?"
        scope_params = [staff_id]
    elif not has_permission("view_all_vehicles"):
        scope_sql = " WHERE 1=0"

    records = con.execute("""
        SELECT ticket_number, plate_number, plate_code, emirate,
               car_type, received_time, received_staff_name,
               delivery_time, delivery_staff_name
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
        "Delivery Time", "Delivered By", "Status"
    ]

    table_data = [[Paragraph(x, cell_style) for x in headers]]

    for v in records:
        values = [
            v["ticket_number"], v["plate_number"], v["plate_code"],
            v["emirate"], v["car_type"], v["received_time"],
            v["received_staff_name"], v["delivery_time"] or "Pending",
            v["delivery_staff_name"] or "-",
            "Delivered" if v["delivery_time"] else "Pending"
        ]
        table_data.append([
            Paragraph(escape(str(x or "-")), cell_style) for x in values
        ])

    report_table = Table(
        table_data,
        colWidths=[65, 48, 38, 62, 65, 88, 75, 88, 75, 55],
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
    <p>USB / Bluetooth scanner se ticket scan karein ya number likhein.</p>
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
        if(!value){alert("Ticket Number enter karein");return;}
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
    if(!value){alert("Ticket number ya number plate enter karein.");return;}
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
            status.innerText="Scanner library load nahi hui. Internet check karein.";return;
        }
        try{
            scanner=new Html5Qrcode("reader");
            const cameras=await Html5Qrcode.getCameras();
            if(!cameras.length){status.innerText="Camera nahi mila.";return;}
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
            status.innerText="Camera active. Barcode saamne rakhein.";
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

    from urllib.parse import quote

    ticket = request.form.get("ticket", "").strip()
    if not ticket:
        return redirect("/scan")

    con = database()
    scope_sql = ""
    scope_params = []

    if session.get("role") != "staff" and not has_permission("view_all_vehicles"):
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

<button class="sound" type="button" onclick="playErrorSound()">&#9654; &nbsp; PLAY ERROR SOUND</button>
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
<p class="message">Ticket number ya number plate check karein. Barcode dobara scan karein ya number plate se search karein.</p>

<button class="sound" type="button" onclick="playErrorSound()">&#9654; &nbsp; PLAY ERROR SOUND</button>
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

        if session.get("role") != "staff" and not has_permission("view_all_vehicles"):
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
            "SELECT * FROM vehicles WHERE " + where_sql +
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
        status.innerText="Scanner library load nahi hui. Internet check karein.";
        return;
    }
    try{
        barcodeSearchScanner=new Html5Qrcode("barcodeSearchReader");
        const cameras=await Html5Qrcode.getCameras();
        if(!cameras.length){
            status.innerText="Mobile camera nahi mila.";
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
        status.innerText="Back camera active. Ticket barcode ya QR code scan karein.";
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
            {% if not v['delivery_time'] %}
              <a class="action" href="/deliver/{{v['id']}}">OPEN DELIVERY</a>
            {% else %}
              <a class="action" href="/?q={{'WITHOUT TICKET' if v['received_ticket_type'] == 'without_ticket' else v['ticket_number']}}">VIEW RECORD</a>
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
    return render_template_string(page, mode=mode, term=term, results=results)


@app.route("/clear_vehicle_data", methods=["GET", "POST"])
def clear_vehicle_data():
    if not is_gm():
        return "Access denied. Admin only.", 403

    message = ""
    if request.method == "POST":
        con = database()
        admin = con.execute(
            "SELECT * FROM users WHERE username=? AND role IN ('admin','GM') AND active=1",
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
            <h2>Vehicle records cleared successfully.</h2>
            <p>Admin and staff accounts were preserved.</p>
            <a href="/">Back to Dashboard</a>
            """
        con.close()

    page = """
    <!DOCTYPE html><html><head>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Clear Vehicle Data</title></head>
    <body style="font-family:Arial;background:#eef2f7;padding:15px">
    <div style="background:white;padding:18px;border-radius:10px;max-width:500px;margin:auto">
    <h2>Clear Old Vehicle Data</h2>
    <p>This will permanently delete vehicle records only. Staff accounts,
    admin account and settings will remain.</p>
    <p style="color:red"><b>This action cannot be undone from the app.</b></p>
    <p style="color:red">{{message}}</p>
    <form method="POST">
    <label>Enter Admin Password</label>
    <input type="password" name="password" required
    style="box-sizing:border-box;width:100%;padding:12px;margin:8px 0">
    <label>Type CLEAR VEHICLES to confirm</label>
    <input name="confirmation" required
    style="box-sizing:border-box;width:100%;padding:12px;margin:8px 0">
    <button style="width:100%;padding:13px;background:#b91c1c;color:white;border:0">
    CONFIRM CLEAR VEHICLE DATA</button>
    </form>
    <p><a href="/">Cancel / Dashboard</a></p>
    </div></body></html>
    """
    return render_template_string(page, message=message)


@app.route("/logout")
def logout():
    session.clear()
    return redirect("/")


setup()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=False)
