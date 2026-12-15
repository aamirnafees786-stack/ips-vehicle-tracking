
(() => {
"use strict";

const DB_NAME = "ips_offline_secure_v2";
const DB_VERSION = 1;
const STORE = "vault";

let db = null;
let currentUsername = null;
let currentKey = null;
let currentSalt = null;
let vaultData = null;
let busy = false;
let recoveryBusy = false;

const $ = id => document.getElementById(id);

function showMessage(message, type = "auto") {
  const workspace = $("workspace");
  const target = workspace && !workspace.classList.contains("hidden")
    ? $("message")
    : $("lockMessage");

  if (!target) return;

  const text = String(message || "Please try again.");
  if (type === "auto") {
    if (/saved|synced successfully|unlocked|refresh(ed)? successfully/i.test(text)) {
      type = "success";
    } else if (/permission|required|please enter|please select|invalid|wrong|failed|unavailable|HTTPS|not allowed|could not/i.test(text)) {
      type = "error";
    } else {
      type = "info";
    }
  }

  const icons = {
    success: "✓",
    error: "!",
    info: "i"
  };

  target.classList.remove("status-success", "status-error", "status-info");
  target.classList.add("status-" + type);
  target.setAttribute("role", type === "error" ? "alert" : "status");
  target.setAttribute("aria-live", "polite");
  target.textContent = icons[type] + "  " + text;
}

function updateConnection() {
  $("connection").textContent =
    navigator.onLine ? "Internet: Online" : "Internet: Offline";
}

function uid() {
  return crypto.randomUUID();
}

function localDateTime() {
  const d = new Date();
  return d.getFullYear() + "-" +
    String(d.getMonth()+1).padStart(2,"0") + "-" +
    String(d.getDate()).padStart(2,"0") + "T" +
    String(d.getHours()).padStart(2,"0") + ":" +
    String(d.getMinutes()).padStart(2,"0");
}

function openDatabase() {
  return new Promise((resolve,reject) => {
    const request = indexedDB.open(DB_NAME,DB_VERSION);
    request.onupgradeneeded = () => {
      const database = request.result;
      if (!database.objectStoreNames.contains(STORE)) {
        database.createObjectStore(STORE,{keyPath:"username"});
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

function getVault(username) {
  return new Promise((resolve,reject) => {
    const request = db.transaction(STORE,"readonly")
      .objectStore(STORE).get(username);
    request.onsuccess = () => resolve(request.result || null);
    request.onerror = () => reject(request.error);
  });
}

function putVault(record) {
  return new Promise((resolve,reject) => {
    const tx = db.transaction(STORE,"readwrite");
    tx.objectStore(STORE).put(record);
    tx.oncomplete = resolve;
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error);
  });
}

function toBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary);
}

function fromBase64(value) {
  const binary = atob(value);
  const bytes = new Uint8Array(binary.length);
  for (let i=0;i<binary.length;i++) bytes[i]=binary.charCodeAt(i);
  return bytes;
}

async function deriveKey(pin,salt) {
  const material = await crypto.subtle.importKey(
    "raw",new TextEncoder().encode(pin),"PBKDF2",false,["deriveKey"]
  );
  return crypto.subtle.deriveKey(
    {name:"PBKDF2",salt,iterations:310000,hash:"SHA-256"},
    material,{name:"AES-GCM",length:256},false,["encrypt","decrypt"]
  );
}

async function encryptAndSave() {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const plaintext = new TextEncoder().encode(JSON.stringify(vaultData));
  const ciphertext = await crypto.subtle.encrypt(
    {name:"AES-GCM",iv},currentKey,plaintext
  );
  await putVault({
    username:currentUsername,
    salt:toBase64(currentSalt),
    iv:toBase64(iv),
    ciphertext:toBase64(ciphertext),
    updated_at:new Date().toISOString()
  });
}

async function decryptVault(record,pin) {
  const salt=fromBase64(record.salt);
  const iv=fromBase64(record.iv);
  const ciphertext=fromBase64(record.ciphertext);
  const key=await deriveKey(pin,salt);
  const plaintext=await crypto.subtle.decrypt(
    {name:"AES-GCM",iv},key,ciphertext
  );
  return {
    key,salt,
    data:JSON.parse(new TextDecoder().decode(plaintext))
  };
}

async function fetchBootstrap() {
  const response=await fetch("/api/offline-bootstrap",{
    credentials:"same-origin",cache:"no-store"
  });
  if(!response.ok) return null;
  const data=await response.json();
  return data.ok && data.username ? data : null;
}

async function downloadAllVehicles() {
  const all=[];
  let offset=0;
  const limit=500;

  while(true) {
    const response=await fetch(
      `/api/offline-vehicles?limit=${limit}&offset=${offset}`,
      {credentials:"same-origin",cache:"no-store"}
    );
    if(response.status===401) {
      throw new Error("Online login expired. Log in again.");
    }
    if(!response.ok) throw new Error("Vehicle download failed.");

    const result=await response.json();
    if(!result.ok || result.username!==currentUsername) {
      throw new Error("Account verification failed.");
    }

    if (result.vehicles.length) {
      const ids = result.vehicles.map(v => String(v.id)).join(",");
      const detailResponse = await fetch("/api/offline-vehicle-details?ids=" + encodeURIComponent(ids),
        {credentials:"same-origin", cache:"no-store"});
      if (!detailResponse.ok) throw new Error("Vehicle condition / valuables download failed.");
      const detailResult = await detailResponse.json();
      if (!detailResult.ok || detailResult.username !== currentUsername) {
        throw new Error("Vehicle detail account verification failed.");
      }
      result.vehicles.forEach(v => {
        v.offline_details = detailResult.details[String(v.id)] || {condition_reports:[], guest_valuables:null, vehicle_events:[]};
      });
    }
    all.push(...result.vehicles);
    if(!result.has_more || !result.vehicles.length) break;
    offset+=result.vehicles.length;
  }
  return all;
}

function config() {
  return vaultData.config || {};
}

function permission(name) {
  return !!(config().permissions || {})[name];
}

function fillSelect(id,values,firstText) {
  const select=$(id);
  if(!select) return;
  select.innerHTML="";
  if(firstText) {
    const option=document.createElement("option");
    option.value="";
    option.textContent=firstText;
    select.appendChild(option);
  }
  (values || []).forEach(value=>{
    const option=document.createElement("option");
    option.value=value;
    option.textContent=value;
    select.appendChild(option);
  });
}

function fillStaff() {
  const staff=config().staff || [];
  ["received_staff_id","delivery_staff_id"].forEach(id=>{
    const select=$(id);
    select.innerHTML='<option value="">Select Staff</option>';
    staff.forEach(person=>{
      const option=document.createElement("option");
      option.value=person.id;
      option.textContent=person.name;
      select.appendChild(option);
    });
    const self=document.createElement("option");
    self.value="self";
    self.textContent="Self";
    select.appendChild(self);
  });

  if(config().role==="staff" && config().own_staff_id) {
    $("received_staff_id").value=String(config().own_staff_id);
    $("delivery_staff_id").value=String(config().own_staff_id);
  }
}

function setupOptions() {
  const options=config().options || {};
  fillSelect("emirate",options.emirates,"Select Emirate");
  fillSelect("plate_category",options.categories,"Select Category");
  fillSelect("car_type",options.car_types,"Select Car Brand");
  fillSelect("color",options.colors,"Select Color");
  fillSelect("shift",options.shifts,"Select Shift");
  fillSelect("guest_type",options.guests,"Select Guest Type");
  fillStaff();

  const canOperate=permission("operate");
  $("receiveButton").disabled=!canOperate;
  $("deliveryButton").disabled=!canOperate;
  $("checkoutButton").disabled=!permission("guest_checkout");
  const checkoutPanel=$("checkoutButton").closest(".operation-panel");
  if(checkoutPanel) checkoutPanel.hidden=!permission("guest_checkout");
}

function renderParkingMonitoringSnapshot() {
  const host=$("offlineParkingRows"), summary=$("offlineParkingSummary");
  if(!host || !summary || !vaultData) return;
  host.replaceChildren();
  const active=(vaultData.vehicles || []).filter(v=>!v.delivery_time || v.offline_delivery_pending);
  const withoutTicket=active.filter(v=>v.received_ticket_type==="without_ticket");
  const now=Date.now();
  const aged=active.map(v=>{const stamp=Date.parse(v.received_time || "");return {...v,ageDays:Number.isFinite(stamp)?Math.max(0,Math.floor((now-stamp)/86400000)):null};}).filter(v=>v.ageDays!==null && v.ageDays>=7);
  summary.textContent="Cached records only — Parked: "+active.length+" | Without ticket: "+withoutTicket.length+" | 7+ days: "+aged.length+" | 15+ days: "+aged.filter(v=>v.ageDays>=15).length+". Refresh online for current server data.";
  if(!active.length){host.textContent="No cached parked vehicles.";return;}
  active.forEach(v=>{const card=document.createElement("div");card.className="vehicle";const p=document.createElement("p");const age=aged.find(x=>String(x.id)===String(v.id));p.textContent=["Ticket: "+(v.ticket_number||"-"),"Plate: "+(v.plate_number||"-"),v.guest_name,v.room_number,v.parking_location,age?"Parked "+age.ageDays+" days":"",v.received_ticket_type==="without_ticket"?"WITHOUT TICKET":""].filter(Boolean).join(" — ");card.append(p);host.append(card);});
}

function renderOfflineDashboard() {
  if (!vaultData) return;
  renderParkingMonitoringSnapshot();
  const vehicles = vaultData.vehicles || [];
  const total = vehicles.length;
  const delivered = vehicles.filter(v => !!v.delivery_time && !v.offline_delivery_pending).length;
  const parked = vehicles.filter(v => !v.delivery_time || v.offline_delivery_pending).length;
  $("offlineTotal").textContent = String(total);
  $("offlineParked").textContent = String(parked);
  $("offlineDelivered").textContent = String(delivered);
  $("offlinePending").textContent = String((vaultData.queue || []).length);
  const canReport = permission("view_staff_reports") && permission("view_all_vehicles");
  $("offlineScope").textContent = canReport
    ? "Saved, permission-filtered snapshot. Last downloaded: " + (vaultData.last_vehicle_update || "Not downloaded")
    : "Saved vehicle snapshot only. Staff-wise report is restricted by your account permissions.";
  const panel = $("offlineStaffReport");
  panel.hidden = !canReport;
  const rows = $("offlineStaffRows");
  rows.replaceChildren();
  if (!canReport) return;
  const staff = new Map();
  const ensure = (id, name) => {
    const key = String(id || name || "Unknown");
    if (!staff.has(key)) staff.set(key, {name: name || "Unknown", received: 0, delivered: 0, pending: 0});
    return staff.get(key);
  };
  vehicles.forEach(v => {
    if (v.received_staff_id || v.received_staff_name) {
      const item = ensure(v.received_staff_id, v.received_staff_name);
      item.received += 1;
      if (!v.delivery_time || v.offline_delivery_pending) item.pending += 1;
    }
    if (v.delivery_operator_staff_id || v.delivery_operator_staff_name) {
      ensure(v.delivery_operator_staff_id, v.delivery_operator_staff_name).delivered += 1;
    }
  });
  if (!staff.size) { rows.textContent = "No staff activity in the saved records."; return; }
  const table = document.createElement("table");
  table.style.width = "100%";
  table.style.borderCollapse = "collapse";
  const head = document.createElement("tr");
  ["Staff", "Received", "Delivered", "Pending"].forEach(label => {
    const th = document.createElement("th"); th.textContent = label; th.style.textAlign = "left"; th.style.padding = "7px 4px"; head.appendChild(th);
  });
  table.appendChild(head);
  [...staff.values()].sort((a,b) => a.name.localeCompare(b.name)).forEach(item => {
    const tr = document.createElement("tr");
    [item.name, item.received, item.delivered, item.pending].forEach(value => {
      const td = document.createElement("td"); td.textContent = String(value); td.style.padding = "7px 4px"; td.style.borderTop = "1px solid #dce3eb"; tr.appendChild(td);
    });
    table.appendChild(tr);
  });
  rows.appendChild(table);
}

function showVaultStatus() {
  if ($("paymentUpdateSection")) {
    $("paymentUpdateSection").hidden = !permission("edit_payments");
    if (vaultData && permission("edit_payments")) renderPaymentChoices();
  }
  $("account").textContent="Account: "+currentUsername;
  $("vehicleCount").textContent=
    "Saved vehicles: "+(vaultData.vehicles || []).length;
  $("lastUpdate").textContent=
    "Last update: "+(vaultData.last_vehicle_update || "Not downloaded");
  $("queueCount").textContent=
    "Pending operations: "+(vaultData.queue || []).length;
  renderOfflineDashboard();
  renderPhase5Snapshot();
}

function showQueue() {
  const queue=vaultData.queue || [];
  $("queueCount").textContent="Pending operations: "+queue.length;
  $("queueList").replaceChildren();

  queue.forEach(item=>{
    const div=document.createElement("div");
    div.className="vehicle";
    const heading=document.createElement("p");
    heading.textContent=
      String(item.operation_type || "offline operation").replace(/_/g," ")+" — "+
      (item.status || "Waiting")+" — "+
      new Date(item.created_at).toLocaleString();
    div.appendChild(heading);

    if(item.error) {
      const error=document.createElement("p");
      error.className="offline-queue-error";
      error.textContent="Server response: "+String(item.error);
      div.appendChild(error);
    }

    if(item.status === "Conflict") {
      const guidance=document.createElement("p");
      guidance.textContent="This operation was rejected by IPS. Correct the reported issue first. Retry only if the saved details are still correct; otherwise leave it pending and ask an administrator to review it.";
      div.appendChild(guidance);
      const retry=document.createElement("button");
      retry.type="button";
      retry.className="secondary";
      retry.textContent="Retry with New Operation ID";
      retry.addEventListener("click",()=>retryConflictedOperation(item.operation_id));
      div.appendChild(retry);
    }
    $("queueList").appendChild(div);
  });
}

async function retryConflictedOperation(operationId) {
  const item=(vaultData.queue || []).find(row=>row.operation_id===operationId);
  if(!item || item.status!=="Conflict") return;
  const confirmed=window.confirm(
    "IPS rejected this operation. First correct the reported issue or confirm that the saved details are still valid. Retry the same saved details with a new operation ID?"
  );
  if(!confirmed) return;

  item.previous_operation_ids=[...(item.previous_operation_ids || []),item.operation_id].slice(-10);
  item.operation_id=uid();
  item.status="Waiting";
  delete item.error;
  await encryptAndSave();
  showQueue();
  showMessage("Conflict retry prepared with a new operation ID. Review the saved details, then sync again.");
}

function renderVehicles(list) {
  const container=$("searchResults");
  container.innerHTML="";
  if(!list.length) { container.textContent="No matching saved vehicles."; return; }
  list.forEach(vehicle=>{
    const div=document.createElement("div"); div.className="vehicle";
    const heading=document.createElement("strong");
    heading.textContent="Ticket: "+(vehicle.ticket_number || "-")+" | Plate: "+(vehicle.plate_number || "-");
    div.appendChild(heading);
    const details=document.createElement("p");
    const status=vehicle.delivery_time ? "Delivered" : vehicle.offline_delivery_pending ? "Delivery Sync Pending" : "Pending";
    details.textContent="Car: "+(vehicle.car_type || "-")+" | Guest: "+(vehicle.guest_name || "-")+" | Room: "+(vehicle.room_number || "-")+" | Status: "+status;
    div.appendChild(details);
    if(!vehicle.delivery_time && !vehicle.offline_delivery_pending) {
      const button=document.createElement("button"); button.textContent="Select for Delivery";
      button.addEventListener("click",()=>{
        $("delivery_vehicle_id").value=vehicle.id; loadGuestValuablesDelivery(vehicle.id);
        $("selectedVehicle").textContent="Selected: "+(vehicle.ticket_number || "-")+" / "+(vehicle.plate_number || "-");
        $("delivery_vehicle_id").scrollIntoView({behavior:"smooth"});
      }); div.appendChild(button);
    }
    if (permission("view_condition_reports") || permission("guest_valuables")) {
      const toggle=document.createElement("button"); toggle.type="button"; toggle.className="secondary";
      toggle.textContent="View Cached Condition & Valuables";
      const panel=document.createElement("div"); panel.hidden=true;
      toggle.addEventListener("click",()=>{
        panel.hidden=!panel.hidden;
        if(panel.hidden) return;
        panel.replaceChildren();
        const cached=vehicle.offline_details || {};
        if(permission("view_condition_reports")) {
          const title=document.createElement("strong"); title.textContent="Condition / Damage History"; panel.append(title);
          const reports=cached.condition_reports || [];
          if(!reports.length) { const p=document.createElement("p"); p.textContent="No cached condition reports."; panel.append(p); }
          reports.forEach(report=>{
            const p=document.createElement("p");
            p.textContent=[report.report_stage,report.condition_label,report.remarks,report.created_by,report.created_at].filter(Boolean).join(" — "); panel.append(p);
            if(report.photo_available && permission("view_vehicle_photos")) {
              const photoButton=document.createElement("button"); photoButton.type="button"; photoButton.className="secondary";
              photoButton.textContent=report.photo_data_url ? "Show Saved Condition Photo" : "Save Condition Photo for Offline";
              photoButton.addEventListener("click",()=>showCachedConditionPhoto(vehicle.id,report,panel)); panel.append(photoButton);
            }
          });
        }
        if(permission("guest_valuables")) {
          const title=document.createElement("strong"); title.textContent="Guest Valuables"; panel.append(title);
          const values=cached.guest_valuables;
          if(!values) { const p=document.createElement("p"); p.textContent="No cached Guest Valuables declaration."; panel.append(p); }
          else {
            const d=values.declaration || {}; const p=document.createElement("p");
            p.textContent=(d.declaration_status || "Declaration")+" — "+(d.description || "No description")+" — Delivery: "+(d.delivery_status || "pending"); panel.append(p);
            (values.items || []).forEach(item=>{const row=document.createElement("p");row.textContent=[item.item_type,item.description,item.quantity,item.return_status].filter(v=>v!==null&&v!==undefined&&v!=="").join(" — ");panel.append(row);});
            if(d.photo_available && permission("view_vehicle_photos")) {
              const photoButton=document.createElement("button");photoButton.type="button";photoButton.className="secondary";
              photoButton.textContent=values.photo_data_url ? "Show Saved Valuables Photo" : "Save Valuables Photo for Offline";
              photoButton.addEventListener("click",()=>showCachedValuablesPhoto(vehicle.id,values,panel));panel.append(photoButton);
            }
          }
        }
      }); div.append(toggle,panel);
    }
    if(permission("view_all_vehicles")) {
      const historyButton=document.createElement("button");
      historyButton.type="button";
      historyButton.className="secondary";
      historyButton.textContent="View Cached Vehicle History";
      const historyPanel=document.createElement("div");
      historyPanel.hidden=true;
      historyButton.addEventListener("click",()=>{
        historyPanel.hidden=!historyPanel.hidden;
        if(!historyPanel.hidden) renderCachedVehicleHistory(vehicle,historyPanel);
      });
      div.append(historyButton,historyPanel);
    }
    container.appendChild(div);
  });
}

function searchVehicles() {
  const q=$("searchInput").value.trim().toLowerCase();
  const vehicles=vaultData.vehicles || [];
  const matches=vehicles.filter(v=>{
    return [
      v.ticket_number,v.plate_number,v.plate_code,v.guest_name,
      v.room_number,v.car_type,v.emirate
    ].some(value=>String(value || "").toLowerCase().includes(q));
  });
  renderVehicles(matches);
}


function normalizedSearchValue(value) {
  return String(value || "").toUpperCase().replace(/[^A-Z0-9]/g,"");
}

function searchCachedValue(value) {
  const q=normalizedSearchValue(value);
  if(!q) { showMessage("Enter a ticket number or plate value."); return; }
  $("searchInput").value=String(value).trim();
  const vehicles=vaultData.vehicles || [];
  const matches=vehicles.filter(v=>{
    const fields=[v.ticket_number,v.plate_number,v.plate_code,
      String(v.plate_code||"")+String(v.plate_number||"")];
    return fields.some(field=>normalizedSearchValue(field).includes(q));
  });
  renderVehicles(matches);
  if(!matches.length) showMessage("No matching vehicle in the saved offline snapshot. Refresh vehicle data while online.");
  else showMessage(matches.length+" saved vehicle record(s) found.");
}

function renderCachedVehicleHistory(vehicle,host) {
  host.replaceChildren();
  const heading=document.createElement("strong");
  heading.textContent="Cached Vehicle History — "+(vehicle.ticket_number || "WITHOUT TICKET");
  host.append(heading);
  const summary=document.createElement("p");
  summary.textContent=[
    "Plate: "+[vehicle.plate_code,vehicle.plate_number].filter(Boolean).join(" "),
    "Emirate: "+(vehicle.emirate||"-"),
    "Vehicle: "+(vehicle.car_type||vehicle.vehicle_model||"-"),
    "Received: "+(vehicle.received_time||"-"),
    "Received by: "+(vehicle.received_staff_name||"-"),
    "Delivered: "+(vehicle.delivery_time||"Pending"),
    "Delivered by: "+(vehicle.delivery_staff_name||"-"),
    "Status: "+(vehicle.offline_delivery_pending?"Delivery pending sync":vehicle.delivery_time?"Delivered":"Parked")
  ].join(" | ");
  host.append(summary);
  const details=vehicle.offline_details || {};
  const events=details.vehicle_events || [];
  const title=document.createElement("strong");
  title.textContent="Recorded Event Timeline";
  host.append(title);
  if(!events.length) {
    const empty=document.createElement("p");
    empty.textContent="No event timeline was included in the last downloaded snapshot.";
    host.append(empty);
  }
  events.forEach(event=>{
    const row=document.createElement("p");
    let detail=event.details || {};
    if(typeof detail==="string") { try { detail=JSON.parse(detail); } catch(e) { detail={}; } }
    row.textContent=[event.event_time,event.event_type,event.staff_name||event.created_by,
      detail.ticket_type||detail.receiver_type||detail.police_report_reference].filter(Boolean).join(" — ");
    host.append(row);
  });
  if(permission("view_condition_reports")) {
    const reports=details.condition_reports || [];
    const label=document.createElement("strong");
    label.textContent="Vehicle Condition / Damage Reports";
    host.append(label);
    reports.forEach(report=>{
      const row=document.createElement("p");
      row.textContent=[report.report_stage,report.condition_label,report.remarks,report.created_by,report.created_at].filter(Boolean).join(" — ");
      host.append(row);
    });
    if(!reports.length) { const empty=document.createElement("p"); empty.textContent="No cached condition reports."; host.append(empty); }
  }
}

function reportVehiclesForDate(date) {
  return (vaultData.vehicles || []).filter(v=>String(v.received_time||"").slice(0,10)===date);
}

function renderPhase6Reports() {
  const host=$("offlineReportResults");
  if(!host || !vaultData || !permission("view_reports")) return;
  host.replaceChildren();
  if(!permission("view_all_vehicles")) {
    host.textContent="Your account's server report is scoped to records not included in the current offline vehicle cache. Downloading a broader dataset is not permitted.";
    return;
  }
  const date=$("offlineReportDate").value || localDateTime().slice(0,10);
  const month=$("offlineReportMonth").value || date.slice(0,7);
  const vehicles=vaultData.vehicles || [];
  const received=vehicles.filter(v=>String(v.received_time||"").slice(0,10)===date).length;
  const delivered=vehicles.filter(v=>String(v.delivery_time||"").slice(0,10)===date).length;
  const pending=vehicles.filter(v=>{
    const receivedDate=String(v.received_time||"").slice(0,10);
    const deliveredDate=String(v.delivery_time||"").slice(0,10);
    return receivedDate && receivedDate<=date && (!deliveredDate || deliveredDate>date);
  }).length;
  const monthReceived=vehicles.filter(v=>String(v.received_time||"").slice(0,7)===month).length;
  const monthDelivered=vehicles.filter(v=>String(v.delivery_time||"").slice(0,7)===month).length;
  const monthPending=vehicles.filter(v=>String(v.received_time||"").slice(0,7)===month && !v.delivery_time).length;
  const lines=[
    "Daily report — "+date,
    "Vehicles received: "+received,
    "Vehicles delivered: "+delivered,
    "Vehicles pending at end of selected date: "+pending,
    "Monthly report — "+month,
    "Vehicles received: "+monthReceived,
    "Vehicles delivered: "+monthDelivered,
    "Currently pending from this month: "+monthPending,
    "Snapshot downloaded: "+(vaultData.last_vehicle_update||"Unknown")
  ];
  const p=document.createElement("p");
  p.textContent=lines.join(" | ");
  host.append(p);
}

function exportOfflineReportCsv() {
  if(!permission("view_reports") || !permission("view_all_vehicles")) {
    showMessage("Full offline report export is not available for this account's cached data.");
    return;
  }
  const date=$("offlineReportDate").value || localDateTime().slice(0,10);
  const rows=(vaultData.vehicles||[]).filter(v=>
    String(v.received_time||"").slice(0,10)===date ||
    String(v.delivery_time||"").slice(0,10)===date
  );
  const columns=["ticket_number","plate_number","plate_code","emirate","car_type","received_time",
    "received_staff_name","delivery_time","delivery_staff_name","delivery_reason"];
  const quote=value=>'"'+String(value??"").replace(/"/g,'""')+'"';
  const csv=[columns.join(","),...rows.map(v=>columns.map(key=>quote(v[key])).join(","))].join("\r\n");
  const blob=new Blob(["\ufeff"+csv],{type:"text/csv;charset=utf-8"});
  const url=URL.createObjectURL(blob);
  const link=document.createElement("a");
  link.href=url;
  link.download="IPS_Offline_Report_"+date+".csv";
  document.body.append(link); link.click(); link.remove();
  URL.revokeObjectURL(url);
  showMessage("Offline report CSV exported from the saved snapshot.");
}

let offlineBarcodeStream=null;
let offlineBarcodeDetector=null;
let offlineBarcodeFrame=0;
async function startOfflineBarcodeScanner() {
  if(!permission("use_barcode_scanner") || !permission("use_qr_scanner")) {
    showMessage("Barcode / QR scanner permission required."); return;
  }
  if(!("BarcodeDetector" in window)) {
    showMessage("This browser does not support native barcode detection. Use a USB / Bluetooth scanner or enter the value manually.");
    return;
  }
  if(!navigator.mediaDevices?.getUserMedia) {
    showMessage("Camera access is unavailable. Use manual scanner input.");
    return;
  }
  try {
    const supported=await BarcodeDetector.getSupportedFormats();
    const formats=["qr_code","code_128","code_39","codabar","ean_13","ean_8","upc_a","upc_e","itf","data_matrix","pdf417","aztec"].filter(x=>supported.includes(x));
    if(!formats.length) throw new Error("No supported barcode formats were found.");
    offlineBarcodeDetector=new BarcodeDetector({formats});
    offlineBarcodeStream=await navigator.mediaDevices.getUserMedia({video:{facingMode:{ideal:"environment"}},audio:false});
    const video=$("offlineBarcodeVideo");
    video.srcObject=offlineBarcodeStream; video.style.display="block";
    await video.play();
    $("startOfflineBarcodeButton").disabled=true;
    $("stopOfflineBarcodeButton").disabled=false;
    $("offlineBarcodeStatus").textContent="Camera active. Hold a supported barcode or QR code in view.";
    const scanFrame=async()=>{
      if(!offlineBarcodeStream || !offlineBarcodeDetector) return;
      try {
        if(video.readyState>=2) {
          const codes=await offlineBarcodeDetector.detect(video);
          if(codes.length && codes[0].rawValue) {
            $("offlineBarcodeValue").value=codes[0].rawValue.trim();
            stopOfflineBarcodeScanner();
            $("offlineBarcodeStatus").textContent="Code scanned. Searching the saved vehicle snapshot.";
            searchCachedValue($("offlineBarcodeValue").value);
            return;
          }
        }
      } catch(error) {}
      offlineBarcodeFrame=requestAnimationFrame(scanFrame);
    };
    offlineBarcodeFrame=requestAnimationFrame(scanFrame);
  } catch(error) {
    stopOfflineBarcodeScanner();
    $("offlineBarcodeStatus").textContent=error.message || "Camera scanner could not start.";
    showMessage($("offlineBarcodeStatus").textContent);
  }
}
function stopOfflineBarcodeScanner() {
  if(offlineBarcodeFrame) cancelAnimationFrame(offlineBarcodeFrame);
  offlineBarcodeFrame=0;
  if(offlineBarcodeStream) offlineBarcodeStream.getTracks().forEach(track=>track.stop());
  offlineBarcodeStream=null; offlineBarcodeDetector=null;
  const video=$("offlineBarcodeVideo");
  if(video) { video.pause(); video.srcObject=null; video.style.display="none"; }
  if($("startOfflineBarcodeButton")) $("startOfflineBarcodeButton").disabled=false;
  if($("stopOfflineBarcodeButton")) $("stopOfflineBarcodeButton").disabled=true;
}

function addQueue(operationType,data,extra={}) {
  const item={
    operation_id:uid(),
    operation_type:operationType,
    data,
    status:"Waiting",
    created_at:new Date().toISOString(),
    ...extra
  };
  vaultData.queue.push(item);
  return item;
}

const offlineDamageMarks={receive:[],delivery:[]};
const offlineDamageColors={red:"#d21f3c",blue:"#28669b",green:"#1d9b63"};
function setupOfflineDamageDiagram(stage,svgId,layerId,clearId){
  const svg=$(svgId),layer=$(layerId),clear=$(clearId);
  const prefix=stage==="receive"?"offlineReceive":"offlineDelivery";
  const colorSelect=$(prefix+"DamageColor");
  const deleteButton=$(prefix==="offlineReceive"?"deleteOfflineReceiveMark":"deleteOfflineDeliveryMark");
  const count=$(prefix+"DamageCount");
  if(!svg||!layer||!clear||!colorSelect||!deleteButton||!count)return;

  let selected=-1;
  const defaultColor=stage==="receive"?"red":"blue";
  colorSelect.value=defaultColor;

  function draw(){
    layer.replaceChildren();
    offlineDamageMarks[stage].forEach((m,index)=>{
      const c=document.createElementNS("http://www.w3.org/2000/svg","circle");
      c.setAttribute("cx",m.x);
      c.setAttribute("cy",m.y);
      c.setAttribute("r",index===selected?"11":"9");
      c.setAttribute("fill",offlineDamageColors[m.color]||offlineDamageColors[defaultColor]);
      c.setAttribute("stroke","#fff");
      c.setAttribute("stroke-width",index===selected?"4":"2");
      c.style.cursor="pointer";
      c.addEventListener("pointerdown",e=>{
        e.preventDefault();
        e.stopPropagation();
        selected=index;
        colorSelect.value=offlineDamageMarks[stage][index].color;
        draw();
      });
      layer.appendChild(c);
    });
    deleteButton.disabled=selected<0;
    count.textContent=offlineDamageMarks[stage].length+" marks"+
      (selected>=0?" · Mark "+(selected+1)+" selected":"");
  }

  svg.addEventListener("pointerdown",e=>{
    if(e.target.closest("circle"))return;
    if(offlineDamageMarks[stage].length>=100)return;
    const matrix=svg.getScreenCTM();
    if(!matrix)return;
    const point=svg.createSVGPoint();
    point.x=e.clientX;
    point.y=e.clientY;
    const q=point.matrixTransform(matrix.inverse());
    if(q.x<0||q.x>600||q.y<0||q.y>300)return;
    offlineDamageMarks[stage].push({
      x:Math.round(q.x*10)/10,
      y:Math.round(q.y*10)/10,
      color:offlineDamageColors[colorSelect.value]?colorSelect.value:defaultColor
    });
    selected=offlineDamageMarks[stage].length-1;
    draw();
  });

  colorSelect.addEventListener("change",()=>{
    if(selected<0||!offlineDamageMarks[stage][selected])return;
    offlineDamageMarks[stage][selected].color=
      offlineDamageColors[colorSelect.value]?colorSelect.value:defaultColor;
    draw();
  });

  deleteButton.addEventListener("click",()=>{
    if(selected<0)return;
    offlineDamageMarks[stage].splice(selected,1);
    selected=-1;
    draw();
  });

  clear.addEventListener("click",()=>{
    offlineDamageMarks[stage]=[];
    selected=-1;
    draw();
  });

  draw();
}
async function offlineConditionPayload(stage){
  const prefix=stage==="receive"?"receive":"delivery";
  const fileInput=$(prefix+"_condition_photo");
  let photoBase64="",photoMime="",photoFilename="";
  const file=fileInput&&fileInput.files&&fileInput.files[0];
  if(file){
    if(file.size>5*1024*1024)throw new Error("Condition photo must be 5 MB or smaller.");
    if(!["image/jpeg","image/png","image/webp"].includes(file.type))throw new Error("Condition photo must be JPG, PNG or WEBP.");
    photoBase64=toBase64(await file.arrayBuffer());photoMime=file.type;photoFilename=file.name;
  }
  const reason=$(prefix+"_condition_reason").value.trim();
  if(reason.length<3)throw new Error("Condition inspection reason is required.");
  return {condition_label:$(prefix+"_condition_label").value,
    damage_marks:offlineDamageMarks[stage],remarks:$(prefix+"_condition_remarks").value.trim(),
    reason,photo_base64:photoBase64,photo_mime:photoMime,photo_filename:photoFilename};
}


let guestValuablesDraft = null;
let guestValuablesDelivery = null;

async function readGuestValuablesPhoto() {
  const input = $("valuables_item_photo");
  const file = input?.files?.[0];
  if (!file) return null;
  if (!["image/jpeg", "image/png", "image/webp"].includes(file.type) || file.size > 5 * 1024 * 1024) {
    throw new Error("Photo must be JPG, PNG or WebP and no larger than 5 MB.");
  }
  return await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({data_url:String(reader.result), mime_type:file.type, filename:file.name});
    reader.onerror = () => reject(new Error("Photo could not be read."));
    reader.readAsDataURL(file);
  });
}

function resetGuestValuablesDraft() {
  guestValuablesDraft = null;
  if ($("valuables_declaration")) $("valuables_declaration").value = "";
  if ($("valuables_item_description")) $("valuables_item_description").value = "";
  if ($("valuables_item_photo")) $("valuables_item_photo").value = "";
  if ($("valuables_receive_items")) $("valuables_receive_items").hidden = true;
}

async function saveReceiving() {
  if(!permission("operate")) {
    showMessage("You do not have permission to receive vehicles.");
    return;
  }

  const ticketType=$("received_ticket_type").value;
  const plate=$("plate_number").value.trim();
  const emirate=$("emirate").value;
  const carType=$("car_type").value;
  const ticket=$("ticket_number").value.trim();

  if(!plate || !emirate || !carType) {
    showMessage("Plate number, Emirate, and Car Brand are required.");
    return;
  }
  if(ticketType==="with_ticket" && !ticket) {
    showMessage("Please enter the ticket number.");
    return;
  }

  let conditionReport;
  try { conditionReport=await offlineConditionPayload("receive"); }
  catch(error) { showMessage(error.message || "Condition report is invalid."); return; }

  const data={
    received_ticket_type:ticketType,
    ticket_number:ticket,
    plate_number:plate,
    plate_code:$("plate_code").value.trim(),
    emirate,
    emirate_arabic:$("emirate_arabic").value.trim(),
    plate_category:$("plate_category").value,
    car_type:carType,
    color:$("color").value,
    shift:$("shift").value || "Morning",
    guest_type:$("guest_type").value,
    received_staff_id:$("received_staff_id").value || "self",
    guest_name:$("guest_name").value.trim(),
    room_number:$("room_number").value.trim(),
    guest_contact_country:$("guest_contact_country").value,
    guest_contact_country_code:$("guest_contact_country_code").value,
    guest_contact_number:$("guest_contact_number").value.trim(),
    vehicle_model:$("vehicle_model").value.trim(),
    mulkiya_number:$("mulkiya_number").value.trim(),
    mulkiya_expiry_date:$("mulkiya_expiry_date").value,
    key_status:$("key_status").value,
    vehicle_issue:$("vehicle_issue").value,
    vehicle_issue_details:$("vehicle_issue_details").value.trim(),
    parking_location:$("parking_location").value.trim(),
    payment_amount:$("payment_amount").value.trim(),
    payment_method:$("payment_method").value,
    payment_reference:$("payment_reference").value.trim(),
    payment_status:$("payment_status").value,
    remarks:$("remarks").value.trim(),
    condition_report:conditionReport
  };

  const localId="local-"+uid();
  const localTicket=ticketType==="with_ticket" ? ticket : "OFFLINE-"+uid().slice(0,8);

  vaultData.vehicles.unshift({
    id:localId,
    ticket_number:localTicket,
    plate_number:plate,
    plate_code:data.plate_code,
    emirate,
    car_type:carType,
    color:data.color,
    guest_type:data.guest_type,
    guest_name:data.guest_name,
    room_number:data.room_number,
    guest_contact_number:data.guest_contact_number,
    vehicle_model:data.vehicle_model,
    received_time:localDateTime(),
    received_staff_name:"Offline Entry",
    received_ticket_type:ticketType,
    delivery_time:null,
    offline_record:true,
    offline_details:{condition_reports:[{
      id:"local-"+uid(),report_stage:"receiving",condition_label:conditionReport.condition_label,
      damage_marks:conditionReport.damage_marks,remarks:conditionReport.remarks,
      created_by:currentUsername,created_at:new Date().toISOString(),
      photo_available:!!conditionReport.photo_base64,
      photo_data_url:conditionReport.photo_base64 ? "data:"+conditionReport.photo_mime+";base64,"+conditionReport.photo_base64 : null
    }],guest_valuables:null}
  });


const valuablesChoice = $("valuables_declaration")?.value || "";
if (valuablesChoice) {
  if (!permission("guest_valuables")) { showMessage("Guest Valuables permission required."); return; }
  if (!["items_declared", "none_declared"].includes(valuablesChoice)) {
    showMessage("Select Yes or No for Guest Valuables."); return;
  }
  let description = "";
  let photo = null;
  if (valuablesChoice === "items_declared") {
    description = ($("valuables_item_description")?.value || "").trim();
    if (!description || description.length > 500) {
      showMessage("Enter a valuables description (maximum 500 characters)."); return;
    }
    try { photo = await readGuestValuablesPhoto(); }
    catch (error) { showMessage(error.message); return; }
  }
  data.guest_valuables = {declaration_status:valuablesChoice, description, photo, items:[]};
  const localVehicle=vaultData.vehicles.find(v=>v.id===localId);
  if(localVehicle) localVehicle.offline_details.guest_valuables={
    declaration:{declaration_status:valuablesChoice,description,photo_available:!!photo,delivery_status:"pending"},
    items:[],photo_data_url:photo && photo.data_url ? photo.data_url : null
  };
}

addQueue("receiving",data,{local_vehicle_id:localId});
  resetGuestValuablesDraft();
  await encryptAndSave();
  $("clearOfflineReceiveMarks").click();
  showVaultStatus();
  showQueue();
  searchVehicles();
  $("ticket_number").value="";
  $("plate_number").value="";
  $("plate_code").value="";
  $("guest_name").value="";
  $("room_number").value="";
  $("guest_contact_country").value="";$("guest_contact_country_code").value="";$("guest_contact_number").value="";
  $("vehicle_model").value="";$("mulkiya_number").value="";$("mulkiya_expiry_date").value="";
  $("key_status").value="";$("vehicle_issue").value="";$("vehicle_issue_details").value="";
  $("parking_location").value="";
  $("payment_amount").value="";
  $("payment_method").value="";
  $("payment_reference").value="";
  $("payment_status").value="unpaid";
  $("remarks").value="";
  showMessage("Vehicle received and saved securely on this device. Sync is pending.");
}


async function loadGuestValuablesDelivery(vehicleId) {
  const host = $("valuables_delivery_list");
  if (!host) return;
  host.replaceChildren();
  guestValuablesDelivery = null;
  if (!permission("guest_valuables")) { host.textContent = "Guest Valuables access is not available."; return; }
  try {
    const vehicle=(vaultData.vehicles || []).find(v=>String(v.id)===String(vehicleId));
    let cached=vehicle && vehicle.offline_details && vehicle.offline_details.guest_valuables;
    if (!cached && navigator.onLine) {
      const response = await fetch("/api/guest-valuables/" + encodeURIComponent(vehicleId),
        {credentials:"same-origin", cache:"no-store"});
      const result = await response.json();
      if (!response.ok || !result.ok) throw new Error(result.message || "Could not load Guest Valuables.");
      cached=result.declaration ? {declaration:result.declaration,items:result.items || []} : null;
      if (vehicle) { vehicle.offline_details=vehicle.offline_details || {}; vehicle.offline_details.guest_valuables=cached; await encryptAndSave(); }
    }
    if (!cached || !cached.declaration) { host.textContent = navigator.onLine ? "No Guest Valuables declaration found for this vehicle." : "Guest Valuables are not cached. Connect once and refresh Offline Data."; return; }
    const declaration=cached.declaration;
    if (declaration.delivery_status === "completed") { host.textContent = "Guest Valuables delivery has already been completed."; return; }
    guestValuablesDelivery = declaration;
    const title=document.createElement("strong"); title.textContent=declaration.declaration_status === "none_declared" ? "No Valuables Declared" : "Guest declared valuables"; host.append(title);
    if (declaration.description) { const description=document.createElement("p"); description.textContent=declaration.description; host.append(description); }
    (cached.items || []).forEach(item=>{const row=document.createElement("p");row.textContent=[item.item_type,item.description,item.quantity,item.return_status].filter(Boolean).join(" — ");host.append(row);});
    if (declaration.photo_available && permission("view_vehicle_photos")) {
      const photo=document.createElement("img"); photo.alt="Guest valuables photo"; photo.style.maxWidth="100%"; photo.style.maxHeight="240px";
      if (cached.photo_data_url) photo.src=cached.photo_data_url;
      else if (navigator.onLine) { const response=await fetch("/api/guest-valuables/"+encodeURIComponent(vehicleId)+"/photo",{credentials:"same-origin",cache:"no-store"}); if(response.ok){const blob=await response.blob();cached.photo_data_url=await blobToDataUrl(blob);await encryptAndSave();photo.src=cached.photo_data_url;} }
      if(photo.src) host.append(photo); else {const note=document.createElement("p");note.textContent="Photo is not saved on this device yet.";host.append(note);}
    }
    const note=document.createElement("p"); note.textContent="Valuables will be marked delivered when vehicle delivery is successfully synced."; host.append(note);
  } catch (error) { host.textContent = error.message || "Guest Valuables could not be loaded."; }
}

function blobToDataUrl(blob) {
  return new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result));reader.onerror=()=>reject(new Error("Photo could not be cached."));reader.readAsDataURL(blob);});
}
async function showCachedConditionPhoto(vehicleId, report, host) {
  if (!report.photo_data_url) {
    if (!navigator.onLine) { showMessage("Connect to the internet once to save this condition photo."); return; }
    const response=await fetch("/vehicle_condition_photo/"+encodeURIComponent(report.id),{credentials:"same-origin",cache:"no-store"});
    if(!response.ok){showMessage("Condition photo could not be downloaded.");return;}
    report.photo_data_url=await blobToDataUrl(await response.blob()); await encryptAndSave();
  }
  const img=document.createElement("img");img.src=report.photo_data_url;img.alt="Vehicle condition photo";img.style.maxWidth="100%";img.style.maxHeight="240px";host.append(img);
}
async function showCachedValuablesPhoto(vehicleId, values, host) {
  if (!values.photo_data_url) {
    if (!navigator.onLine) { showMessage("Connect to the internet once to save this valuables photo."); return; }
    const response=await fetch("/api/guest-valuables/"+encodeURIComponent(vehicleId)+"/photo",{credentials:"same-origin",cache:"no-store"});
    if(!response.ok){showMessage("Valuables photo could not be downloaded.");return;}
    values.photo_data_url=await blobToDataUrl(await response.blob()); await encryptAndSave();
  }
  const img=document.createElement("img");img.src=values.photo_data_url;img.alt="Guest valuables photo";img.style.maxWidth="100%";img.style.maxHeight="240px";host.append(img);
}
function renderPaymentChoices() {
  const select=$("payment_vehicle_id"), q=$("payment_vehicle_search").value.trim().toLowerCase();
  const selected=select.value; select.replaceChildren();
  const first=document.createElement("option");first.value="";first.textContent="Select vehicle";select.append(first);
  (vaultData.vehicles || []).filter(v=>!String(v.id).startsWith("local-") && !v.payment_archived &&
    [v.ticket_number,v.plate_number,v.guest_name,v.room_number].some(x=>String(x||"").toLowerCase().includes(q)))
    .forEach(v=>{const option=document.createElement("option");option.value=v.id;option.textContent=(v.ticket_number||"-")+" | "+(v.plate_number||"-")+" | "+(v.guest_name||"-");select.append(option);});
  if(selected) select.value=selected;
}
function loadPaymentForm() {
  const vehicle=(vaultData.vehicles || []).find(v=>String(v.id)===String($("payment_vehicle_id").value));
  if(!vehicle){showMessage("Select a vehicle first.");return;}
  $("offline_payment_amount").value=vehicle.payment_amount ?? "";
  $("offline_payment_method").value=vehicle.payment_method || "";
  $("offline_payment_reference").value=vehicle.payment_reference || "";
  $("offline_payment_status").value=vehicle.payment_status || "unpaid";
}
async function savePaymentUpdate() {
  if(!permission("edit_payments")){showMessage("Payment editing permission required.");return;}
  const vehicle=(vaultData.vehicles || []).find(v=>String(v.id)===String($("payment_vehicle_id").value));
  if(!vehicle || vehicle.payment_archived){showMessage("Select an active, non-archived payment record.");return;}
  const reason=$("offline_payment_reason").value.trim();
  const amount=$("offline_payment_amount").value.trim();
  const method=$("offline_payment_method").value;
  const reference=$("offline_payment_reference").value.trim();
  const status=$("offline_payment_status").value;
  if(reason.length<3){showMessage("Enter a payment correction reason (at least 3 characters).");return;}
  if(amount && (!Number.isFinite(Number(amount)) || Number(amount)<0 || Number(amount)>99999999)){showMessage("Enter a valid payment amount.");return;}
  if(!["unpaid","paid","partial","refunded"].includes(status)){showMessage("Select a valid payment status.");return;}
  if((vaultData.queue || []).some(q=>q.operation_type==="payment_update" && String(q.data.vehicle_id)===String(vehicle.id))){showMessage("A payment update for this vehicle is already waiting to sync.");return;}
  const data={vehicle_id:vehicle.id,payment_amount:amount,payment_method:method,payment_reference:reference,payment_status:status,reason};
  addQueue("payment_update",data);
  vehicle.payment_amount=amount ? Number(Number(amount).toFixed(2)) : null;
  vehicle.payment_method=method || null; vehicle.payment_reference=reference || null; vehicle.payment_status=status;
  await encryptAndSave(); showVaultStatus(); showQueue(); renderPaymentChoices();
  $("offline_payment_reason").value=""; showMessage("Payment update saved securely on this device. Server sync is pending.");
}

