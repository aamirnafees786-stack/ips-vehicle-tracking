IPS Vehicle Tracking System - Complete All Phases
==================================================

WHAT YOU ASKED FOR
------------------
The offline workspace should look the SAME as the original online
application, with the same features inside and outside. Only the
status changes:
  Internet ON  ->  green  ONLINE
  Internet OFF ->  red    OFFLINE (and "Pending sync: N")

WHAT IS COMPLETE IN THIS FILE
-----------------------------
Phase 1: Same IPS header, logo, Welcome + ROLE, Dubai clock, corner
menu and dashboard cards online and offline. Dashboard, Vehicle
Search, Receive Vehicle and Deliver Vehicle work offline.

Phase 2: Payment Status, Guest Valuables and Vehicle Condition
(inside Receive / Deliver, like online), Guest Check-Out,
Short-Time Waiting, Parking Monitoring and Vehicle Observation
now use the same names, buttons and card look as online, inside
the same application. Work is saved encrypted on the phone and
syncs when internet returns.

Phase 3: Barcode / QR Scanner, Smart Number Plate Scanner,
Reports (CSV export and Print / Save as PDF), Notifications,
Approvals, Staff Management, Staff Documents, Staff Activity,
Audit History, Guest Check-Out History, Vehicle History,
Vehicle Fine Check history, Mulkiya Documents, Mulkiya Expiry
Monitor, Archived Vehicles & Payments, and Manager Management
are all inside the same application, in the Dashboard / Vehicles /
Operations / Management / Sync pages and the corner menu.

ONLINE-ONLY LIMITS (honest)
---------------------------
Some services need the server to confirm who you are, so they are
shown in the same application under "Account & Online Services"
with a clear "available when online" state, and are disabled
offline instead of failing silently:
- First login, and passkey / fingerprint setup or removal
- Account approvals and admin account changes
- Restoring archived vehicles / payments
- Camera plate OCR, live fine checks from outside systems,
  ticket number settings, staff document updates
Saved requests for approvals and staff/manager changes show in
Pending Sync and are confirmed by the server when online.
First login, PIN creation and first data download MUST be online.

HOW TO TEST IN TERMUX (one command at a time)
---------------------------------------------
1. Download this ZIP with the link Idris sent you. In Termux:
   curl -L -o ~/ips_complete_all_phases.zip "PASTE_LINK_HERE"
2. Check the file is there:
   ls -lh ~/ips_complete_all_phases.zip
3. Unzip into a NEW folder. Do NOT overwrite your old folder
   ~/ips_v0110_git_staging yet:
   cd ~ && unzip ips_complete_all_phases.zip
   This makes a new folder: ~/ips_complete_all_phases
4. Check your old folder is untouched and see its branch:
   cd ~/ips_v0110_git_staging && git branch --show-current
   (Your branch is feature/offline-passkey-unlock. Do not push yet.)
5. Run/test the new folder the same way you normally run IPS in
   Termux, using your staging settings. Open it ONLINE first:
   your Render staging HTTPS link, or http://localhost:8000 on
   the same phone. Do NOT use a 192.168.x.x address - offline
   mode, camera and passkey need HTTPS or localhost.
6. Log in. You should see the green ONLINE badge. Open IPS
   Workspace, create your offline PIN (minimum 6 characters),
   press Download / Refresh Data, wait about 10 seconds.
7. Turn on aeroplane mode. Close the tab. Open IPS again.
   Same look, red OFFLINE badge. Unlock with your PIN and test:
   dashboard, search, receive, deliver, payment, guest check-out,
   waiting, observation, scanner search, reports, notifications.
   Badge should show "OFFLINE - Pending sync: N".
8. Turn internet back on. Open IPS Workspace, wait for sync or
   press Sync Pending Operations. Badge goes green ONLINE,
   pending becomes 0, and your test records appear online.

TESTING DONE BY IDRIS (honest)
------------------------------
Code/syntax tests only: JavaScript syntax checks passed, Python
compile check passed, 249 static tests passed, and every screen
element ID checked. It was NOT tested on a real phone, live
server, aeroplane mode, or against the Supabase database yet.
Your Termux test above is the real test. If anything fails, send
a screenshot of the exact error and the address you opened.
Do not send passwords or your .env file.
