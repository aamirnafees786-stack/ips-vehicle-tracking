from pathlib import Path

p = Path("app.py")
s = p.read_text()

start = s.index('@app.route("/vehicle_search", methods=["GET"])')
end = s.index('@app.route("/clear_vehicle_data"', start)
part = s[start:end]

old = '''if mode in ("name", "room") and term:'''
new = '''if mode in ("name", "room", "barcode") and term:'''
assert old in part
part = part.replace(old, new, 1)

old = '''        else:
            results = con.execute(
                "SELECT * FROM vehicles WHERE room_number LIKE ? ORDER BY id DESC",
                ("%" + term + "%",)
            ).fetchall()'''
new = '''        elif mode == "room":
            results = con.execute(
                "SELECT * FROM vehicles WHERE room_number LIKE ? ORDER BY id DESC",
                ("%" + term + "%",)
            ).fetchall()
        else:
            results = con.execute(
                "SELECT * FROM vehicles WHERE ticket_number LIKE ? ORDER BY id DESC",
                ("%" + term + "%",)
            ).fetchall()'''
assert old in part
part = part.replace(old, new, 1)

old = '''    <p><a href="/vehicle_search?by=name">SEARCH BY GUEST NAME</a></p>
    <p><a href="/vehicle_search?by=room">SEARCH BY ROOM NUMBER</a></p>'''
new = '''    <p><a href="/vehicle_search?by=barcode">SEARCH BY BARCODE / TICKET NUMBER</a></p>
    <p><a href="/vehicle_search?by=name">SEARCH BY GUEST NAME</a></p>
    <p><a href="/vehicle_search?by=room">SEARCH BY ROOM NUMBER</a></p>'''
assert old in part
part = part.replace(old, new, 1)

old = '''placeholder="{{'Enter Guest Name' if mode=='name' else 'Enter Room Number'}}"'''
new = '''placeholder="{{'Enter Ticket / Barcode Number' if mode=='barcode' else ('Enter Guest Name' if mode=='name' else 'Enter Room Number')}}"'''
assert old in part
part = part.replace(old, new, 1)

s = s[:start] + part + s[end:]
compile(s, "app.py", "exec")
p.write_text(s)
print("Barcode search option added successfully.")