async function saveDelivery() {
  if(!permission("operate")) {
    showMessage("You do not have permission to deliver vehicles.");
    return;
  }

  const vehicleId=$("delivery_vehicle_id").value;
  if(!vehicleId) {
    showMessage("Please select a vehicle before searching.");
    return;
  }

  const reason=$("delivery_reason").value;
  const identityType=$("delivery_identity_type").value;
  const identityNumber=$("delivery_identity_number").value.trim();
  const receiverType=$("receiver_type").value;

  if(reason!=="normal_ticket" && (!identityType || !identityNumber)) {
    showMessage("Identity details are required for Missing/Without Ticket deliveries.");
    return;
  }
  if(!receiverType) {
    showMessage("Please select the receiver type.");
    return;
  }
  if(receiverType==="guest" && !$("guest_receiver_name").value.trim()) {
    showMessage("Guest receiver name is required.");
    return;
  }
  if(receiverType==="staff" && !$("delivery_staff_id").value) {
    showMessage("Please select the delivery staff member.");
    return;
  }

  const date=$("delivery_date").value || localDateTime().slice(0,10);
  const hour=String($("delivery_hour").value).padStart(2,"0");
  const minute=String($("delivery_minute").value).padStart(2,"0");

  if(!/^\d{2}$/.test(hour) || Number(hour)>23 ||
     !/^\d{2}$/.test(minute) || Number(minute)>59) {
    showMessage("Please enter a valid delivery hour and minute.");
    return;
  }

  let conditionReport;
  try { conditionReport=await offlineConditionPayload("delivery"); }
  catch(error) { showMessage(error.message || "Condition report is invalid."); return; }

  const data={
    vehicle_id:vehicleId,
    delivery_reason:reason,
    delivery_identity_type:identityType,
    delivery_identity_number:identityNumber,
    delivery_country_code:$("delivery_country_code").value,
    receiver_type:receiverType,
    delivery_staff_id:$("delivery_staff_id").value,
    guest_receiver_name:$("guest_receiver_name").value.trim(),
    delivery_date:date,
    delivery_hour:hour,
    delivery_minute:minute,
    delivery_remarks:$("delivery_remarks").value.trim(),
    payment_amount:$("delivery_payment_amount").value.trim(),
    payment_method:$("delivery_payment_method").value,
    payment_reference:$("delivery_payment_reference").value.trim(),
    payment_status:$("delivery_payment_status").value,
    condition_report:conditionReport
  };

  const vehicle=vaultData.vehicles.find(v=>String(v.id)===String(vehicleId));
  const alreadyQueued=(vaultData.queue || []).some(item=>
    item.operation_type==="delivery" &&
    String(item.data.vehicle_id)===String(vehicleId)
  );

  if(!vehicle || vehicle.delivery_time || vehicle.offline_delivery_pending || alreadyQueued) {
    showMessage("Vehicle is unavailable or its delivery is already pending sync.");
    return;
  }

  addQueue("delivery",data);
  vehicle.offline_details=vehicle.offline_details || {condition_reports:[],guest_valuables:null};
  vehicle.offline_details.condition_reports=vehicle.offline_details.condition_reports || [];
  vehicle.offline_details.condition_reports.push({
    id:"local-"+uid(),report_stage:"delivery",condition_label:conditionReport.condition_label,
    damage_marks:conditionReport.damage_marks,remarks:conditionReport.remarks,
    created_by:currentUsername,created_at:new Date().toISOString(),
    photo_available:!!conditionReport.photo_base64,
    photo_data_url:conditionReport.photo_base64 ? "data:"+conditionReport.photo_mime+";base64,"+conditionReport.photo_base64 : null
  });
  vehicle.offline_delivery_pending=true;
  vehicle.offline_delivery_time=date+"T"+hour+":"+minute;
  vehicle.delivery_staff_name="Offline Delivery";
  await encryptAndSave();
  $("clearOfflineDeliveryMarks").click();
  showVaultStatus();
  showQueue();
  searchVehicles();
  $("delivery_vehicle_id").value="";
  $("selectedVehicle").textContent="Select a pending vehicle from Search Results.";
  $("delivery_identity_number").value="";
  $("delivery_remarks").value="";
  $("delivery_payment_amount").value="";
  $("delivery_payment_method").value="";
  $("delivery_payment_reference").value="";
  $("delivery_payment_status").value="";
  showMessage("Delivery saved securely on this device. Server sync is pending.");
}

