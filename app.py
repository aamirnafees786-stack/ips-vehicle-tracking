
from flask import Flask, request, redirect, session, render_template_string
import sqlite3
import os
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime

app = Flask(__name__)
app.secret_key = "IPS_Vehicle_Tracking_2026"
DB = "ips_vehicle.db"

def automatic_daily_backup(response):
    try:
        os.makedirs("backups", exist_ok=True)
        today = datetime.now().strftime("%Y-%m-%d")
        backup_file = os.path.join(
            "backups", "IPS_Vehicle_" + today + ".db"
        )

        if not os.path.exists(backup_file):
            source = sqlite3.connect(DB, timeout=30)
            destination = sqlite3.connect(backup_file)
            try:
                source.backup(destination)
            finally:
                destination.close()
                source.close()

            print("Daily database backup saved:", backup_file)

    except Exception as e:
        print("Backup error:", e)

    return response


@app.after_request
def run_automatic_backup(response):
    return automatic_daily_backup(response)




def database():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con


def setup():
    con = database()

    con.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE,
            password TEXT,
            role TEXT,
            active INTEGER DEFAULT 1
        )
    """)

    con.execute("""
        CREATE TABLE IF NOT EXISTS staff (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            focal_id TEXT UNIQUE,
            name TEXT,
            active INTEGER DEFAULT 1,
            user_id INTEGER
        )
    """)

    con.execute("""
        CREATE TABLE IF NOT EXISTS locations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE
        )
    """)

    con.execute("""
        CREATE TABLE IF NOT EXISTS vehicles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_number TEXT,
            plate_number TEXT,
            plate_code TEXT,
            emirate TEXT,
            plate_category TEXT,
            car_type TEXT,
            color TEXT,
            shift TEXT,
            guest_type TEXT,
            received_time TEXT,
            received_staff_id INTEGER,
            received_staff_name TEXT,
            received_focal_id TEXT,
            delivery_time TEXT,
            delivery_staff_id INTEGER,
            delivery_staff_name TEXT,
            delivery_focal_id TEXT,
            remarks TEXT,
            guest_status TEXT DEFAULT 'Unrated'
        )
    """)

    vehicle_columns = [r["name"] for r in con.execute(
        "PRAGMA table_info(vehicles)"
    ).fetchall()]
    new_columns = {
        "guest_name": "TEXT",
        "room_number": "TEXT",
        "parking_location": "TEXT"
    }
    for column, definition in new_columns.items():
        if column not in vehicle_columns:
            con.execute(
                f"ALTER TABLE vehicles ADD COLUMN {column} {definition}"
            )

    con.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            name TEXT PRIMARY KEY,
            value TEXT
        )
    """)

    columns = [r["name"] for r in con.execute(
        "PRAGMA table_info(staff)"
    ).fetchall()]
    if "user_id" not in columns:
        con.execute("ALTER TABLE staff ADD COLUMN user_id INTEGER")

    if not con.execute(
        "SELECT id FROM users WHERE username='admin'"
    ).fetchone():
        con.execute(
            "INSERT INTO users (username,password,role) VALUES (?,?,?)",
            ("admin", generate_password_hash("Admin@12345"), "admin")
        )

    con.execute(
        "INSERT OR IGNORE INTO locations (name) VALUES ('Main Hotel')"
    )
    con.execute(
        "INSERT OR IGNORE INTO settings (name,value) VALUES ('next_ticket','1')"
    )

    con.commit()
    con.close()


