(() => {
"use strict";
const $ = id => document.getElementById(id);
const has = name => !!(window.IPSOfflineV2 && window.IPSOfflineV2.can(name));
const direct = node => node && node.parentElement === $("workspace");
function setupShell() {
  const workspace=$("workspace");
  if(!workspace || workspace.dataset.v2Ready==="1") return;
  workspace.dataset.v2Ready="1";
  // Same look as the online app: no extra header, tab bar or shared
  // Download/Sync block. The brand header, single ONLINE/OFFLINE badge,
  // Welcome bar, Dubai clock and corner menu (workspace-top) stay on top;
  // pages below only swap via corner-menu data-jump / IPSOfflineShell.
  const host=document.createElement("div"); host.id="ipsV2Pages";
  const specs=[
    {id:"dashboard",label:"Dashboard",permission:"view_dashboard",ids:["account","vehicleCount","lastUpdate","offlineSummary"]},
    {id:"vehicles",label:"Vehicles",permission:"search_vehicles",ids:["searchButton","searchResults","phase6ScannerSection","phase6PlateSection","phase6ReportsSection"]},
    {id:"operations",label:"Operations",permission:"operate",ids:["paymentUpdateSection","shortWaitingOfflineSection","parkingManualOfflineSection","vehicleObservationOfflineSection"]},
    {id:"management",label:"Management",permission:"view_notifications",ids:["phase5NotificationsSection","phase5ApprovalsSection","phase5StaffManagementSection","phase5ManagerManagementSection"]},
    {id:"sync",label:"Sync",permission:null,ids:[]}
  ];
  const pages={};
  specs.forEach(spec=>{
    const page=document.createElement("section"); page.className="ips-v2-page"; page.id="ipsV2Page-"+spec.id;
    host.append(page); pages[spec.id]=page;
  });
  // Order after unlock: workspace-top (menu/Welcome/clock), then the
  // compact feedback message, then the active page. Download/Refresh and
  // Sync stay hidden buttons clicked from the corner menu.
  const top=workspace.querySelector(".workspace-top");
  const message=$("message");
  if(top){ top.after(host); if(message) top.after(message); }
  else { if(message) workspace.prepend(message); workspace.append(host); }
  function move(node,page){ if(node && pages[page]) pages[page].append(node); }
  move($("offlineSummary"),"dashboard"); // account/Welcome/clock stay in workspace-top, like online
  ["searchButton","searchResults","phase6ScannerSection","phase6PlateSection","phase6ReportsSection"].forEach(id=>move($(id),"vehicles"));
  // Search controls are preceded by a heading and input in the original markup.
  ["searchIntro","searchModeLabel","searchMode","searchInputLabel","searchInput"].forEach(id=>move($(id),"vehicles"));
  const searchHeading=[...workspace.querySelectorAll("h3")].find(n=>n.textContent.trim()==="Vehicle Search");
  if(searchHeading && pages.vehicles.firstChild) pages.vehicles.insertBefore(searchHeading,pages.vehicles.firstChild);
  else if(searchHeading) move(searchHeading,"vehicles");
  // Keep Vehicle Search in the online order: heading, intro, fields, button, results.
  ["searchIntro","searchModeLabel","searchMode","searchInputLabel","searchInput","searchButton","searchResults"].forEach(id=>{
    const n=$(id); if(n&&pages.vehicles.contains(n)) pages.vehicles.append(n);
  });
  // Preserve the existing form nodes and IDs; only relocate their containers.
  const sections=[...workspace.querySelectorAll(":scope > section")];
  sections.forEach(section=>{
    const h=(section.querySelector("h3")?.textContent||"").trim();
    if(h==="Receive Vehicle" || h==="Deliver Vehicle" || h==="Payment Status" || h==="Guest Check-Out" || h==="Short-Time Waiting" || h==="Parking Monitoring" || h==="Vehicle Observation") move(section,"operations");
    else if(h==="Notifications" || h==="Approvals" || h==="Staff Management" || h==="Manager Management") move(section,"management");
    else if(h==="Pending Sync") move(section,"sync");
  });
  // All phases: every feature section lives inside a shell page, so the
  // same look is kept and nothing shows on every page at once.
  const pageBySectionId={
    phase6ScannerSection:"vehicles",phase6PlateSection:"vehicles",phase6ReportsSection:"vehicles",
    phase15PlateScannerSection:"vehicles",phase13VehicleTimelineSection:"vehicles",
    phase12FineCheckSection:"vehicles",phase12MulkiyaSection:"vehicles",
    phase19MulkiyaExpirySection:"vehicles",phase9ArchiveSection:"vehicles",
    offlineParkingMonitoring:"operations",
    paymentUpdateSection:"operations",shortWaitingOfflineSection:"operations",
    parkingManualOfflineSection:"operations",vehicleObservationOfflineSection:"operations",
    phase14GuestCheckoutHistorySection:"operations",
    phase5NotificationsSection:"management",phase5ApprovalsSection:"management",
    phase5StaffManagementSection:"management",phase7StaffDocumentsSection:"management",
    phase10StaffActivitySection:"management",phase11AuditHistorySection:"management",
    phase5ManagerManagementSection:"management",onlineOnlyBoundariesSection:"management"
  };
  Object.entries(pageBySectionId).forEach(([id,page])=>move($(id),page));
  // Permission-based visibility mirrors the complete server permission catalog.
  // These are UI gates only; every online sync endpoint rechecks permissions.
  const operationSections=[...pages.operations.querySelectorAll(".section")];
  const sectionRules=[
    [/^Receive Vehicle$/, ["operate","receive_vehicle"]],
    [/^Deliver Vehicle$/, ["operate","deliver_vehicle"]],
    [/^Payment Status$/, ["edit_payments"]],
    [/^Guest Check-Out$/, ["guest_checkout"]],
    [/^Short-Time Waiting$/, ["operate","view_all_vehicles"]],
    [/^Parking Monitoring$/, ["record_parking_observation","view_wrong_parking","view_without_ticket"]],
    [/^Vehicle Observation$/, ["record_parking_observation","view_wrong_parking","view_all_vehicles"]]
  ];
  const any = names => names.some(has);
  operationSections.forEach(section=>{
    const h=section.querySelector("h3")?.textContent||"";
    const rule=sectionRules.find(([pattern])=>pattern.test(h));
    if(rule) section.hidden=!any(rule[1]);
  });
  const setHidden=(id,allowed)=>{const node=$(id);if(node)node.hidden=!allowed;};
  setHidden("offlineStaffReport",has("view_staff_reports"));
  setHidden("phase6ScannerSection",has("use_barcode_scanner")||has("use_qr_scanner"));
  setHidden("phase6PlateSection",has("use_photo_plate_scanner"));
  setHidden("phase6ReportsSection",has("view_reports"));
  setHidden("phase5NotificationsSection",has("view_notifications"));
  setHidden("phase5ApprovalsSection",has("is_gm")||has("approve_second_vehicle")||has("revoke_second_vehicle"));
  setHidden("phase5StaffManagementSection",has("manage_staff"));
  setHidden("phase5ManagerManagementSection",has("manage_managers"));
  setHidden("paymentUpdateSection",has("edit_payments"));
  setHidden("shortWaitingOfflineSection",has("operate")||has("view_all_vehicles"));
  setHidden("parkingManualOfflineSection",has("record_parking_observation")||has("view_wrong_parking")||has("view_without_ticket"));
  setHidden("offlineParkingMonitoring",has("record_parking_observation")||has("view_wrong_parking")||has("view_without_ticket")||has("view_dashboard"));
  setHidden("vehicleObservationOfflineSection",has("record_parking_observation")||has("view_wrong_parking")||has("view_all_vehicles"));
  const specsById=Object.fromEntries(specs.map(spec=>[spec.id,spec]));
  const pageAccess={
    dashboard:has("view_dashboard"),
    vehicles:any(["search_vehicles","view_all_vehicles","view_vehicle_records","use_barcode_scanner","use_qr_scanner","use_photo_plate_scanner","view_reports"].filter(has)),
    operations:any(["operate","receive_vehicle","deliver_vehicle","edit_payments","guest_checkout","record_parking_observation","view_wrong_parking","view_without_ticket","view_all_vehicles"].filter(has)),
    management:true, // Account & Online Services stays visible in the same shell for every signed-in user; individual sections remain permission-gated.
    sync:true
  };
  // Search/report controls are also individually permission-gated.
  setHidden("searchButton",has("search_vehicles")||has("view_all_vehicles"));
  setHidden("searchResults",has("search_vehicles")||has("view_all_vehicles"));
  const vehicleCount=$("vehicleCount");
  if(vehicleCount) vehicleCount.hidden=!(has("view_vehicle_records")||has("view_all_vehicles"));
  function activate(id){
    Object.entries(pages).forEach(([key,page])=>page.classList.toggle("active",key===id));
    try{sessionStorage.setItem("ips_offline_v2_page",id)}catch(_){}
  }
  // Single ONLINE/OFFLINE badge is updated by offline-work-v2.js.
  function activateFor(target){const page=target&&target.closest?target.closest(".ips-v2-page"):null;if(page)activate(page.id.replace("ipsV2Page-",""));}
  window.IPSOfflineShell={activate,activateFor};
  // Corner-menu jumps must first open the page that contains the target,
  // otherwise the section stays hidden inside an inactive page.
  document.addEventListener("click",event=>{
    const btn=event.target.closest?.("[data-jump]"); if(!btn) return;
    const target=$(btn.getAttribute("data-jump")); if(!target) return;
    const page=target.closest(".ips-v2-page");
    if(page) activate(page.id.replace("ipsV2Page-",""));
  },true);
  // Genuinely online-only services: visible in the same shell, clearly
  // marked and disabled offline instead of failing silently.
  const updateOnlineOnly=()=>{
    const online=!!navigator.onLine;
    const note=$("onlineOnlyState");
    if(note){note.textContent=online?"🟢 ONLINE — these services are available":"🔴 OFFLINE — available when online";note.classList.toggle("is-online",online);}
    document.querySelectorAll("[data-online-only]").forEach(link=>{
      link.setAttribute("aria-disabled",online?"false":"true");
      link.tabIndex=online?0:-1;
      link.title=online?"":"Available when online";
    });
  };
  window.addEventListener("online",updateOnlineOnly);
  window.addEventListener("offline",updateOnlineOnly);
  updateOnlineOnly();
  let initial="dashboard";try{const saved=sessionStorage.getItem("ips_offline_v2_page");if(saved&&pages[saved]&&pageAccess[saved])initial=saved}catch(_){}
  if(!pageAccess[initial]) initial="dashboard";
  activate(initial);
}
window.addEventListener("ips-offline-v2-unlocked",setupShell);
// If the client restored an already-unlocked view, initialize after script load.
if(window.IPSOfflineV2?.isReady()) setupShell();
})();