async function saveCheckout() {
  if(!permission("guest_checkout")) {
    showMessage("Guest check-out is not permitted for this account.");
    return;
  }
  const guestName=$("checkout_guest_name").value.trim();
  const room=$("checkout_room_number").value.trim();
  if(!guestName && !room) {
    showMessage("Guest name or room number is required.");
    return;
  }

  const date=$("checkout_date").value || localDateTime().slice(0,10);
  const time=$("checkout_time").value || localDateTime().slice(11,16);

  const data={
    guest_name:guestName,
    room_number:room,
    remarks:$("checkout_remarks").value.trim(),
    checkout_date:date,
    checkout_time:time
  };

  addQueue("guest_checkout",data);
  const linked=(vaultData.vehicles || []).filter(v=>
    !v.delivery_time &&
    ((!room || String(v.room_number || "")===room) &&
     (!guestName || String(v.guest_name || "")===guestName))
  );
  linked.forEach(v=>{v.offline_checkout_pending=true;});

  await encryptAndSave();
  showVaultStatus();
  showQueue();
  $("checkout_guest_name").value="";
  $("checkout_room_number").value="";
  $("checkout_remarks").value="";
  showMessage("Guest Check-Out saved securely on this device. Sync is pending.");
}


function featurePermission(name) {
  return !!(vaultData && vaultData.config && vaultData.config.permissions && vaultData.config.permissions[name]);
}