PAGE = """
<!DOCTYPE html>
<html>
<head>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>IPS Vehicle Tracking</title>

<style>
*{box-sizing:border-box}
body{
    font-family:Arial,sans-serif;
    background:#edf2f8;
    margin:0;
    padding:15px;
    color:#26364a;
}
.box{
    background:#fff;
    padding:24px;
    border-radius:16px;
    max-width:1200px;
    margin:18px auto;
    box-shadow:0 5px 25px rgba(20,43,70,.09);
}
h2{
    background:#102b4e;
    color:white;
    margin:-24px -24px 22px;
    padding:25px 20px;
    border-radius:16px 16px 0 0;
    font-size:23px;
    letter-spacing:.5px;
}
h3{
    color:#15395f;
    font-size:18px;
    margin:25px 0 14px;
    padding:0 0 10px 11px;
    border-left:4px solid #2580c5;
    border-bottom:1px solid #e5ebf2;
}
hr{
    border:0;
    border-top:1px solid #e5ebf2;
    margin:25px 0;
}
label{
    display:block;
    color:#344b63;
    font-size:13px;
    font-weight:bold;
    margin-top:8px;
}
input,select,textarea,button{
    width:100%;
    box-sizing:border-box;
    padding:12px;
    margin:6px 0;
    border:1px solid #d4deea;
    border-radius:8px;
    font-size:15px;
}
input:focus,select:focus,textarea:focus{
    outline:none;
    border-color:#2580c5;
    box-shadow:0 0 0 3px rgba(37,128,197,.12);
}
button{
    background:#123b66;
    color:white;
    border:0;
    font-weight:bold;
    cursor:pointer;
    transition:.2s;
}
button:hover{background:#1d568b}
a{color:#17649d;text-decoration:none;font-weight:600}
a:hover{text-decoration:underline}
.grid{
    display:grid;
    grid-template-columns:repeat(2,minmax(0,1fr));
    gap:12px;
}
.stats{
    display:grid;
    grid-template-columns:repeat(3,minmax(0,1fr));
    gap:15px;
    margin:22px 0;
}
.stat{
    background:linear-gradient(140deg,#eaf2fb,#f5f8fc);
    border:1px solid #dce7f3;
    padding:19px 12px;
    border-radius:13px;
    text-align:center;
    color:#52677d;
    font-size:13px;
    font-weight:bold;
}
.stat strong{
    display:block;
    font-size:30px;
    color:#123b66;
    margin-top:9px;
}
.stat:nth-child(2){
    background:linear-gradient(140deg,#fff4dc,#fffaf0);
    border-color:#f2dfb8;
}
.stat:nth-child(2) strong{color:#a66a08}
.stat:nth-child(3){
    background:linear-gradient(140deg,#e1f5eb,#f3fbf6);
    border-color:#ccebd9;
}
.stat:nth-child(3) strong{color:#18804b}
.small{font-size:12px;color:#718096}
.tablewrap{
    overflow-x:auto;
    border:1px solid #e1e8f0;
    border-radius:10px;
    margin:12px 0 20px;
}
table{
    width:100%;
    border-collapse:collapse;
    font-size:13px;
    min-width:650px;
    background:white;
}
td,th{
    border-bottom:1px solid #e8edf3;
    padding:11px 9px;
    text-align:left;
    vertical-align:top;
}
th{
    background:#15395f;
    color:white;
    font-size:12px;
    white-space:nowrap;
}
tr:nth-child(even){background:#f7f9fc}
tr:hover{background:#edf5fc}
td a{
    display:inline-block;
    padding:6px 9px;
    background:#e8f1fb;
    border-radius:6px;
    margin:2px;
}
a[href*="clear_vehicle_data"]{
    display:inline-block;
    color:#a52b2b;
    background:#fff0f0;
    border:1px solid #f2cccc;
    border-radius:8px;
    padding:10px 13px;
    margin:5px 0 12px;
}
a[href="/logout"]{
    float:right;
    background:#fff0f0;
    color:#a52b2b;
    padding:8px 13px;
    border-radius:7px;
}
a[href="/scan"] button{
    background:#17649d;
}
@media(max-width:650px){
    body{padding:7px}
    .box{padding:14px;margin:7px auto;border-radius:12px}
    h2{margin:-14px -14px 18px;padding:21px 14px;font-size:20px}
    .stats{grid-template-columns:repeat(2,minmax(0,1fr));gap:9px}
    .stat{padding:15px 7px;font-size:12px}
    .stat strong{font-size:25px}
    .grid{grid-template-columns:1fr;gap:5px}
    h3{font-size:17px}
}
</style>

</head>
<body>
<div class="box">
<h2>IPS Vehicle Tracking System</h2>

{% if error %}<p style="color:red">{{error}}</p>{% endif %}
{% if message %}<p style="color:green">{{message}}</p>{% endif %}

{% if not session.get('user') %}
<form method="POST" action="/">
<input name="username" placeholder="Username" required>
<input name="password" type="password" placeholder="Password" required>
<button>Login</button>
</form>
{% else %}

<p>Welcome <b>{{session['user']}}</b> | Role: {{session['role']}}</p>
<a href="/scan"><button type="button">CENTRAL BARCODE SCANNER</button></a>
<a href="/logout">Logout</a>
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
<input name="ticket_number" id="receiveTicket" value="{{scanned_ticket or next_ticket}}" required>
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

{% if session['role'] == 'admin' %}
<hr>
<h3>Ticket Number Settings</h3>
<form method="POST" action="/ticket_setting">
<label>Set next suggested Ticket Number</label>
<input name="next_ticket" type="number" min="1" value="{{next_ticket}}" required>
<button>Save Ticket Number</button>
</form>

<hr>
<h3>Staff Management</h3>
<p><a href="/clear_vehicle_data">ADMIN: CLEAR OLD VEHICLE DATA</a></p>
<form method="POST" action="/add_staff">
<input name="name" placeholder="Staff Full Name" required>
<input name="focal_id" placeholder="Focal ID" required>
<input name="username" placeholder="Staff Username" required>
<input name="password" type="password" placeholder="Staff Password" required>
<button>Add Staff</button>
</form>

<div class="tablewrap">
<table>
<tr><th>Staff</th><th>Username</th><th>Status</th><th>Action</th></tr>
{% for s in all_staff %}
<tr>
<td>{{s['name']}}<br>{{s['focal_id']}}</td>
<td>{{s['username'] or ''}}</td>
<td>{{'Active' if s['active'] else 'Inactive'}}</td>
<td><a href="/toggle_staff/{{s['id']}}">Change Status</a></td>
</tr>
{% endfor %}
</table>
</div>
{% endif %}

<hr>

{% if session['role'] == 'admin' %}
<hr>
<h3>Staff-wise Vehicle Report</h3>
<div class="tablewrap">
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
{% endif %}
<a href="/scan">Ticket Barcode / QR Scanner</a><br><a href="/reports">Daily & Monthly Reports</a><br><a href="/export_excel">Download Excel Report</a><br><a href="/export_pdf">Download PDF Report</a><hr>
<h3>Vehicle Search</h3>
<form method="GET" action="/">
<input name="q" value="{{q}}" placeholder="Search Ticket, Plate Number, Plate Code or Emirate">
<button>Search</button>
</form>

<h3>Vehicle Records</h3>
<div class="tablewrap">
<table>
<tr>
<th>Ticket</th><th>Vehicle</th><th>Received</th><th>Received By</th>
<th>Delivery</th><th>Retrieved By</th><th>Status</th><th>Action</th>
</tr>
{% for v in vehicles %}
<tr>
<td>{{v['ticket_number']}}</td>
<td>{{v['plate_number']}} {{v['plate_code']}}<br>{{v['emirate']}}<br>{{v['car_type']}} / {{v['color']}}<br>Guest: {{v['guest_name'] or '-'}}<br>Room: {{v['room_number'] or '-'}}<br>Parking: {{v['parking_location'] or '-'}}</td>
<td>{{v['received_time'].replace('T', ' ')[:16] if v['received_time'] else '-'}}</td>
<td>{{v['received_staff_name']}}<br>{{v['received_focal_id']}}</td>
<td>{{v['delivery_time'].replace('T', ' ')[:16] if v['delivery_time'] else 'Pending'}}</td>
<td>{{v['delivery_staff_name'] or '-'}}</td>
<td>
{% if v['delivery_time'] %}Delivered{% else %}Pending{% endif %}
{% if session['role']=='admin' %}<br>Guest: {{v['guest_status']}}{% endif %}
</td>
<td>
{% if not v['delivery_time'] %}
<a href="/deliver/{{v['id']}}">Deliver</a>
{% else %}
{{v['hours']}} hours
{% endif %}
</td>
</tr>
{% endfor %}
</table>
</div>

{% endif %}
</div>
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
body{font-family:Arial;background:#eef2f7;margin:0;padding:12px;color:#172033}
.box{background:white;padding:16px;border-radius:12px;max-width:650px;margin:15px auto;box-shadow:0 2px 10px #ccc}
h2,h3{color:#12345a}
input,select,button{width:100%;box-sizing:border-box;padding:12px;margin:7px 0;border:1px solid #bbb;border-radius:7px;font-size:16px}
button{background:#12345a;color:white;border:0;font-weight:bold}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.detail{background:#f1f5f9;padding:10px;border-radius:7px;margin:5px 0}
label{font-weight:bold}
.small{font-size:12px;color:#555}
@media(max-width:520px){.grid{grid-template-columns:1fr}}
a{color:#075da8}
</style>
</head>
<body>
<div class="box">
<h2>IPS Vehicle Delivery</h2>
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
async function startDeliveryScanner(){
    const status=document.getElementById("deliveryScanStatus");
    if(!window.Html5Qrcode){status.innerText="Scanner library load nahi hui. Internet check karein.";return;}
    try{
        deliveryScanner=new Html5Qrcode("deliveryReader");
        const cameras=await Html5Qrcode.getCameras();
        if(!cameras.length){status.innerText="Camera nahi mila.";return;}
        const back=cameras.find(c=>/back|rear|environment/i.test(c.label))||cameras[cameras.length-1];
        await deliveryScanner.start(back.id,{fps:15,qrbox:{width:250,height:150}},
            async function(decodedText){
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
<div class="detail"><b>Ticket Number</b><br>{{v['ticket_number']}}</div>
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
            return redirect("/")
        error = "Incorrect username or password"

    con = database()
    staff = con.execute(
        "SELECT * FROM staff WHERE active=1 ORDER BY name"
    ).fetchall()

    all_staff = []
    if session.get("role") == "admin":
        all_staff = con.execute("""
            SELECT staff.*, users.username
            FROM staff LEFT JOIN users ON staff.user_id=users.id
            ORDER BY staff.id DESC
        """).fetchall()


    staff_report = []
    if session.get("role") == "admin":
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
    if q:
        vehicles = con.execute("""
            SELECT * FROM vehicles
            WHERE ticket_number LIKE ? OR plate_number LIKE ?
            OR plate_code LIKE ? OR emirate LIKE ? OR guest_name LIKE ? OR room_number LIKE ? OR parking_location LIKE ?
            ORDER BY id DESC
        """, tuple(["%" + q + "%"] * 7)).fetchall()
    else:
        vehicles = con.execute(
            "SELECT * FROM vehicles ORDER BY id DESC LIMIT 100"
        ).fetchall()

    rows = []
    for v in vehicles:
        item = dict(v)
        item["hours"] = ""
        if v["delivery_time"]:
            try:
                start = datetime.fromisoformat(v["received_time"])
                end = datetime.fromisoformat(v["delivery_time"])
                item["hours"] = round((end - start).total_seconds() / 3600, 2)
            except:
                item["hours"] = "N/A"
        rows.append(item)

    stats = con.execute("""
        SELECT COUNT(*) AS total,
        SUM(CASE WHEN delivery_time IS NULL OR delivery_time='' THEN 1 ELSE 0 END) AS parked,
        SUM(CASE WHEN delivery_time IS NOT NULL AND delivery_time<>'' THEN 1 ELSE 0 END) AS delivered
        FROM vehicles
    """).fetchone()
    total_received = stats["total"] or 0
    parked_count = stats["parked"] or 0
    delivered_count = stats["delivered"] or 0

    next_ticket = get_next_ticket(con)
    con.close()

    scanned_ticket = request.args.get("new_ticket", "").strip()

    return render_template_string(
        PAGE,
        error=error,
        message=message,
        staff=staff,
        all_staff=all_staff,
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


@app.route("/add_staff", methods=["POST"])
def add_staff():
    if session.get("role") != "admin":
        return redirect("/")

    name = request.form["name"].strip()
    focal_id = request.form["focal_id"].strip()
    username = request.form["username"].strip()
    password = request.form["password"]

    con = database()
    try:
        cur = con.execute(
            "INSERT INTO users (username,password,role,active) VALUES (?,?,?,1)",
            (username, generate_password_hash(password), "staff")
        )
        con.execute(
            "INSERT INTO staff (focal_id,name,active,user_id) VALUES (?,?,1,?)",
            (focal_id, name, cur.lastrowid)
        )
        con.commit()
    except sqlite3.IntegrityError:
        con.rollback()
        con.close()
        return "Username or Focal ID already exists. <a href='/'>Back</a>"

    con.close()
    return redirect("/")


@app.route("/toggle_staff/<int:staff_id>")
def toggle_staff(staff_id):
    if session.get("role") != "admin":
        return redirect("/")

    con = database()
    s = con.execute("SELECT * FROM staff WHERE id=?", (staff_id,)).fetchone()
    if s:
        status = 0 if s["active"] else 1
        con.execute("UPDATE staff SET active=? WHERE id=?", (status, staff_id))
        if s["user_id"]:
            con.execute("UPDATE users SET active=? WHERE id=?", (status, s["user_id"]))
        con.commit()
    con.close()
    return redirect("/")


@app.route("/ticket_setting", methods=["POST"])
def ticket_setting():
    if session.get("role") != "admin":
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

    con = database()
    received_by = request.form.get("received_staff_id", "")

    if received_by == "self":
        staff = None
    else:
        staff = con.execute(
            "SELECT * FROM staff WHERE id=? AND active=1",
            (received_by,)
        ).fetchone()

    if not staff and received_by != "self":
        con.close()
        return "Please select an active staff member. <a href='/'>Back</a>"

    ticket = request.form.get("ticket_number", "").strip()
    if not ticket:
        con.close()
        return "Ticket number required. <a href='/'>Back</a>"

    exists = con.execute(
        "SELECT id FROM vehicles WHERE ticket_number=?",
        (ticket,)
    ).fetchone()
    if exists:
        con.close()
        return "This ticket number already exists. <a href='/'>Back</a>"

    suggested = get_next_ticket(con)
    received_time = datetime.now().strftime("%Y-%m-%dT%H:%M")

    con.execute("""
        INSERT INTO vehicles (
            ticket_number, plate_number, plate_code, emirate,
            plate_category, car_type, color, shift, guest_type,
            received_time, received_staff_id, received_staff_name,
            received_focal_id, remarks, guest_name, room_number,
            parking_location
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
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
        staff["name"] if staff else "Self-Parked by Guest",
        staff["focal_id"] if staff else None,
        request.form.get("remarks", "").strip(),
        request.form.get("guest_name", "").strip(),
        request.form.get("room_number", "").strip(),
        request.form.get("parking_location", "").strip()
    ))

    # Only advance the automatic sequence when its suggested number was used.
    # Scanning an unrelated ticket will not change the sequence.
    if ticket == suggested and ticket.isdigit():
        con.execute(
            "UPDATE settings SET value=? WHERE name='next_ticket'",
            (str(int(ticket) + 1),)
        )

    con.commit()
    con.close()
    return redirect("/")


