from pathlib import Path
import re

path = Path("app.py")
s = path.read_text()

def replace_once(old, new, label):
    global s
    count = s.count(old)
    if count != 1:
        raise Exception(f"{label}: expected 1 match, found {count}")
    s = s.replace(old, new, 1)

# 1. Add new database columns safely
marker = '    con.execute("""\n        CREATE TABLE IF NOT EXISTS settings ('
migration = '''    vehicle_columns = [r["name"] for r in con.execute(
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

'''
replace_once(marker, migration + marker, "Database migration")

# 2. Automatic ticket sequence: skip numbers already in use
start = s.index("def get_next_ticket(con):")
end = s.index('@app.route("/", methods=["GET", "POST"])', start)
new_ticket_function = '''def get_next_ticket(con):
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


'''
s = s[:start] + new_ticket_function + s[end:]

# 3. Shift name
replace_once(
    '<option>Morning</option><option>Evening</option><option>Night</option>',
    '<option>Morning</option><option>Afternoon</option><option>Night</option>',
    "Shift options"
)

# 4. Replace manual receiving date/time controls
label_pos = s.index('<label>Received Date & Time</label>')
date_start = s.rfind('<div>', 0, label_pos)
received_label = s.index('<label>Received By</label>', label_pos)
received_start = s.rfind('<div>', label_pos, received_label)

s = (
    s[:date_start]
    + '<div>\n<label>Received Date & Time</label>\n'
      '<p class="small">Date and time will be saved automatically when you receive the vehicle.</p>\n'
      '</div>\n'
    + s[received_start:]
)

# 5. Optional guest, room and parking location fields
received_div = s.rfind('<div>', 0, s.index('<label>Received By</label>'))
optional_fields = '''<div>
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
'''
s = s[:received_div] + optional_fields + s[received_div:]

# 6. Replace receiving route
start = s.index('@app.route("/receive", methods=["POST"])')
end = s.index('@app.route("/deliver/<int:vehicle_id>"', start)

new_receive = '''@app.route("/receive", methods=["POST"])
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


'''
s = s[:start] + new_receive + s[end:]

# 7. Search dashboard records by new fields too
replace_once(
    'OR plate_code LIKE ? OR emirate LIKE ?',
    'OR plate_code LIKE ? OR emirate LIKE ? OR guest_name LIKE ? '
    'OR room_number LIKE ? OR parking_location LIKE ?',
    "Dashboard search fields"
)
replace_once(
    'tuple(["%" + q + "%"] * 4)',
    'tuple(["%" + q + "%"] * 7)',
    "Dashboard search parameters"
)

# 8. Show optional guest information in vehicle records
replace_once(
    "{{v['car_type']}} / {{v['color']}}</td>",
    "{{v['car_type']}} / {{v['color']}}"
    "<br>Guest: {{v['guest_name'] or '-'}}"
    "<br>Room: {{v['room_number'] or '-'}}"
    "<br>Parking: {{v['parking_location'] or '-'}}</td>",
    "Dashboard vehicle details"
)

# 9. Add SEARCH VEHICLE option to central scanner
replace_once(
    '<button class="orange" type="button" onclick="addNewVehicle()">ADD NEW VEHICLE</button>',
    '<button class="orange" type="button" onclick="addNewVehicle()">ADD NEW VEHICLE</button>\n'
    '<button type="button" onclick="searchVehicle()">SEARCH VEHICLE</button>',
    "Scanner search button"
)
replace_once(
    'async function startScanner(){',
    "function searchVehicle(){window.location.href='/vehicle_search';}\n"
    "async function startScanner(){",
    "Scanner search function"
)

# 10. Admin-only Clear Data link
replace_once(
    '<h3>Staff Management</h3>',
    '<h3>Staff Management</h3>\n'
    '<p><a href="/clear_vehicle_data">ADMIN: CLEAR OLD VEHICLE DATA</a></p>',
    "Admin clear link"
)

# 11. Add name/room search page and protected clear-data page
logout_marker = '@app.route("/logout")'
extra_routes = '''@app.route("/vehicle_search", methods=["GET"])
def vehicle_search():
    if not session.get("user"):
        return redirect("/")

    mode = request.args.get("by", "")
    term = request.args.get("q", "").strip()
    results = []

    if mode in ("name", "room") and term:
        con = database()
        if mode == "name":
            results = con.execute(
                "SELECT * FROM vehicles WHERE guest_name LIKE ? ORDER BY id DESC",
                ("%" + term + "%",)
            ).fetchall()
        else:
            results = con.execute(
                "SELECT * FROM vehicles WHERE room_number LIKE ? ORDER BY id DESC",
                ("%" + term + "%",)
            ).fetchall()
        con.close()

    page = """
    <!DOCTYPE html>
    <html><head>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Search Vehicle</title>
    <style>
    body{font-family:Arial;background:#eef2f7;padding:12px}
    .box{background:white;padding:16px;border-radius:10px;max-width:650px;margin:auto}
    input,button{box-sizing:border-box;width:100%;padding:13px;margin:7px 0;font-size:16px}
    button{background:#12345a;color:white;border:0;border-radius:7px}
    .item{background:#f1f5f9;padding:12px;margin:10px 0;border-radius:8px}
    </style></head><body><div class="box">
    <h2>Search Vehicle</h2>
    <p><a href="/vehicle_search?by=name">SEARCH BY GUEST NAME</a></p>
    <p><a href="/vehicle_search?by=room">SEARCH BY ROOM NUMBER</a></p>
    {% if mode %}
    <form method="GET">
    <input type="hidden" name="by" value="{{mode}}">
    <input name="q" value="{{term}}" placeholder="{{'Enter Guest Name' if mode=='name' else 'Enter Room Number'}}" required>
    <button type="submit">SEARCH</button>
    </form>
    {% endif %}
    {% if term %}
      <h3>Search Results</h3>
      {% if results %}
        {% for v in results %}
        <div class="item">
        <b>Ticket:</b> {{v['ticket_number']}}<br>
        <b>Guest:</b> {{v['guest_name'] or '-'}}<br>
        <b>Room:</b> {{v['room_number'] or '-'}}<br>
        <b>Plate:</b> {{v['plate_number']}} {{v['plate_code']}}<br>
        <b>Car:</b> {{v['car_type']}}<br>
        <b>Status:</b> {{'Delivered' if v['delivery_time'] else 'Pending'}}<br>
        {% if not v['delivery_time'] %}
        <a href="/deliver/{{v['id']}}">OPEN DELIVERY</a>
        {% else %}
        <a href="/?q={{v['ticket_number']}}">VIEW RECORD</a>
        {% endif %}
        </div>
        {% endfor %}
      {% else %}
        <p>No matching vehicle found.</p>
      {% endif %}
    {% endif %}
    <p><a href="/scan">Back to Scanner</a></p>
    <p><a href="/">Back to Dashboard</a></p>
    </div></body></html>
    """
    return render_template_string(
        page, mode=mode, term=term, results=results
    )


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


'''
replace_once(logout_marker, extra_routes + logout_marker, "New routes")

# Verify Python syntax before changing the original file
compile(s, str(path), "exec")
path.write_text(s)
print("SUCCESS: IPS Vehicle Tracking features updated.")
print("Database will receive new columns safely when the app starts.")
print("Original backup files were not changed.")