function renderFeatureSnapshot() {
  const waitingHost = $("shortWaitingList");
  const observationHost = $("vehicleObservationList");
  if (waitingHost) {
    waitingHost.replaceChildren();
    const rows = ((vaultData.feature_snapshot && vaultData.feature_snapshot.short_time_waiting) || []).filter(row=>!['departed','departed_pending_sync'].includes(row.status));
    if (!rows.length) waitingHost.textContent = "No cached active waiting entries.";
    rows.forEach(row => {
      const card = document.createElement("div"); card.className = "vehicle";
      const p = document.createElement("p");
      p.textContent = [row.plate_number, row.plate_code, row.emirate, row.vehicle_description,
        row.guest_name, row.room_number, row.parking_location, row.wait_minutes + " min",
        "Expected: " + row.expected_departure_at].filter(Boolean).join(" — ");
      card.append(p);
      if (featurePermission("operate")) {
        const button = document.createElement("button"); button.type = "button";
        button.textContent = "Mark Departed (Queue Offline)";
        button.addEventListener("click", async () => {
          if ((vaultData.queue || []).some(q => q.operation_type === "short_time_waiting_depart" && String(q.data.waiting_id) === String(row.id))) {
            showMessage("This departure is already waiting to sync."); return;
          }
          addQueue("short_time_waiting_depart", {waiting_id: row.id});
          row.status = "departed_pending_sync";
          await encryptAndSave(); showQueue(); renderFeatureSnapshot();
          showMessage("Departure saved securely. Server update is pending sync.");
        }); card.append(button);
      }
      waitingHost.append(card);
    });
  }
  const historyHost=$("shortWaitingHistory");
  if(historyHost) {
    historyHost.replaceChildren();
    const snapshot=vaultData.feature_snapshot || {};
    const history=[...(snapshot.short_time_waiting_history || []), ...(snapshot.short_time_waiting || []).filter(row=>['departed','departed_pending_sync'].includes(row.status))];
    if(!history.length) historyHost.textContent="No cached waiting history.";
    history.forEach(row=>{const card=document.createElement("div");card.className="vehicle";const p=document.createElement("p");p.textContent=[row.plate_number,row.plate_code,row.guest_name,row.room_number,row.wait_minutes+" min",row.status,row.started_at,row.departed_at].filter(Boolean).join(" — ");card.append(p);historyHost.append(card);});
  }
  const manualHost=$("manualParkingObservationList");
  if(manualHost) {
    manualHost.replaceChildren();
    const manual=((vaultData.feature_snapshot && vaultData.feature_snapshot.manual_parking_observations) || []).filter(row=>!['resolved','resolved_pending_sync'].includes(row.status));
    if(!manual.length) manualHost.textContent="No cached active manual observations.";
    manual.forEach(row=>{const card=document.createElement("div");card.className="vehicle";const p=document.createElement("p");p.textContent=[row.observation_type,row.plate_number,row.plate_code,row.emirate,row.vehicle_description,row.guest_name,row.room_number,row.parking_location,row.notes,row.created_by].filter(Boolean).join(" — ");card.append(p);
      if(featurePermission("resolve_parking_observation") && !String(row.id).startsWith("local-")) {const wrap=document.createElement("div");const input=document.createElement("input");input.placeholder="Resolution note (min 3 characters)";const button=document.createElement("button");button.type="button";button.textContent="Resolve (Queue Offline)";button.addEventListener("click",async()=>{const note=input.value.trim();if(note.length<3){showMessage("Enter a resolution note of at least 3 characters.");return;}if((vaultData.queue||[]).some(q=>q.operation_type==="parking_observation_resolve" && String(q.data.observation_id)===String(row.id))){showMessage("This resolution is already waiting to sync.");return;}addQueue("parking_observation_resolve",{observation_id:row.id,resolution_note:note});row.status="resolved_pending_sync";await encryptAndSave();showQueue();renderFeatureSnapshot();showMessage("Resolution saved securely. Server update is pending sync.");});wrap.append(input,button);card.append(wrap);}
      manualHost.append(card);
    });
  }
  if (observationHost) {
    observationHost.replaceChildren();
    const snapshot = vaultData.feature_snapshot || {};
    const rows = [...(snapshot.pending_vehicle_observations || []), ...(snapshot.vehicle_observations || [])];
    if (!rows.length) observationHost.textContent = "No cached police vehicle observations.";
    rows.forEach(row => {
      const card = document.createElement("div"); card.className = "vehicle";
      const p = document.createElement("p");
      p.textContent = [row.observed_at, row.plate_number, row.plate_code, row.emirate,
        row.vehicle_description, row.guest_name, row.room_number, row.parking_location,
        row.police_report_reference, row.created_by, row.photo_available ? "Photo attached" : ""].filter(Boolean).join(" — ");
      card.append(p); observationHost.append(card);
    });
  }
}