@app.route("/deliver/<int:vehicle_id>", methods=["GET", "POST"])
def deliver(vehicle_id):
    if not session.get("user"):
        return redirect("/")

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

        con.execute("""
            UPDATE vehicles SET
                delivery_time=?,
                delivery_staff_id=?,
                delivery_staff_name=?,
                delivery_focal_id=?,
                delivery_receiver_type=?
            WHERE id=? AND delivery_time IS NULL
        """, (
            request.form["delivery_date"] + "T" +
            request.form["delivery_hour"] + ":" +
            request.form["delivery_minute"],
            staff_id,
            receiver_name,
            focal_id,
            receiver_type,
            vehicle_id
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



@app.route("/reports")
def reports():
    if not session.get("user"):
        return redirect("/")

    con = database()
    today = datetime.now().strftime("%Y-%m-%d")
    selected_date = request.args.get("date", today)
    selected_month = request.args.get("month", today[:7])

    daily = con.execute("""
        SELECT
        (SELECT COUNT(*) FROM vehicles
         WHERE substr(received_time,1,10)=?) AS received,
        (SELECT COUNT(*) FROM vehicles
         WHERE substr(delivery_time,1,10)=?) AS delivered,
        (SELECT COUNT(*) FROM vehicles
         WHERE substr(received_time,1,10)<=?
         AND (delivery_time IS NULL OR delivery_time=''
              OR substr(delivery_time,1,10)>?)) AS pending
    """, (selected_date, selected_date,
          selected_date, selected_date)).fetchone()

    monthly = con.execute("""
        SELECT
        (SELECT COUNT(*) FROM vehicles
         WHERE substr(received_time,1,7)=?) AS received,
        (SELECT COUNT(*) FROM vehicles
         WHERE substr(delivery_time,1,7)=?) AS delivered,
        (SELECT COUNT(*) FROM vehicles
         WHERE substr(received_time,1,7)=?
         AND (delivery_time IS NULL OR delivery_time='')) AS pending
    """, (selected_month, selected_month, selected_month)).fetchone()

    days = con.execute("""
        SELECT day, SUM(received) AS received,
               SUM(delivered) AS delivered
        FROM (
            SELECT substr(received_time,1,10) AS day,
                   COUNT(*) AS received, 0 AS delivered
            FROM vehicles
            WHERE substr(received_time,1,7)=?
            GROUP BY substr(received_time,1,10)

            UNION ALL

            SELECT substr(delivery_time,1,10) AS day,
                   0 AS received, COUNT(*) AS delivered
            FROM vehicles
            WHERE delivery_time IS NOT NULL
              AND delivery_time!=''
              AND substr(delivery_time,1,7)=?
            GROUP BY substr(delivery_time,1,10)
        )
        GROUP BY day
        ORDER BY day
    """, (selected_month, selected_month)).fetchall()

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

    con = database()
    data = con.execute("""
        SELECT ticket_number, plate_number, plate_code, emirate,
               car_type, color, received_time, received_staff_name,
               delivery_time, delivery_staff_name, guest_status
        FROM vehicles
        ORDER BY id DESC
    """).fetchall()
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

    con = database()
    records = con.execute("""
        SELECT ticket_number, plate_number, plate_code, emirate,
               car_type, received_time, received_staff_name,
               delivery_time, delivery_staff_name
        FROM vehicles
        ORDER BY id DESC
    """).fetchall()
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
    body{
        font-family:Arial,sans-serif;
        background:linear-gradient(135deg,#eaf0f7,#f5f8fc);
        margin:0;padding:15px;color:#26364a;
    }
    .card{
        background:#fff;
        padding:25px;
        border-radius:18px;
        max-width:650px;
        margin:25px auto;
        box-shadow:0 8px 30px rgba(20,43,70,.12);
        border:1px solid #e5ebf2;
    }
    h2{
        background:#102b4e;
        color:white;
        margin:-25px -25px 22px;
        padding:25px 18px;
        border-radius:18px 18px 0 0;
        text-align:center;
        font-size:22px;
    }
    h3{color:#15395f;margin:20px 0 12px}
    p{line-height:1.6;color:#607086}
    input{
        width:100%;
        padding:16px;
        margin:12px 0;
        border:2px solid #d9e2ed;
        border-radius:10px;
        font-size:17px;
        outline:none;
    }
    input:focus{
        border-color:#2580c5;
        box-shadow:0 0 0 3px rgba(37,128,197,.12);
    }
    button{
        width:100%;
        padding:15px;
        margin:8px 0;
        border:0;
        border-radius:10px;
        background:#123b66;
        color:white;
        font-size:15px;
        font-weight:bold;
        cursor:pointer;
    }
    button:hover{filter:brightness(1.12)}
    .green{background:#16804b}
    .orange{background:#d97706}
    #reader{
        width:100%;
        margin-top:15px;
        border:2px dashed #b8c9dc;
        border-radius:12px;
        overflow:hidden;
    }
    #choices{
        display:none;
        margin-top:22px;
        padding:18px;
        background:#f1f6fc;
        border:1px solid #dce8f5;
        border-radius:13px;
    }
    #choices h3{
        background:white;
        padding:12px;
        border-radius:8px;
        overflow-wrap:anywhere;
    }
    #status{
        background:#eef5fc;
        padding:10px;
        border-radius:8px;
        font-size:13px;
    }
    hr{border:0;border-top:1px solid #e5ebf2;margin:25px 0}
    a{
        display:inline-block;
        color:#17649d;
        font-weight:bold;
        text-decoration:none;
        padding:10px 0;
    }
    @media(max-width:500px){
        body{padding:8px}
        .card{padding:16px;margin:10px auto;border-radius:13px}
        h2{margin:-16px -16px 18px;padding:21px 12px;font-size:19px}
        button{font-size:14px}
    }
    </style>
    </head>
    <body>
    <div class="card">
    <h2>IPS Central Barcode Scanner</h2>
    <p>USB / Bluetooth scanner se ticket scan karein ya number likhein.</p>
    <form onsubmit="event.preventDefault();showChoices();">
    <input id="ticket" placeholder="Scan or enter Ticket Number" autofocus required>
    <button type="submit">CONTINUE</button>
    </form>
    <hr>
    <h3>Mobile Camera Scanner</h3>
    <button type="button" onclick="startScanner()">START CAMERA SCANNER</button>
    <div id="reader"></div>
    <p id="status"></p>
    <div id="choices">
    <h3>Ticket: <span id="shownTicket"></span></h3>
    <form method="POST" action="/scan_lookup">
    <input type="hidden" name="ticket" id="deliveryTicket">
    <button class="green" type="submit">DELIVERY VEHICLE</button>
    </form>
    <button class="orange" type="button" onclick="addNewVehicle()">ADD NEW VEHICLE</button>
<button type="button" onclick="searchVehicle()">SEARCH VEHICLE</button>
    </div>
    <p><a href="/">Back to Dashboard</a></p>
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
    function searchVehicle(){window.location.href='/vehicle_search';}
async function startScanner(){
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
    vehicle = con.execute(
        "SELECT id, delivery_time FROM vehicles WHERE ticket_number=?",
        (ticket,)
    ).fetchone()
    con.close()

    if not vehicle:
        return """
        <h2>Ticket not found</h2>
        <p>Please check the ticket number.</p>
        <a href="/scan">Try Again</a>
        """

    if vehicle["delivery_time"]:
        return redirect("/?q=" + quote(ticket))

    return redirect("/deliver/" + str(vehicle["id"]))



@app.route("/vehicle_search", methods=["GET"])
def vehicle_search():
    if not session.get("user"):
        return redirect("/")

    mode = request.args.get("by", "")
    term = request.args.get("q", "").strip()
    results = []

    if mode in ("name", "room", "barcode") and term:
        con = database()
        if mode == "name":
            results = con.execute(
                "SELECT * FROM vehicles WHERE guest_name LIKE ? ORDER BY id DESC",
                ("%" + term + "%",)
            ).fetchall()
        elif mode == "room":
            results = con.execute(
                "SELECT * FROM vehicles WHERE room_number LIKE ? ORDER BY id DESC",
                ("%" + term + "%",)
            ).fetchall()
        else:
            results = con.execute(
                "SELECT * FROM vehicles WHERE ticket_number LIKE ? ORDER BY id DESC",
                ("%" + term + "%",)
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
    .header{background:#102b4e;color:white;padding:25px 15px;text-align:center}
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
    </style>
    </head>
    <body>
    <div class="header">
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
          <a class="option" href="/vehicle_search?by=room">
            <span class="symbol">⌂</span>
            <span><strong>Search by Room</strong><small>Find vehicle using room number</small></span>
            <span class="arrow">›</span>
          </a>
        </div>
      </div>
      {% if mode %}
      <div class="panel">
        <h3 class="heading">{{'Barcode / Ticket Search' if mode=='barcode' else ('Guest Name Search' if mode=='name' else 'Room Number Search')}}</h3>
        <p class="sub">Enter details below to search records</p>
        <form method="GET">
          <input type="hidden" name="by" value="{{mode}}">
          <input name="q" value="{{term}}" placeholder="{{'Enter ticket or barcode number' if mode=='barcode' else ('Enter guest name' if mode=='name' else 'Enter room number')}}" required>
          <button type="submit">SEARCH VEHICLE</button>
        </form>
      </div>
      {% endif %}
      {% if term %}
      <div class="panel">
        <h3 class="heading">Search Results</h3>
        <p class="sub">Results for: {{term}}</p>
        {% if results %}
          {% for v in results %}
          <div class="item">
            <div class="ticket">Ticket # {{v['ticket_number']}}</div>
            <div class="details">
              <b>Guest:</b> {{v['guest_name'] or '-'}}<br>
              <b>Room:</b> {{v['room_number'] or '-'}}<br>
              <b>Plate:</b> {{v['plate_number']}} {{v['plate_code']}}<br>
              <b>Car:</b> {{v['car_type'] or '-'}}<br>
              <b>Parking:</b> {{v['parking_location'] or '-'}}
            </div>
            <span class="status {{'delivered' if v['delivery_time'] else ''}}">{{'DELIVERED' if v['delivery_time'] else 'PENDING / PARKED'}}</span>
            {% if not v['delivery_time'] %}
              <a class="action" href="/deliver/{{v['id']}}">OPEN DELIVERY</a>
            {% else %}
              <a class="action" href="/?q={{v['ticket_number']}}">VIEW RECORD</a>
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
    if session.get("role") != "admin":
        return "Access denied. Admin only.", 403

    message = ""
    if request.method == "POST":
        con = database()
        admin = con.execute(
            "SELECT * FROM users WHERE username=? AND role='admin' AND active=1",
            (session.get("user"),)
        ).fetchone()

        password = request.form.get("password", "")
        confirmation = request.form.get("confirmation", "")

        if not admin or not check_password_hash(admin["password"], password):
            message = "Admin password is incorrect."
        elif confirmation != "CLEAR VEHICLES":
            message = "Please type CLEAR VEHICLES exactly."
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
