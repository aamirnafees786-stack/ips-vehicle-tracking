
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

function showVaultStatus() {
  $("account").textContent="Account: "+currentUsername;
  $("vehicleCount").textContent=
    "Saved vehicles: "+(vaultData.vehicles || []).length;
  $("lastUpdate").textContent=
    "Last update: "+(vaultData.last_vehicle_update || "Not downloaded");
  $("queueCount").textContent=
    "Pending operations: "+(vaultData.queue || []).length;
}

function showQueue() {
  const queue=vaultData.queue || [];
  $("queueCount").textContent="Pending operations: "+queue.length;
  $("queueList").innerHTML="";

  queue.forEach(item=>{
    const div=document.createElement("div");
    div.className="vehicle";
    div.textContent=
      item.operation_type.replace("_"," ")+" — "+
      (item.status || "Waiting")+" — "+
      new Date(item.created_at).toLocaleString();
    $("queueList").appendChild(div);
  });
}

function renderVehicles(list) {
  const container=$("searchResults");
  container.innerHTML="";

  if(!list.length) {
    container.textContent="No matching saved vehicles.";
    return;
  }

  list.forEach(vehicle=>{
    const div=document.createElement("div");
    div.className="vehicle";

    const heading=document.createElement("strong");
    heading.textContent=
      "Ticket: "+(vehicle.ticket_number || "-")+
      " | Plate: "+(vehicle.plate_number || "-");
    div.appendChild(heading);

    const details=document.createElement("p");
    const status = vehicle.delivery_time
      ? "Delivered"
      : vehicle.offline_delivery_pending
        ? "Delivery Sync Pending"
        : "Pending";
    details.textContent=
      "Car: "+(vehicle.car_type || "-")+
      " | Guest: "+(vehicle.guest_name || "-")+
      " | Room: "+(vehicle.room_number || "-")+
      " | Status: "+status;
    div.appendChild(details);

    if(!vehicle.delivery_time && !vehicle.offline_delivery_pending) {
      const button=document.createElement("button");
      button.textContent="Select for Delivery";
      button.addEventListener("click",()=>{
        $("delivery_vehicle_id").value=vehicle.id;
        $("selectedVehicle").textContent=
          "Selected: "+(vehicle.ticket_number || "-")+
          " / "+(vehicle.plate_number || "-");
        $("delivery_vehicle_id").scrollIntoView({behavior:"smooth"});
      });
      div.appendChild(button);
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
function setupOfflineDamageDiagram(stage,svgId,layerId,clearId){
  const svg=$(svgId),layer=$(layerId),clear=$(clearId);
  if(!svg||!layer||!clear)return;
  function draw(){layer.innerHTML="";offlineDamageMarks[stage].forEach(m=>{const c=document.createElementNS("http://www.w3.org/2000/svg","circle");c.setAttribute("cx",m.x);c.setAttribute("cy",m.y);c.setAttribute("r","9");c.setAttribute("fill","#d21f3c");c.setAttribute("stroke","#fff");c.setAttribute("stroke-width","2");layer.appendChild(c);});}
  svg.addEventListener("click",e=>{const p=svg.createSVGPoint();p.x=e.clientX;p.y=e.clientY;const q=p.matrixTransform(svg.getScreenCTM().inverse());if(q.x>=0&&q.x<=600&&q.y>=0&&q.y<=300&&offlineDamageMarks[stage].length<100){offlineDamageMarks[stage].push({x:Math.round(q.x*10)/10,y:Math.round(q.y*10)/10});draw();}});
  clear.addEventListener("click",()=>{offlineDamageMarks[stage]=[];draw();});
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
    offline_record:true
  });

  addQueue("receiving",data,{local_vehicle_id:localId});
  await encryptAndSave();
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
  vehicle.offline_delivery_pending=true;
  vehicle.offline_delivery_time=date+"T"+hour+":"+minute;
  vehicle.delivery_staff_name="Offline Delivery";
  await encryptAndSave();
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
          data:item.data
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

      vaultData.queue.shift();
      await encryptAndSave();
      showVaultStatus();
      showQueue();
    }

    if(!vaultData.queue.length) {
      showMessage("All pending operations have been synced to the server.");
      await refreshOfflineData(true);
    } else {
      showMessage("Some operations are still pending. Please check their status.");
    }

  } catch(error) {
    showMessage("Sync: "+(error.message || "Retry required."));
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

function start() {
  updateConnection();
  window.addEventListener("online",()=>{
    updateConnection();
    if(currentKey && vaultData) syncQueue();
  });
  window.addEventListener("offline",updateConnection);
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
    $("searchInput").addEventListener("keydown",e=>{
      if(e.key==="Enter") searchVehicles();
    });
    $("receiveButton").addEventListener("click",saveReceiving);
    $("deliveryButton").addEventListener("click",saveDelivery);
    $("checkoutButton").addEventListener("click",saveCheckout);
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