async function saveShortWaitingOffline() {
  if (!featurePermission("operate")) { showMessage("Vehicle operation permission required."); return; }
  const plate = $("sw_plate_number").value.trim();
  const duration = Number($("sw_wait_minutes").value);
  if (!plate || ![5,10,20,30,45,60].includes(duration)) { showMessage("Enter a plate number and select a valid waiting duration."); return; }
  const data = {
    plate_number: plate, plate_code: $("sw_plate_code").value.trim(), emirate: $("sw_emirate").value.trim(),
    vehicle_description: $("sw_vehicle_description").value.trim(), guest_name: $("sw_guest_name").value.trim(),
    room_number: $("sw_room_number").value.trim(), contact_number: $("sw_contact_number").value.trim(),
    parking_location: $("sw_parking_location").value.trim(), wait_minutes: duration, notes: $("sw_notes").value.trim()
  };
  const item = addQueue("short_time_waiting_create", data, {local_waiting_id: "local-" + uid()});
  vaultData.feature_snapshot = vaultData.feature_snapshot || {};
  vaultData.feature_snapshot.short_time_waiting = vaultData.feature_snapshot.short_time_waiting || [];
  const now = new Date();
  vaultData.feature_snapshot.short_time_waiting.unshift({id:item.local_waiting_id, ...data,
    status:"active_pending_sync", started_at:now.toISOString(),
    expected_departure_at:new Date(now.getTime()+duration*60000).toISOString(), created_by:currentUsername});
  ["sw_plate_number","sw_plate_code","sw_emirate","sw_vehicle_description","sw_guest_name","sw_room_number","sw_contact_number","sw_parking_location","sw_notes"].forEach(id=>$(id).value="");
  $("sw_wait_minutes").value="";
  await encryptAndSave(); showQueue(); renderFeatureSnapshot();
  showMessage("Short-Time Waiting entry saved securely on this device. Sync is pending.");
}


