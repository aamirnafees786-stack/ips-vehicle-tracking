(() => {
"use strict";
const $ = id => document.getElementById(id);
const has = name => !!(window.IPSOfflineV2 && window.IPSOfflineV2.can(name));
const direct = node => node && node.parentElement === $("workspace");
function setupShell() {
  const workspace=$("workspace");
  if(!workspace) return;
  // V25: a cached older shell may contain the server-injected online
  // bell inside the offline page (duplicate bells in Aamir's video).
  document.querySelectorAll("#ips-notification-root").forEach(node=>node.remove());
  if(workspace.dataset.v2Ready==="1"){
    if(window.__ipsApplyRoleGates)window.__ipsApplyRoleGates();
    // Every unlock starts on the dashboard (Pending Sync only when
    // explicitly requested), never on a stacked leftover section.
    const pending=new URLSearchParams(window.location.search).get("pending")==="1";
    if(window.IPSOfflineShell && window.IPSOfflineShell.activate){
      window.IPSOfflineShell.activate(pending ? "sync" : "dashboard",
        pending ? document.getElementById("queueSection") : null);
    }
    return;
  }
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
  const role=(window.IPSOfflineV2 && window.IPSOfflineV2.role()) || "";
  // Dashboard order mirrors the online dashboard per role:
  // stat cards (+ Recently Parked for Valet, inside offlineSummary),
  // Vehicle Receiving (Valet only, like online), Staff-wise report,
  // Vehicle Search (only the roles that have it on the online
  // dashboard), Vehicle Records last. Quick-action buttons sit in
  // workspace-top under the clock, like online. Account/Welcome/clock
  // stay in workspace-top.
  move($("offlineSummary"),"dashboard");
  ["phase6ScannerSection","phase6PlateSection","phase6ReportsSection"].forEach(id=>move($(id),"vehicles"));
  const receiveSectionEl=$("receiveSection")?.closest("section");
  if(receiveSectionEl) move(receiveSectionEl, role==="Valet Staff" ? "dashboard" : "operations");
  move($("offlineStaffReport"),"dashboard");
  const searchBlock=document.createElement("div"); searchBlock.id="vehicleSearchBlock";
  const searchHeading=$("searchSection");
  if(searchHeading) searchBlock.append(searchHeading);
  ["searchIntro","searchModeLabel","searchMode","searchInputLabel","searchInput","searchButton","searchResults"].forEach(id=>{
    const n=$(id); if(n) searchBlock.append(n);
  });
  // Online dashboard search section exists only for these roles; for
  // Valet/Admin it is not on the dashboard — the menu opens its own page.
  const dashboardSearchRoles=["IPS Area Manager","Security Staff","Supervisor / Team Leader"];
  if(dashboardSearchRoles.includes(role)) pages.dashboard.append(searchBlock);
  else pages.vehicles.append(searchBlock);
  // Vehicle Records last on the dashboard, like online.
  move($("offlineVehicleRecords"),"dashboard");
  // Preserve the existing form nodes and IDs; only relocate their containers.
  const sections=[...workspace.querySelectorAll(":scope > section")];
  sections.forEach(section=>{
    const h=(section.querySelector("h3")?.textContent||"").trim();
    if(h==="Vehicle Receiving" || h==="Deliver Vehicle" || h==="Payment Status" || h==="Guest Check-Out" || h==="Short-Time Waiting" || h==="Parking Monitoring" || h==="Vehicle Observation") move(section,"operations");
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
    offlineParkingMonitoring:"operations",guestCheckoutSection:"operations",
    paymentUpdateSection:"operations",shortWaitingOfflineSection:"operations",
    parkingManualOfflineSection:"operations",vehicleObservationOfflineSection:"operations",
    phase14GuestCheckoutHistorySection:"operations",
    phase5NotificationsSection:"management",phase5ApprovalsSection:"management",
    phase5StaffManagementSection:"management",phase7StaffDocumentsSection:"management",
    phase10StaffActivitySection:"management",phase11AuditHistorySection:"management",
    phase5ManagerManagementSection:"management",onlineOnlyBoundariesSection:"management",offlineQuickLinksSection:"management",
    offlineClearVehicleDataSection:"management",offlineTicketSettingsSection:"management"
  };
  Object.entries(pageBySectionId).forEach(([id,page])=>move($(id),page));
  // Sweep: no feature section may be left stacked outside a shell page.
  [...workspace.querySelectorAll(":scope > section.section")].forEach(section=>{
    if(section.id==="offlineSummary" || section.id==="offlineVehicleRecords" || section.id==="offlineStaffReport") return;
    const h=(section.querySelector("h3")?.textContent||"").trim();
    if(h==="Pending Sync") move(section,"sync");
    else if(/Receive|Deliver|Payment|Guest|Waiting|Parking|Observation/.test(h)) move(section,"operations");
    else move(section,"management");
  });
  // Permission-based visibility mirrors the complete server permission catalog.
  // These are UI gates only; every online sync endpoint rechecks permissions.
  function applyRoleGates(){
  const roleNow=(window.IPSOfflineV2 && window.IPSOfflineV2.role()) || "";
  const recv=$("receiveSection")?.closest("section");
  if(recv) move(recv, roleNow==="Valet Staff" ? "dashboard" : "operations");
  const sb=$("vehicleSearchBlock");
  if(sb){ if(dashboardSearchRoles.includes(roleNow)) pages.dashboard.append(sb); else pages.vehicles.append(sb); }
  move($("offlineVehicleRecords"),"dashboard");
  const operationSections=[...pages.operations.querySelectorAll(".section")];
  const sectionRules=[
    [/^Vehicle Receiving$/, ["operate","receive_vehicle"]],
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
  // Vehicle Records: same role gate as the online dashboard section.
  setHidden("offlineVehicleRecords",
    ["admin","GM","IPS Area Manager","Security Staff","Valet Staff"]
      .includes((window.IPSOfflineV2 && window.IPSOfflineV2.role()) || ""));
  setHidden("phase6ScannerSection",has("use_barcode_scanner")||has("use_qr_scanner"));
  setHidden("phase6PlateSection",has("use_photo_plate_scanner"));
  // Same gate as the corner-menu REPORTS/EXPORT items
  // (view_staff_reports + view_all_vehicles): Security Staff has
  // those but not view_reports, so the menu item opened a section
  // that stayed hidden.
  setHidden("phase6ReportsSection",
    has("view_reports") || (has("view_staff_reports") && has("view_all_vehicles")));
  setHidden("phase5NotificationsSection",has("view_notifications"));
  setHidden("phase5ApprovalsSection",has("is_gm")||has("approve_second_vehicle")||has("revoke_second_vehicle"));
  setHidden("phase5StaffManagementSection",has("manage_staff"));
  setHidden("phase5ManagerManagementSection",has("manage_managers"));
  setHidden("paymentUpdateSection",has("edit_payments"));
  setHidden("shortWaitingOfflineSection",has("operate")||has("view_all_vehicles"));
  setHidden("parkingManualOfflineSection",has("record_parking_observation")||has("view_wrong_parking")||has("view_without_ticket")||["admin","GM","Valet Staff","Security Staff","IPS Area Manager","Area Manager","Supervisor / Team Leader","Team Leader"].includes(roleNow));
  setHidden("offlineParkingMonitoring",has("record_parking_observation")||has("view_wrong_parking")||has("view_without_ticket")||has("view_dashboard"));
  setHidden("vehicleObservationOfflineSection",has("record_parking_observation")||has("view_wrong_parking")||has("view_all_vehicles")||["admin","GM","Valet Staff","Security Staff","IPS Area Manager","Area Manager","Supervisor / Team Leader","Team Leader"].includes(roleNow));
  const specsById=Object.fromEntries(specs.map(spec=>[spec.id,spec]));
  const pageAccess={
    dashboard:has("view_dashboard"),
    vehicles:any(["search_vehicles","view_all_vehicles","view_vehicle_records","use_barcode_scanner","use_qr_scanner","use_photo_plate_scanner","view_reports"].filter(has)),
    operations:any(["operate","receive_vehicle","deliver_vehicle","edit_payments","guest_checkout","record_parking_observation","view_wrong_parking","view_without_ticket","view_all_vehicles"].filter(has)),
    management:true, // Account & Online Services stays visible in the same shell for every signed-in user; individual sections remain permission-gated.
    sync:true
  };
  // Search/report controls are also individually permission-gated.
  const canSearch=["admin","GM"].includes(role)||has("search_vehicles")||has("view_all_vehicles")||has("view_vehicle_records");
  setHidden("searchButton",canSearch);
  setHidden("searchResults",canSearch);
  setHidden("vehicleSearchBlock",canSearch);
  const vehicleCount=$("vehicleCount");
  if(vehicleCount) vehicleCount.hidden=!(has("view_vehicle_records")||has("view_all_vehicles"));
  setHidden("offlineQuickLinksSection",true);
  setHidden("phase7StaffDocumentsSection",has("view_staff_documents")||has("manage_staff")||has("view_staff_reports"));
  setHidden("phase10StaffActivitySection",has("view_staff_activity")||has("manage_staff")||has("view_staff_reports"));
  setHidden("phase11AuditHistorySection",has("is_gm")||has("view_audit")||["admin","GM","IPS Area Manager"].includes(roleNow));
  setHidden("offlineClearVehicleDataSection",has("clear_old_data")||["admin","GM","IPS Area Manager"].includes(roleNow));
  setHidden("phase14GuestCheckoutHistorySection",has("guest_checkout")||has("view_all_vehicles"));
  setHidden("phase15PlateScannerSection",has("search_vehicles")||has("view_all_vehicles")||has("use_photo_plate_scanner"));
  setHidden("phase13VehicleTimelineSection",has("view_all_vehicles")||has("view_vehicle_records"));
  setHidden("phase12FineCheckSection",has("view_all_vehicles")||has("check_vehicle_fines")||has("view_fine_checks"));
  setHidden("phase12MulkiyaSection",has("view_all_vehicles")||has("view_mulkiya_documents"));
  setHidden("phase19MulkiyaExpirySection",has("view_all_vehicles")||has("view_mulkiya_documents"));
  setHidden("phase9ArchiveSection",has("view_all_vehicles")||has("view_archived_vehicles"));
  }
  window.__ipsApplyRoleGates=applyRoleGates;
  applyRoleGates();
  // Page isolation: like the online app, each feature is its own page.
  // Non-dashboard pages focus exactly one section; dashboard shows
  // cards + recently parked + receiving + staff report + records together.
  function focusSection(page,target){
    [...page.children].forEach(child=>child.classList.remove("ips-focus-target"));
    /* V51: STAFF-WISE VEHICLE REPORT / VEHICLE RECORDS menu opens
       its own page (Aamir), not a scroll down the dashboard. The
       section stays on the dashboard normally; menu focus hides
       every other dashboard block and shows its Back bar. */
    /* V52: VEHICLE SEARCH bhi apna page (Aamir: menu se search
       vehicle select kro to next page sirf search vehicle aaye,
       neeche scroll na jaye phir uper aana pade, usi page se
       wapis dashboard). Search block dashboard par rehta hai
       (Area/Security/Supervisor, online jaisa) lekin menu focus
       sirf wahi dikhata hai; baaki roles ke liye vehicles page
       par pehle se focus tha, ab Back bar bhi hai. */
    const dashboardPageIds=["offlineStaffReport","offlineVehicleRecords","vehicleSearchBlock"];
    let child=target;
    while(child && child.parentElement!==page) child=child.parentElement;
    if(page===pages.dashboard && !(child && dashboardPageIds.includes(child.id))){
      page.removeAttribute("data-focus"); return; }
    if(!child || child.parentElement!==page){
      child=[...page.children].find(node=>!node.hidden) || page.firstElementChild;
    }
    if(child){ child.classList.add("ips-focus-target"); page.setAttribute("data-focus",child.id||"section"); }
  }
  function activate(id,target){
    Object.entries(pages).forEach(([key,page])=>{
      page.classList.toggle("active",key===id);
      if(key===id) focusSection(page,target);
    });
    // Valet quick-action buttons belong to the dashboard only, like online.
    const quick=$("offlineQuickActions");
    if(quick) quick.style.display = (id==="dashboard" && !pages.dashboard.hasAttribute("data-focus")) ? "" : "none";
    document.body.dataset.ipsPage=id;
    /* V54: opening a page stops Processing — daira kabhi atka na rahe. */
    const overlay=$("ipsProcessingOverlay");
    if(overlay) overlay.classList.remove("ips-show");
    window.clearTimeout(window.__ipsOverlayTimer);
    // Back-to-Scanner belongs only to a scanner-started search; it
    // must never sit on the dashboard itself.
    const backScanner=$("backToScannerButton");
    if(backScanner && id==="dashboard") backScanner.hidden=true;
    try{sessionStorage.setItem("ips_offline_v2_page",id)}catch(_){}
    if(id!=="dashboard"){try{history.pushState({ipsPage:id},"")}catch(_){}}
    window.scrollTo(0,0);
  }
  // Single ONLINE/OFFLINE badge is updated by offline-work-v2.js.
  function activateFor(target){const page=target&&target.closest?target.closest(".ips-v2-page"):null;if(page)activate(page.id.replace("ipsV2Page-",""),target);}
  // Back to Dashboard bar in every focused section (online route pages
  // have Back links; offline user must never be trapped in a section).
  document.querySelectorAll("#ipsV2Pages .section").forEach(section=>{
    if(section.id==="offlineSummary") return;
    if(section.querySelector(":scope > .ips-back-bar")) return;
    const back=document.createElement("button");
    back.type="button"; back.className="ips-back-bar"; back.textContent="\u2190 Back to Dashboard";
    back.setAttribute("data-jump","offlineSummary");
    section.prepend(back);
  });
  ["offlineStaffReport","vehicleSearchBlock"].forEach(id=>{
  const staffReportEl=$(id);
  if(staffReportEl && !staffReportEl.querySelector(":scope > .ips-back-bar")){
    const back=document.createElement("button");
    back.type="button"; back.className="ips-back-bar";
    back.textContent="\u2190 Back to Dashboard";
    back.setAttribute("data-jump","offlineSummary");
    staffReportEl.prepend(back);
  }
  });
  window.addEventListener("popstate",()=>activate("dashboard"));
  // V22 menu scroll isolation: while the corner menu is open the
  // dashboard behind it must not move at all. overflow:hidden alone
  // does not stop touch scrolling on phones, so the body is pinned
  // with position:fixed at top:-scrollY (visual position unchanged)
  // and the exact scroll position is restored on close. A menu tap
  // that opens a section unlocks WITHOUT restoring, so activate()'s
  // scroll-to-top / scrollIntoView wins and is never undone by the
  // later toggle event (saved position is already cleared).
  let menuSavedScrollY=null;
  function lockMenuScroll(){
    if(menuSavedScrollY!==null) return;
    menuSavedScrollY=window.scrollY||document.documentElement.scrollTop||0;
    document.body.style.top=(-menuSavedScrollY)+"px";
    document.documentElement.classList.add("ips-menu-open");
    document.body.classList.add("ips-menu-open");
  }
  function unlockMenuScroll(restore=true){
    const y=menuSavedScrollY;
    menuSavedScrollY=null;
    document.documentElement.classList.remove("ips-menu-open");
    document.body.classList.remove("ips-menu-open");
    document.body.style.top="";
    if(restore && y!==null) window.scrollTo(0,y);
  }
  window.IPSOfflineShell={activate,activateFor,lockMenuScroll,unlockMenuScroll};
  // Corner-menu jumps must first open the page that contains the target,
  // otherwise the section stays hidden inside an inactive page.
  // V21: a menu tap closes the menu AND activates only that section
  // (page isolation), then scrolls to the top of the section. The
  // menu item is only shown when the account may open it, so a
  // permission-gate mismatch must not leave the target hidden.
  document.addEventListener("click",event=>{
    const btn=event.target.closest?.("[data-jump]"); if(!btn) return;
    const target=$(btn.getAttribute("data-jump"));
    const page=target ? target.closest(".ips-v2-page") : null;
    const menu=$("offlineCornerMenu");
    if(menu) menu.open=false;
    unlockMenuScroll(false);
    if(!target || !page){
      /* V54: no target = no stuck Processing, menu band, wahi page. */
      const overlay=$("ipsProcessingOverlay");
      if(overlay) overlay.classList.remove("ips-show");
      window.clearTimeout(window.__ipsOverlayTimer);
      btn.classList.remove("ips-tap-processing");
      btn.removeAttribute("aria-busy");
      btn.querySelectorAll(":scope > .ips-spinner").forEach(sp=>sp.remove());
      return;
    }
    if(page){
      let child=target;
      while(child && child.parentElement!==page) child=child.parentElement;
      activate(page.id.replace("ipsV2Page-",""),target);
      /* V52: focused own page starts at top (Back bar first),
         never scroll down then back up. */
      requestAnimationFrame(()=>window.scrollTo(0,0));
    }
  },true);
  // Menu panel scrolls internally; backdrop blocks taps/scroll reaching
  // form controls behind it, and an outside tap closes the menu.
  const menu=$("offlineCornerMenu");
  if(menu && !menu.dataset.ipsMenuGuard){
    menu.dataset.ipsMenuGuard="1";
    const backdrop=document.createElement("div");
    backdrop.className="ips-menu-backdrop"; backdrop.hidden=true;
    document.body.append(backdrop);
    const panel=$("offlineMenuPanel");
    if(panel){
      // Finger scroll inside the panel must never chain to the page or
      // backdrop behind it (menu appeared frozen on the phone).
      panel.addEventListener("touchmove",event=>event.stopPropagation(),{passive:true});
      panel.addEventListener("wheel",event=>event.stopPropagation(),{passive:true});
    }
    // Finger/wheel on the dimmed dashboard must never scroll it.
    backdrop.addEventListener("touchmove",event=>event.preventDefault(),{passive:false});
    backdrop.addEventListener("wheel",event=>event.preventDefault(),{passive:false});
    const syncMenu=()=>{
      backdrop.hidden=!menu.open;
      if(menu.open){
        lockMenuScroll();
        if(panel) panel.scrollTop=0;
      }else{
        // No-op if a section tap already unlocked without restoring.
        unlockMenuScroll(true);
      }
    };
    menu.addEventListener("toggle",syncMenu);
    backdrop.addEventListener("click",()=>{ menu.open=false; syncMenu(); });
    document.addEventListener("click",event=>{
      if(menu.open && !menu.contains(event.target)){ menu.open=false; syncMenu(); }
    });
    syncMenu();
  }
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
  // V25: unlock always lands on the dashboard (or Pending Sync when
  // ?pending=1). Restoring a saved section stacked the scanner under
  // the dashboard header in Aamir's final video.
  const wantPending=new URLSearchParams(window.location.search).get("pending")==="1";
  activate(wantPending ? "sync" : "dashboard",
    wantPending ? $("queueSection") : null);
}
window.addEventListener("ips-offline-v2-unlocked",setupShell);
// If the client restored an already-unlocked view, initialize after script load.
if(window.IPSOfflineV2?.isReady()) setupShell();

// V39 tap processing: static light blue/green colour + a small circular
// spinner (daira) that rotates on the tapped option, same feel online and
// offline. Only the 18px spinner rotates; the button does not repaint or
// transform, so no ghost/double text. Page-load links also get the
// circular overlay until the next page paints.
function ipsSpinnerOverlay(){
  let o=document.getElementById("ipsProcessingOverlay");
  if(!o){o=document.createElement("div");o.id="ipsProcessingOverlay";
    o.setAttribute("role","status");o.setAttribute("aria-label","Processing");
    o.innerHTML='<div class="ips-processing-card"><div class="ips-spinner ips-spinner-large" aria-hidden="true"></div><div>Processing…</div></div>';
    document.body.appendChild(o);}
  return o;
}
function ipsShowProcessing(){
  ipsSpinnerOverlay().classList.add("ips-show");
  window.clearTimeout(window.__ipsOverlayTimer);
  window.__ipsOverlayTimer=window.setTimeout(()=>{
    const o=document.getElementById("ipsProcessingOverlay");
    if(o)o.classList.remove("ips-show");
  },15000);
}
window.ipsShowProcessing=ipsShowProcessing;
window.addEventListener("pageshow",()=>{
  const o=document.getElementById("ipsProcessingOverlay");
  if(o)o.classList.remove("ips-show");
});
document.addEventListener("click",event=>{
  const el=event.target.closest &&
    event.target.closest("button,a,summary,.menu-link");
  if(!el || el.disabled) return;
  el.classList.add("ips-tap-processing");
  el.setAttribute("aria-busy","true");
  let spinner=null;
  if(!(el.querySelector && el.querySelector(":scope > .ips-spinner"))){
    spinner=document.createElement("span");
    spinner.className="ips-spinner";
    spinner.setAttribute("aria-hidden","true");
    el.insertBefore(spinner,el.firstChild);
  }
  const link=el.closest("a[href]");
  const href=link ? (link.getAttribute("href")||"") : "";
  const navigates=link && href && href.charAt(0)!=="#" &&
    !href.startsWith("javascript:") && link.target!=="_blank" &&
    !link.hasAttribute("download");
  if(navigates) ipsShowProcessing();
  if(!navigates) window.setTimeout(()=>{
    el.classList.remove("ips-tap-processing");
    el.removeAttribute("aria-busy");
    if(spinner)spinner.remove();
  },900);
},true);
})();