async function saveManualParkingObservationOffline() {
  if(!featurePermission("record_parking_observation")){showMessage("Manual parking observation permission required.");return;}
  const type=$("pm_observation_type").value, plate=$("pm_plate_number").value.trim();
  if(!["without_ticket","wrong_parking"].includes(type) || !plate){showMessage("Select an observation type and enter a plate number.");return;}
  const data={observation_type:type,plate_number:plate,plate_code:$("pm_plate_code").value.trim(),emirate:$("pm_emirate").value.trim(),vehicle_description:$("pm_vehicle_description").value.trim(),room_number:$("pm_room_number").value.trim(),guest_name:$("pm_guest_name").value.trim(),contact_number:$("pm_contact_number").value.trim(),parking_location:$("pm_parking_location").value.trim(),notes:$("pm_notes").value.trim()};
  const localId="local-"+uid();
  addQueue("parking_observation_create",data,{local_observation_id:localId});
  vaultData.feature_snapshot=vaultData.feature_snapshot||{};
  vaultData.feature_snapshot.manual_parking_observations=vaultData.feature_snapshot.manual_parking_observations||[];
  vaultData.feature_snapshot.manual_parking_observations.unshift({id:localId,...data,status:"active_pending_sync",observed_at:new Date().toISOString(),created_by:currentUsername});
  ["pm_plate_number","pm_plate_code","pm_emirate","pm_vehicle_description","pm_room_number","pm_guest_name","pm_contact_number","pm_parking_location","pm_notes"].forEach(id=>$(id).value="");$("pm_observation_type").value="";
  await encryptAndSave();showQueue();renderFeatureSnapshot();showMessage("Manual parking observation saved securely. Sync is pending.");
}

async function saveVehicleObservationOffline() {
  if (!featurePermission("record_parking_observation")) { showMessage("Vehicle Observation permission required."); return; }
  const plate = $("vo_plate_number").value.trim();
  if (!plate) { showMessage("Vehicle plate number is required."); return; }
  const file = $("vo_photo").files[0];
  let photo = null;
  if (file) {
    if (!["image/jpeg","image/png","image/webp"].includes(file.type) || file.size > 5*1024*1024) {
      showMessage("Photo must be JPG, PNG or WebP and no larger than 5 MB."); return;
    }
    const dataUrl = await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=()=>reject(new Error("Photo could not be read."));reader.readAsDataURL(file);});
    photo = {data_url:dataUrl, filename:file.name};
  }
  const data = {
    plate_number:plate, plate_code:$("vo_plate_code").value.trim(), emirate:$("vo_emirate").value.trim(),
    ticket_number:$("vo_ticket_number").value.trim(), vehicle_description:$("vo_vehicle_description").value.trim(),
    room_number:$("vo_room_number").value.trim(), guest_name:$("vo_guest_name").value.trim(),
    contact_number:$("vo_contact_number").value.trim(), parking_location:$("vo_parking_location").value.trim(),
    police_report_reference:$("vo_police_reference").value.trim(), notes:$("vo_notes").value.trim(), photo
  };
  const localObservationId="local-"+uid();
  addQueue("vehicle_observation_create", data, {local_observation_id:localObservationId});
  vaultData.feature_snapshot = vaultData.feature_snapshot || {};
  vaultData.feature_snapshot.pending_vehicle_observations = vaultData.feature_snapshot.pending_vehicle_observations || [];
  vaultData.feature_snapshot.pending_vehicle_observations.unshift({id:localObservationId, local_observation_id:localObservationId, ...data, observed_at:new Date().toISOString(), created_by:currentUsername, status:"pending_sync"});
  ["vo_plate_number","vo_plate_code","vo_emirate","vo_ticket_number","vo_vehicle_description","vo_room_number","vo_guest_name","vo_contact_number","vo_parking_location","vo_police_reference","vo_notes"].forEach(id=>$(id).value="");
  $("vo_photo").value="";
  await encryptAndSave(); showQueue(); renderFeatureSnapshot();
  showMessage("Vehicle Observation saved securely on this device. It will sync to IPS when online.");
}

async function queuePhase5Operation(operationType, data) {
  if (!currentKey || !vaultData) { showMessage("Unlock the Offline Workspace first."); return; }
  if ((vaultData.queue || []).some(q => q.operation_type === operationType &&
      JSON.stringify(q.data) === JSON.stringify(data))) {
    showMessage("This action is already waiting to sync."); return;
  }
  addQueue(operationType, data);
  await encryptAndSave();
  showQueue();
  renderPhase5Snapshot();
  showMessage("Action saved securely on this device. Server sync is pending.");
}

function renderPhase5Snapshot() {
  if (!vaultData) return;
  const snapshot = vaultData.feature_snapshot || {};
  const permissions = config().permissions || {};
  const canManage = !!permissions.manage_staff;
  const isGM = !!permissions.is_gm;
  const canApproveSecond = !!permissions.approve_second_vehicle;
  const canRevokeSecond = !!permissions.revoke_second_vehicle;

  const notificationHost = $("offlineNotificationsList");
  if (notificationHost) {
    notificationHost.replaceChildren();
    const notifications = snapshot.notifications || [];
    if (!notifications.length) notificationHost.textContent = "No cached notifications.";
    notifications.forEach(row => {
      const card = document.createElement("div"); card.className = "vehicle";
      const title = document.createElement("strong"); title.textContent = row.title || row.event_type || "IPS Notification";
      const message = document.createElement("p"); message.textContent = row.message || "";
      const meta = document.createElement("small"); meta.textContent = [row.created_at, row.is_read ? "Read" : "Unread"].filter(Boolean).join(" — ");
      card.append(title, message, meta);
      if (!row.is_read) {
        const button = document.createElement("button"); button.type = "button";
        button.textContent = "Mark Read (Queue Offline)";
        button.addEventListener("click", async () => {
          await queuePhase5Operation("notification_read", {notification_id: row.id});
          row.is_read = true; renderPhase5Snapshot();
        });
        card.append(button);
      }
      notificationHost.append(card);
    });
  }

  const accountHost = $("offlineAccountApprovals");
  if (accountHost) {
    accountHost.replaceChildren();
    accountHost.hidden = !isGM;
    const applications = snapshot.account_approvals || [];
    if (isGM && !applications.length) accountHost.textContent = "No cached pending account applications.";
    applications.forEach(row => {
      const card = document.createElement("div"); card.className = "vehicle";
      const p = document.createElement("p");
      p.textContent = [row.full_name, row.username, row.requested_role, row.focal_id ? "Focal ID: " + row.focal_id : "", row.submitted_at].filter(Boolean).join(" — ");
      const approve = document.createElement("button"); approve.type = "button"; approve.textContent = "Queue Approve";
      approve.addEventListener("click", async () => {
        await queuePhase5Operation("account_registration_approve", {registration_id: row.id});
        row.offline_pending = "approve"; renderPhase5Snapshot();
      });
      const reject = document.createElement("button"); reject.type = "button"; reject.className = "secondary"; reject.textContent = "Queue Reject";
      reject.addEventListener("click", async () => {
        const note = window.prompt("Optional rejection reason (maximum 300 characters):", "") || "";
        await queuePhase5Operation("account_registration_reject", {registration_id: row.id, review_note: note.slice(0,300)});
        row.offline_pending = "reject"; renderPhase5Snapshot();
      });
      if (row.offline_pending) {
        const pending = document.createElement("small"); pending.textContent = "Decision queued: " + row.offline_pending;
        card.append(p, pending);
      } else card.append(p, approve, reject);
      accountHost.append(card);
    });
  }

  const secondPanel = $("secondVehicleApprovalPanel");
  if (secondPanel) secondPanel.hidden = !(canApproveSecond || canRevokeSecond);
  const secondHost = $("offlineSecondVehicleApprovals");
  if (secondHost) {
    secondHost.replaceChildren();
    const rows = snapshot.second_vehicle_approvals || [];
    if (!rows.length) secondHost.textContent = "No cached second-vehicle approvals.";
    rows.forEach(row => {
      const card = document.createElement("div"); card.className = "vehicle";
      const p = document.createElement("p");
      p.textContent = [row.room_number, row.status, row.reason, row.approved_by, row.approved_at,
        row.used_ticket || row.used_plate].filter(Boolean).join(" — ");
      card.append(p);
      if (canRevokeSecond && row.status === "approved") {
        const button = document.createElement("button"); button.type = "button";
        button.textContent = "Queue Revoke";
        button.addEventListener("click", async () => {
          const reason = window.prompt("Enter revocation reason (minimum 3 characters):", "");
          if (!reason || reason.trim().length < 3) { showMessage("A revocation reason of at least 3 characters is required."); return; }
          await queuePhase5Operation("second_vehicle_approval_revoke", {approval_id: row.id, reason: reason.trim().slice(0,500)});
          row.offline_pending = true; renderPhase5Snapshot();
        });
        card.append(button);
      }
      if (row.offline_pending) { const pending = document.createElement("small"); pending.textContent = "Revocation queued for sync."; card.append(pending); }
      secondHost.append(card);
    });
  }

  const staffHost = $("offlineStaffRoster");
  const staffSelect = $("offlineStaffId");
  if (staffHost) {
    staffHost.replaceChildren();
    const staff = snapshot.staff_management || [];
    if (!staff.length) staffHost.textContent = canManage ? "No cached staff records." : "Staff management permission required.";
    staff.forEach(row => {
      const card = document.createElement("div"); card.className = "vehicle";
      const p = document.createElement("p");
      p.textContent = [row.name, row.focal_id, row.username, row.account_role,
        row.archived ? "Archived" : (row.active ? "Active" : "Inactive")].filter(Boolean).join(" — ");
      card.append(p); staffHost.append(card);
    });
  }
  if (staffSelect) {
    const selected = staffSelect.value;
    staffSelect.replaceChildren();
    const first = document.createElement("option"); first.value = ""; first.textContent = "Select Staff"; staffSelect.append(first);
    (snapshot.staff_management || []).forEach(row => {
      const option = document.createElement("option"); option.value = row.id;
      option.textContent = row.name + " — " + (row.focal_id || "No Focal ID") + (row.archived ? " (Archived)" : "");
      staffSelect.append(option);
    });
    if ([...staffSelect.options].some(option => option.value === selected)) staffSelect.value = selected;
  }
  const managerHost = $("offlineManagerRoster");
  const managerSelect = $("offlineManagerId");
  if (managerHost) {
    managerHost.replaceChildren();
    const managers = snapshot.manager_management || [];
    if (!managers.length) managerHost.textContent = "No cached manager accounts.";
    managers.forEach(row => {
      const card = document.createElement("div"); card.className = "vehicle";
      const p = document.createElement("p");
      let perms = row.permissions || {};
      if (typeof perms === "string") { try { perms = JSON.parse(perms); } catch (_) { perms = {}; } }
      p.textContent = [row.username, row.role, row.active ? "Active" : "Inactive",
        "Staff Management: " + (perms.manage_staff === true ? "Enabled" : "Disabled")].join(" — ");
      card.append(p); managerHost.append(card);
    });
  }
  if (managerSelect) {
    const selected = managerSelect.value;
    managerSelect.replaceChildren();
    const first = document.createElement("option"); first.value = ""; first.textContent = "Select Manager"; managerSelect.append(first);
    (snapshot.manager_management || []).forEach(row => {
      const option = document.createElement("option"); option.value = row.id;
      option.textContent = row.username + " — " + row.role;
      managerSelect.append(option);
    });
    if ([...managerSelect.options].some(option => option.value === selected)) managerSelect.value = selected;
  }
  const markAll = $("markAllNotificationsReadButton");
  if (markAll) markAll.disabled = !(snapshot.notifications || []).some(row => !row.is_read);
}

async function refreshFeatureSnapshot() {
  const response = await fetch("/api/offline-feature-snapshot", {credentials:"same-origin", cache:"no-store"});
  if (!response.ok) throw new Error(response.status===401 ? "Online login expired. Log in again." : "Feature snapshot could not be refreshed.");
  const data = await response.json();
  if (!data.ok || data.username !== currentUsername) throw new Error("Offline feature snapshot account mismatch.");
  const old = vaultData.feature_snapshot || {};
  const pendingWaiting = (old.short_time_waiting || []).filter(r=>String(r.id).startsWith("local-") || r.status==="departed_pending_sync");
  const pendingObservations = old.pending_vehicle_observations || [];
  vaultData.feature_snapshot = {
    short_time_waiting: [...pendingWaiting, ...(data.short_time_waiting || []).filter(r=>!pendingWaiting.some(p=>String(p.id)===String(r.id)))],
    short_time_waiting_history: data.short_time_waiting_history || old.short_time_waiting_history || [],
    manual_parking_observations: [...(old.manual_parking_observations || []).filter(r=>String(r.id).startsWith("local-") || r.status==="resolved_pending_sync"), ...(data.manual_parking_observations || []).filter(r=>!(old.manual_parking_observations || []).some(p=>String(p.id)===String(r.id)))],
    vehicle_observations: data.vehicle_observations || [],
    pending_vehicle_observations: pendingObservations,
    notifications: data.notifications || old.notifications || [],
    account_approvals: data.account_approvals || old.account_approvals || [],
    second_vehicle_approvals: data.second_vehicle_approvals || old.second_vehicle_approvals || [],
    parked_rooms: data.parked_rooms || old.parked_rooms || [],
    staff_management: data.staff_management || old.staff_management || [],
    manager_management: data.manager_management || old.manager_management || []
  };
  await encryptAndSave(); renderFeatureSnapshot(); renderPhase5Snapshot();
}

async function syncQueue() {
  if(busy) return;
  if(!currentKey || !vaultData) {
    showMessage("Please unlock the Offline Workspace first.");
    return;
  }
  if(!navigator.onLine) {
    showMessage("You are offline. Your operations are safely stored on this device.");
    return;
  }
  if(!(vaultData.queue || []).length) {
    showMessage("There are no pending operations to sync.");
    return;
  }

  busy=true;
  $("syncButton").disabled=true;
  $("syncButtonBottom").disabled=true;

  try {
    const serverConfig=await fetchBootstrap();
    if(!serverConfig) throw new Error("Please log in to your IPS account online first.");
    if(serverConfig.username!==currentUsername) {
      throw new Error("A different account is logged in. The pending queue was not synced.");
    }

    vaultData.config=serverConfig;

    while(vaultData.queue.length) {
      const item=vaultData.queue[0];

      if(item.operation_type==="short_time_waiting_depart" && typeof item.data.waiting_id==="string" && item.data.waiting_id.startsWith("local-")) {
        const mapped = vaultData.waitingIdMap && vaultData.waitingIdMap[item.data.waiting_id];
        if (!mapped) { item.status="Waiting for Short-Time Waiting create"; await encryptAndSave(); break; }
        item.data.waiting_id = mapped;
      }

      if(item.operation_type==="delivery" &&
         typeof item.data.vehicle_id==="string" &&
         item.data.vehicle_id.startsWith("local-")) {
        const mapped=vaultData.idMap && vaultData.idMap[item.data.vehicle_id];
        if(!mapped) {
          item.status="Waiting for receiving";
          await encryptAndSave();
          break;
        }
        item.data.vehicle_id=mapped;
      }

      const syncData = {...item.data};
      if (item.operation_type === "account_registration_approve" ||
          item.operation_type === "account_registration_reject") {
        const password = window.prompt("Enter GM account password to confirm this account approval decision:");
        if (!password) { item.status="Waiting for GM password"; await encryptAndSave(); showQueue(); break; }
        syncData._manager_password = password;
      }
      if (item.operation_type === "staff_management_action") {
        const managerPassword = window.prompt("Enter your staff-manager account password to confirm this staff change:");
        if (!managerPassword) { item.status="Waiting for manager password"; await encryptAndSave(); showQueue(); break; }
        syncData._manager_password = managerPassword;
        if (item.data.action === "add_staff" || item.data.action === "reset_staff_password") {
          const newPassword = window.prompt(item.data.action === "add_staff" ? "Enter the new staff login password (minimum 8 characters):" : "Enter the new staff password (minimum 8 characters):");
          if (!newPassword || newPassword.length < 8) { item.status="Waiting for new staff password"; await encryptAndSave(); showQueue(); break; }
          syncData._new_password = newPassword;
        }
      }
      if (item.operation_type === "manager_management_action") {
        const managerPassword = window.prompt("Enter your account password to confirm this manager change:");
        if (!managerPassword) { item.status="Waiting for manager password"; await encryptAndSave(); showQueue(); break; }
        syncData._manager_password = managerPassword;
        if (item.data.action === "add_manager" || item.data.action === "reset_manager_password") {
          const newPassword = window.prompt("Enter the new manager account password (minimum 8 characters):");
          if (!newPassword || newPassword.length < 8) { item.status="Waiting for new manager password"; await encryptAndSave(); showQueue(); break; }
          syncData._new_password = newPassword;
        }
      }

      item.status="Syncing";
      await encryptAndSave();
      showQueue();

      const response=await fetch("/api/offline-sync",{
        method:"POST",
        credentials:"same-origin",
        headers:{
          "Content-Type":"application/json",
          "X-CSRF-Token":document.querySelector('meta[name="csrf-token"]')?.content || ""
        },
        body:JSON.stringify({
          operation_id:item.operation_id,
          operation_type:item.operation_type,
          data:syncData
        })
      });

      let result={};
      try { result=await response.json(); } catch (_) {}

      if(!response.ok || !result.ok) {
        item.status=response.status===409 ? "Conflict" : "Retry";
        item.error=result.message || ("HTTP "+response.status);
        await encryptAndSave();
        showQueue();
        throw new Error(item.error);
      }

      if(item.operation_type==="receiving") {
        const localId=item.local_vehicle_id;
        const vehicleId=result.vehicle_id;
        if(localId && vehicleId) {
          vaultData.idMap=vaultData.idMap || {};
          vaultData.idMap[localId]=vehicleId;
          const vehicle=vaultData.vehicles.find(v=>v.id===localId);
          if(vehicle) {
            vehicle.id=vehicleId;
            vehicle.ticket_number=result.ticket_number || vehicle.ticket_number;
            vehicle.offline_record=false;
          }
        }
      }

      if(item.operation_type==="delivery") {
        const deliveredVehicle=(vaultData.vehicles || []).find(v=>
          String(v.id)===String(item.data.vehicle_id)
        );
        if(deliveredVehicle) {
          deliveredVehicle.delivery_time=
            item.data.delivery_date+"T"+
            item.data.delivery_hour+":"+
            item.data.delivery_minute;
          deliveredVehicle.offline_delivery_pending=false;
          delete deliveredVehicle.offline_delivery_time;
          deliveredVehicle.delivery_staff_name="Delivery Synced";
        }
      }

      if(item.operation_type==="guest_checkout") {
        const matching=(vaultData.vehicles || []).filter(v=>
          !v.delivery_time &&
          ((!item.data.room_number ||
             String(v.room_number || "")===String(item.data.room_number)) &&
           (!item.data.guest_name ||
             String(v.guest_name || "")===String(item.data.guest_name)))
        );
        matching.forEach(v=>{
          v.guest_checkout_id=result.checkout_id;
          v.offline_checkout_pending=false;
        });
      }

      if(item.operation_type==="short_time_waiting_create") {
        const localId=item.local_waiting_id;
        if(localId && result.waiting_id) {
          vaultData.waitingIdMap=vaultData.waitingIdMap || {};
          vaultData.waitingIdMap[localId]=result.waiting_id;
          (vaultData.feature_snapshot?.short_time_waiting || []).forEach(row=>{
            if(String(row.id)===String(localId)) { row.id=result.waiting_id; row.status="active"; row.expected_departure_at=result.expected_departure_at || row.expected_departure_at; }
          });
        }
      }
      if(item.operation_type==="short_time_waiting_depart") {
        (vaultData.feature_snapshot?.short_time_waiting || []).forEach(row=>{
          if(String(row.id)===String(item.data.waiting_id)) row.status="departed";
        });
      }
      if(item.operation_type==="vehicle_observation_create") {
        const pending=vaultData.feature_snapshot?.pending_vehicle_observations || [];
        vaultData.feature_snapshot.pending_vehicle_observations=pending.filter(row=>row.local_observation_id!==item.local_observation_id);
      }
      if(item.operation_type==="parking_observation_create") {
        const pending=vaultData.feature_snapshot?.manual_parking_observations || [];
        vaultData.feature_snapshot.manual_parking_observations=pending.filter(row=>row.id!==item.local_observation_id);
      }
      if(item.operation_type==="parking_observation_resolve") {
        (vaultData.feature_snapshot?.manual_parking_observations || []).forEach(row=>{if(String(row.id)===String(item.data.observation_id)) row.status="resolved";});
      }

      vaultData.queue.shift();
      await encryptAndSave();
      showVaultStatus();
      showQueue();
    }

    if(!vaultData.queue.length) {
      showMessage("All pending operations have been synced to the server.");
      await refreshOfflineData(true);
      return true;
    } else {
      showMessage("Some operations are still pending. Please check their status.");
      return false;
    }

  } catch(error) {
    showMessage("Sync: "+(error.message || "Retry required."));
    return false;
  } finally {
    busy=false;
    $("syncButton").disabled=false;
    $("syncButtonBottom").disabled=false;
  }
}

async function refreshOfflineData(silent=false) {
  if(!currentKey || !vaultData) {
    showMessage("Please unlock offline storage first.");
    return;
  }
  if(!navigator.onLine) {
    if(!silent) showMessage("You are offline. Your saved data is available on this device.");
    return;
  }

  $("refreshButton").disabled=true;
  if(!silent) showMessage("Downloading vehicle records...");

  try {
    const downloaded=await downloadAllVehicles();
    await refreshFeatureSnapshot();
    const local=(vaultData.vehicles || []).filter(v=>
      String(v.id).startsWith("local-")
    );
    const queuedDelivery=(vaultData.queue || []).filter(q=>
      q.operation_type==="delivery"
    );

    const oldById=new Map((vaultData.vehicles || []).map(v=>[String(v.id),v]));
    downloaded.forEach(v=>{
      const old=oldById.get(String(v.id));
      const pending=queuedDelivery.some(q=>
        String(q.data.vehicle_id)===String(v.id)
      );
      if(old && old.offline_delivery_pending && pending) {
        v.offline_delivery_pending=true;
        v.offline_delivery_time=old.offline_delivery_time || null;
      }
    });

    vaultData.vehicles=[...local,...downloaded];
    vaultData.last_vehicle_update=new Date().toLocaleString();
    await encryptAndSave();
    showVaultStatus();
    searchVehicles();
    if(!silent) showMessage("Vehicle records have been securely refreshed.");
  } catch(error) {
    if(!silent) showMessage(error.message || "Refresh failed.");
    throw error;
  } finally {
    $("refreshButton").disabled=false;
  }
}

async function unlockOrCreate() {
  const pin=$("offlinePin").value;
  const enteredUsername=$("username").value.trim();

  if(pin.length<6) {
    showMessage("The PIN must be at least 6 characters long.");
    return;
  }
  if(!crypto.subtle || !window.isSecureContext) {
    showMessage("HTTPS is required for secure encryption.");
    return;
  }

  $("unlockButton").disabled=true;

  try {
    let serverConfig=null;
    if(navigator.onLine) {
      try { serverConfig=await fetchBootstrap(); } catch (_) {}
    }

    currentUsername=serverConfig ? serverConfig.username : enteredUsername;
    if(!currentUsername) throw new Error("Please enter your IPS username.");

    if(serverConfig) $("username").value=currentUsername;

    const record=await getVault(currentUsername);

    if(record) {
      const unlocked=await decryptVault(record,pin);
      currentKey=unlocked.key;
      currentSalt=unlocked.salt;
      vaultData=unlocked.data;
      if(serverConfig) vaultData.config=serverConfig;
      vaultData.queue=vaultData.queue || [];
      vaultData.vehicles=vaultData.vehicles || [];
    } else {
      if(!serverConfig) {
        throw new Error("Please log in online first, then create secure storage.");
      }
      currentSalt=crypto.getRandomValues(new Uint8Array(16));
      currentKey=await deriveKey(pin,currentSalt);
      vaultData={
        config:serverConfig,
        vehicles:[],
        queue:[],
        idMap:{},
        last_vehicle_update:null
      };
      await encryptAndSave();
    }

    if(!vaultData.idMap) vaultData.idMap={};
    $("workspace").classList.remove("hidden");
    $("lockSection").classList.add("hidden");
    $("offlinePin").value="";
    setupOptions();
    showVaultStatus();
    showQueue();
    renderFeatureSnapshot();
    $("shortWaitingOfflineSection").hidden=!(featurePermission("operate") || featurePermission("view_all_vehicles"));
    $("shortWaitingForm").hidden=!featurePermission("operate");
    $("vehicleObservationOfflineSection").hidden=!(featurePermission("record_parking_observation") || featurePermission("view_wrong_parking") || featurePermission("view_all_vehicles"));
    $("vehicleObservationForm").hidden=!featurePermission("record_parking_observation");
    $("parkingManualOfflineSection").hidden=!(featurePermission("record_parking_observation") || featurePermission("view_wrong_parking") || featurePermission("view_without_ticket"));
    $("parkingManualForm").hidden=!featurePermission("record_parking_observation");
    $("phase5NotificationsSection").hidden=false;
    $("phase5ApprovalsSection").hidden=!(featurePermission("is_gm") || featurePermission("approve_second_vehicle") || featurePermission("revoke_second_vehicle"));
    $("phase5StaffManagementSection").hidden=!featurePermission("manage_staff");
    $("phase5ManagerManagementSection").hidden=!featurePermission("manage_managers");
    $("phase6ScannerSection").hidden=!(featurePermission("use_barcode_scanner") && featurePermission("use_qr_scanner"));
    $("phase6PlateSection").hidden=!featurePermission("use_photo_plate_scanner");
    $("phase6ReportsSection").hidden=!featurePermission("view_reports");
    $("offlineReportDate").value=localDateTime().slice(0,10);
    $("offlineReportMonth").value=localDateTime().slice(0,7);
    renderPhase6Reports();
    renderPhase5Snapshot();
    searchVehicles();
    showMessage("Secure offline storage unlocked successfully.");

    if(serverConfig && navigator.onLine) {
      await refreshOfflineData(true);
      if(vaultData.queue.length) syncQueue();
    }

  } catch(error) {
    currentKey=null;
    currentSalt=null;
    vaultData=null;
    $("refreshButton").disabled=true;
    showMessage(
      error.name==="OperationError"
        ? "Incorrect PIN or unable to read the encrypted data."
        : (error.message || "Secure storage could not be unlocked.")
    );
  } finally {
    $("unlockButton").disabled=false;
  }
}

async function recoverWhenOnline() {
  if (recoveryBusy) return;
  recoveryBusy = true;
  try {
    const pingResponse = await fetch("/api/offline-ping", {
      credentials: "same-origin",
      cache: "no-store"
    });
    if (!pingResponse.ok) return;
    const ping = await pingResponse.json();

    if (currentUsername && ping.username !== currentUsername) {
      showMessage("A different account is logged in. Offline data remains protected.");
      return;
    }

    if (currentKey && vaultData) {
      if ((vaultData.queue || []).length) {
        const serverConfig = await fetchBootstrap();
        if (!serverConfig || serverConfig.username !== currentUsername) {
          showMessage("Please verify your IPS account before syncing.");
          return;
        }
        vaultData.config = serverConfig;
        const synced = await syncQueue();
        if (!synced || (vaultData.queue || []).length) return;
      } else {
        await refreshOfflineData(true);
      }
    }
    window.location.replace("/");
  } catch (_) {
    // Keep the offline workspace open while the server is unreachable.
  } finally {
    recoveryBusy = false;
  }
}

function start() {
  updateConnection();
  window.addEventListener("online",()=>{
    updateConnection();
    recoverWhenOnline();
  });
  window.setInterval(recoverWhenOnline, 15000);
  window.addEventListener("offline",updateConnection);
  window.addEventListener("pagehide",stopOfflineBarcodeScanner);
  window.addEventListener("focus",()=>{
    if(navigator.onLine && currentKey && vaultData) syncQueue();
  });

  if(!("indexedDB" in window) || !crypto.subtle || !window.isSecureContext) {
    showMessage("HTTPS and secure browser storage are required.");
    return;
  }

  openDatabase().then(database=>{
    db=database;
    $("unlockButton").addEventListener("click",unlockOrCreate);
    $("refreshButton").addEventListener("click",()=>refreshOfflineData());
    $("syncButton").addEventListener("click",syncQueue);
    $("syncButtonBottom").addEventListener("click",syncQueue);
    $("searchButton").addEventListener("click",searchVehicles);
    $("startOfflineBarcodeButton")?.addEventListener("click",startOfflineBarcodeScanner);
    $("stopOfflineBarcodeButton")?.addEventListener("click",stopOfflineBarcodeScanner);
    $("searchOfflineBarcodeButton")?.addEventListener("click",()=>searchCachedValue($("offlineBarcodeValue").value));
    $("searchOfflinePlateButton")?.addEventListener("click",()=>{
      const number=$("offlinePlateNumber").value.trim();
      const code=$("offlinePlateCode").value.trim();
      if(!number) { showMessage("Enter the number plate."); return; }
      searchCachedValue(code ? code+number : number);
    });
    $("runOfflineReportButton")?.addEventListener("click",renderPhase6Reports);
    $("exportOfflineReportButton")?.addEventListener("click",exportOfflineReportCsv);
    $("searchInput").addEventListener("keydown",e=>{
      if(e.key==="Enter") searchVehicles();
    });
    $("receiveButton").addEventListener("click",saveReceiving);
    $("deliveryButton").addEventListener("click",saveDelivery);
    $("checkoutButton").addEventListener("click",saveCheckout);
    $("payment_vehicle_search").addEventListener("input",renderPaymentChoices);
    $("paymentLoadButton").addEventListener("click",loadPaymentForm);
    $("savePaymentUpdateButton").addEventListener("click",savePaymentUpdate);
    $("saveShortWaitingButton").addEventListener("click",saveShortWaitingOffline);
    $("saveVehicleObservationButton").addEventListener("click",saveVehicleObservationOffline);
    $("saveManualParkingObservationButton").addEventListener("click",saveManualParkingObservationOffline);
    $("markAllNotificationsReadButton")?.addEventListener("click", async () => {
      const rows = vaultData?.feature_snapshot?.notifications || [];
      if (!rows.some(row => !row.is_read)) return;
      await queuePhase5Operation("notification_read_all", {});
      rows.forEach(row => { row.is_read = true; });
      renderPhase5Snapshot();
    });
    $("queueSecondVehicleApprovalButton")?.addEventListener("click", async () => {
      if (!featurePermission("approve_second_vehicle")) { showMessage("Second-vehicle approval permission required."); return; }
      const room = $("offlineApprovalRoom").value.trim();
      const reason = $("offlineApprovalReason").value.trim();
      if (!room || reason.length < 3) { showMessage("Enter a room number and reason of at least 3 characters."); return; }
      await queuePhase5Operation("second_vehicle_approval_create", {room_number: room, reason});
      $("offlineApprovalRoom").value = ""; $("offlineApprovalReason").value = "";
    });
    $("queueStaffActionButton")?.addEventListener("click", async () => {
      if (!featurePermission("manage_staff")) { showMessage("Staff management permission required."); return; }
      const action = $("offlineStaffAction").value;
      const data = {action};
      if (action === "add_staff") {
        data.name = $("offlineStaffName").value.trim();
        data.focal_id = $("offlineStaffFocal").value.trim();
        data.staff_role = $("offlineStaffRole").value;
        data.username = $("offlineStaffUsername").value.trim();
        if (!data.name || !data.focal_id || data.username.length < 3) { showMessage("Enter staff name, Focal ID and username (minimum 3 characters)."); return; }
      } else {
        data.staff_id = Number($("offlineStaffId").value);
        if (!data.staff_id) { showMessage("Select a staff member."); return; }
        if (action === "edit_staff") {
          data.name = $("offlineStaffName").value.trim(); data.focal_id = $("offlineStaffFocal").value.trim();
          if (!data.name || !data.focal_id) { showMessage("Enter staff name and Focal ID."); return; }
        }
        if (action === "update_staff_role") data.staff_role = $("offlineStaffRole").value;
        if (action === "update_staff_username") {
          data.username = $("offlineStaffUsername").value.trim();
          if (data.username.length < 3) { showMessage("Username must be at least 3 characters."); return; }
        }
      }
      await queuePhase5Operation("staff_management_action", data);
      $("offlineStaffName").value = ""; $("offlineStaffFocal").value = ""; $("offlineStaffUsername").value = "";
    });
    $("queueManagerActionButton")?.addEventListener("click", async () => {
      if (!featurePermission("manage_managers")) { showMessage("Manager management permission required."); return; }
      const action = $("offlineManagerAction").value;
      const data = {action};
      if (action === "add_manager") {
        data.username = $("offlineManagerUsername").value.trim();
        data.role = $("offlineManagerRole").value;
        if (data.username.length < 3) { showMessage("Manager username must be at least 3 characters."); return; }
      } else {
        data.user_id = Number($("offlineManagerId").value);
        if (!data.user_id) { showMessage("Select a manager account."); return; }
        if (action === "toggle_manager_permission") data.permission = $("offlineManagerPermission").value;
      }
      await queuePhase5Operation("manager_management_action", data);
      $("offlineManagerUsername").value = "";
    });

    $("valuables_declaration")?.addEventListener("change", () => {
      const choice = $("valuables_declaration").value;
      const panel = $("valuables_receive_items");
      if (panel) panel.hidden = choice !== "items_declared";
      if (choice === "none_declared") {
        if ($("valuables_item_description")) $("valuables_item_description").value = "";
        if ($("valuables_item_photo")) $("valuables_item_photo").value = "";
      }
    });
    $("delivery_date").value=localDateTime().slice(0,10);
    $("checkout_date").value=localDateTime().slice(0,10);
    $("checkout_time").value=localDateTime().slice(11,16);
    showMessage("Please log in online, then unlock or create secure offline storage.");
  }).catch(error=>{
    showMessage(error.message || "The offline database could not be started.");
  });
}

start();
setupOfflineDamageDiagram("receive","offlineReceiveDiagram","offlineReceiveMarks","clearOfflineReceiveMarks");
setupOfflineDamageDiagram("delivery","offlineDeliveryDiagram","offlineDeliveryMarks","clearOfflineDeliveryMarks");
})();
