
/* ===== Online-like Offline Dashboard helpers ===== */
let ipsLastScrollAt = 0;
window.addEventListener("scroll", () => { ipsLastScrollAt = Date.now(); }, { passive: true });
function updateDubaiClock() {
  try {
    if (document.hidden) return;
    if (Date.now() - ipsLastScrollAt < 350) return; // no repaint ghost mid-scroll
    const now = new Date();
    const timeFmt = new Intl.DateTimeFormat("en-AE", {
      timeZone: "Asia/Dubai", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: true
    });
    const dateFmt = new Intl.DateTimeFormat("en-AE", {
      timeZone: "Asia/Dubai", weekday: "long", day: "2-digit", month: "long", year: "numeric"
    });
    const t = document.getElementById("ipsDubaiClockTime");
    const d = document.getElementById("ipsDubaiClockDate");
    const tv = timeFmt.format(now), dv = dateFmt.format(now);
    if (t && t.textContent !== tv) t.textContent = tv;
    if (d && d.textContent !== dv) d.textContent = dv;
  } catch (e) {}
}

// Display-only role label, same mapping as the online Welcome bar
// (app_postgres.py: 'Admin' if role in ['admin', 'GM']). The internal
// role/permissions in config() are unchanged.
function displayRole(role) {
  if (role === "admin" || role === "GM") return "Admin";
  return role || "Authorized user";
}

/* V41: VEHICLE OBSERVATION must be visible offline for every role
   (Aamir: vehicle observation bhi nahi hai offline workplace mein).
   A stale cached permission snapshot missing these keys hid the
   menu item/section entirely, so known staff roles always see it;
   the server still enforces record permission on sync. */
const IPS_OBSERVE_ROLES = ["admin","GM","Admin","Valet Staff","Security Staff",
  "IPS Area Manager","Area Manager","Supervisor / Team Leader",
  "Team Leader","Supervisor"];
function ipsCanObserve(role, canFn) {
  if (IPS_OBSERVE_ROLES.includes(role || "")) return true;
  return typeof canFn === "function" &&
    !!(canFn("record_parking_observation") || canFn("view_wrong_parking") ||
       canFn("view_without_ticket") || canFn("view_all_vehicles"));
}
function buildOfflineCornerMenu(canPermission, cfg) {
  const panel = document.getElementById("offlineMenuPanel");
  if (!panel) return;
  const can = name => typeof canPermission === "function" && !!canPermission(name);
  const role = (cfg && cfg.role) || "";
  const isGm = can("is_gm") || ["admin","GM"].includes(role);
  const fingerprintWasHidden = (() => {
    const b = document.getElementById("menuFingerprintBtn");
    return !b || b.hidden;
  })();
  const items = [];
  const jump = (label, jumpId, show) => {
    if (show) items.push(`<button type="button" class="menu-link" data-jump="${jumpId}">${label}</button>`);
  };
  const onlineOnly = (label, show) => {
    if (show) items.push(`<button type="button" class="menu-link" disabled aria-disabled="true">${label} <span class="ips-menu-online-only">online</span></button>`);
  };
  // Same names and order as the online dashboard corner menu.
  jump("ACCOUNT APPROVALS", "phase5ApprovalsSection", isGm);
  onlineOnly("ADMIN ACCOUNT", isGm);
  onlineOnly("🔐 PASSKEYS / DEVICE SECURITY", true);
  jump("QUICK LINKS &amp; OTHER FEATURES", "offlineQuickLinksSection", true);
  jump("SHORT-TIME WAITING", "shortWaitingOfflineSection", can("operate") || can("view_all_vehicles"));
  jump("VEHICLE OBSERVATION", "vehicleObservationOfflineSection",
    ipsCanObserve(role, can));
  jump("ACTIVE SHORT-TIME WAITING", "shortWaitingOfflineSection", can("view_all_vehicles"));
  jump("CENTRAL BARCODE SCANNER", "phase6ScannerSection",
    can("use_barcode_scanner") && can("use_qr_scanner") && role !== "Valet Staff");
  jump("SMART NUMBER PLATE SCANNER", "phase6PlateSection",
    can("use_photo_plate_scanner") && role !== "Valet Staff");
  jump("TICKET NUMBER SETTINGS", "offlineTicketSettingsSection", can("manage_ticket_settings"));
  jump("STAFF MANAGEMENT", "phase5StaffManagementSection", can("manage_staff"));
  jump("MANAGER MANAGEMENT", "phase5ManagerManagementSection", can("manage_managers"));
  const staffReport = can("view_staff_reports") && can("view_all_vehicles");
  jump("STAFF-WISE VEHICLE REPORT", "offlineStaffReport", staffReport);
  jump("DAILY &amp; MONTHLY REPORTS", "phase6ReportsSection", staffReport);
  jump("EXPORT EXCEL", "phase6ReportsSection", staffReport);
  jump("EXPORT PDF", "phase6ReportsSection", staffReport);
  jump("ATTENDANCE SHEET", "offlineAttendanceCard", staffReport);
  jump("VEHICLE SEARCH", "searchSection",
    ["admin", "GM"].includes(role) || can("search_vehicles") ||
    can("view_all_vehicles") || can("view_vehicle_records"));
  jump("VEHICLE RECORDS", "offlineVehicleRecords",
    ["admin", "GM", "IPS Area Manager", "Security Staff", "Valet Staff"].includes(role));
  jump("IPS WORKSPACE", "offlineSummary", true);
  // Offline-only extras grouped at the bottom under a clear heading,
  // so the top of the menu matches the online menu order.
  items.push('<div class="ips-menu-group" aria-hidden="true">OFFLINE WORKSPACE</div>');
  jump("RECEIVE VEHICLE", "receiveSection", can("operate"));
  jump("DELIVER VEHICLE", "deliverySection", can("operate"));
  jump("PAYMENT STATUS", "paymentUpdateSection", can("edit_payments"));
  jump("GUEST CHECK-OUT", "guestCheckoutSection", can("guest_checkout"));
  jump("PARKING MONITORING", "parkingManualOfflineSection", ipsCanObserve(role, can));
  jump("NOTIFICATIONS", "phase5NotificationsSection", can("view_notifications"));
  jump("APPROVALS", "phase5ApprovalsSection", can("approve_second_vehicle") && !isGm);
  jump("ACCOUNT &amp; ONLINE SERVICES", "onlineOnlyBoundariesSection", true);
  jump("PENDING SYNC", "queueSection", true);
  items.push('<button type="button" class="menu-link" id="menuRefreshBtn">DOWNLOAD / REFRESH DATA</button>');
  items.push('<button type="button" class="menu-link" id="menuSyncBtn">SYNC PENDING OPERATIONS</button>');
  items.push(`<button type="button" class="menu-link" id="menuFingerprintBtn"${fingerprintWasHidden ? " hidden" : ""}>ENABLE FINGERPRINT UNLOCK</button>`);
  items.push("<hr>");
  items.push('<a href="/" id="menuOnlineBtn">BACK TO ONLINE IPS</a>');
  // V55 (Aamir): admin clear data logout se upar menu mein aaye,
  // audit history bhi menu mein ho; select par next page + back.
  jump("ADMIN: CLEAR OLD VEHICLE DATA", "offlineClearVehicleDataSection",
    can("clear_old_data") || ["admin","GM","IPS Area Manager"].includes(role));
  jump("ADMIN: VIEW AUDIT HISTORY", "phase11AuditHistorySection",
    isGm || role === "IPS Area Manager");
  items.push('<button type="button" class="menu-link ips-menu-logout" id="menuLockBtn">⏻ LOCK</button>');
  panel.innerHTML = items.join("\n");

  panel.querySelectorAll("[data-jump]").forEach(btn => {
    btn.addEventListener("click", () => {
      const id = btn.getAttribute("data-jump");
      const target = document.getElementById(id) || document.querySelector("#" + id);
      const menu = document.getElementById("offlineCornerMenu");
      if (menu) menu.open = false;
      if (window.IPSOfflineShell && window.IPSOfflineShell.unlockMenuScroll) window.IPSOfflineShell.unlockMenuScroll(false);
      if (!target) {
        /* V54: missing section must not leave Processing spinning. */
        const overlay = document.getElementById("ipsProcessingOverlay");
        if (overlay) overlay.classList.remove("ips-show");
        window.clearTimeout(window.__ipsOverlayTimer);
        btn.classList.remove("ips-tap-processing");
        btn.removeAttribute("aria-busy");
        btn.querySelectorAll(":scope > .ips-spinner").forEach(sp => sp.remove());
      }
      if (target) {
        // Menu item is permission-gated when built; never leave its
        // section hidden by a gate mismatch (V21 menu navigation).
        let node = target;
        while (node && !node.classList.contains("ips-v2-page")) {
          if (node.hidden) node.hidden = false;
          node = node.parentElement;
        }
        if (window.IPSOfflineShell && window.IPSOfflineShell.activateFor) {
          window.IPSOfflineShell.activateFor(target);
        }
        requestAnimationFrame(() => window.scrollTo(0, 0)); /* V52 own page top */
      }
    });
  });
  const refreshBtn = document.getElementById("menuRefreshBtn");
  const syncBtn = document.getElementById("menuSyncBtn");
  const lockBtn = document.getElementById("menuLockBtn");
  if (refreshBtn) refreshBtn.addEventListener("click", () => {
    const b = document.getElementById("refreshButton"); if (b) b.click();
  });
  if (syncBtn) syncBtn.addEventListener("click", () => {
    const b = document.getElementById("syncButton"); if (b) b.click();
  });
  if (lockBtn) lockBtn.addEventListener("click", () => {
    window.dispatchEvent(new CustomEvent("ips-offline-v2-request-lock"));
    const menu = document.getElementById("offlineCornerMenu");
    if (menu) menu.open = false;
    if (window.IPSOfflineShell && window.IPSOfflineShell.unlockMenuScroll) window.IPSOfflineShell.unlockMenuScroll(false);
  });
}

// Start clock when page loads
setInterval(updateDubaiClock, 1000);
updateDubaiClock();

// Rebuild menu after successful unlock / dashboard render
const _origRenderOfflineDashboard = typeof renderOfflineDashboard === "function" ? renderOfflineDashboard : null;
if (_origRenderOfflineDashboard) {
  // will be patched after function is defined — see bottom patch
}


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
let pinResetBusy = false;
let fingerprintBusy = false;
// Fingerprint metadata for the currently unlocked vault (credentialId,
// prfSalt, wrapIv, wrappedKey only — never a PIN or biometric). Kept so
// encryptAndSave() preserves it on every save.
let currentFingerprint = null;
// Username of the confirmed online session, if any. While set, the lock
// page is locked to that account: another account's vault cannot be
// unlocked or reset on this device until sign-out / going offline.
let lockSessionUsername = null;
let lockStateToken = 0;
let sessionEventChannel = null;
let onlineSessionExpired = false;
// Stop background sync attempts after an authoritative authorization failure.
// A deliberate user retry clears this in-memory gate.
let syncAuthorizationBlocked = false;
// Automatic online/offline switching: only auto-return to the online app
// when this page actually saw an offline period first. If the user opens
// the workspace while already online (to unlock, reset PIN or download
// data), they must not be bounced back to the dashboard.
const IPS_OFFLINE_PERIOD_KEY = "ips_offline_period_v1";
// sessionStorage alone proved fragile on the phone: a pull-refresh /
// PWA tab restore could lose it, so the reload landed on the PIN page
// while ONLINE and auto-return never fired. Also persist a timestamped
// copy in localStorage. It is refreshed while the page is open offline
// (2-second ping), so a 30-minute window only expires when the app was
// closed offline for a long time -- then a manual online open of the
// workspace must not bounce. Manual opens also clear the flag (online
// menu click / passkey login handoff, below).
const IPS_OFFLINE_PERIOD_MAX_AGE_MS = 30 * 60 * 1000;
function ipsRememberOfflinePeriod() {
  try { sessionStorage.setItem(IPS_OFFLINE_PERIOD_KEY, "1"); } catch (_) {}
  try { localStorage.setItem(IPS_OFFLINE_PERIOD_KEY, String(Date.now())); } catch (_) {}
}
function ipsForgetOfflinePeriod() {
  try { sessionStorage.removeItem(IPS_OFFLINE_PERIOD_KEY); } catch (_) {}
  try { localStorage.removeItem(IPS_OFFLINE_PERIOD_KEY); } catch (_) {}
}
function ipsHadOfflinePeriod() {
  try {
    if (sessionStorage.getItem(IPS_OFFLINE_PERIOD_KEY) === "1") return true;
  } catch (_) {}
  try {
    const at = Number(localStorage.getItem(IPS_OFFLINE_PERIOD_KEY) || 0);
    if (at && Date.now() - at <= IPS_OFFLINE_PERIOD_MAX_AGE_MS) return true;
    if (at) localStorage.removeItem(IPS_OFFLINE_PERIOD_KEY);  // stale
  } catch (_) {}
  return false;
}
// Survives reload / pagehide-lock: if this tab saw an offline period and
// the page reloads while back online, auto-return must still happen
// instead of demanding the PIN again. A fresh online open has no flag.
let ipsWasOffline = !navigator.onLine || ipsHadOfflinePeriod();
if (!navigator.onLine) ipsRememberOfflinePeriod();
// Passkey-login handoff is a deliberate manual open of the workspace
// while online: stay here, do not auto-return.
if (/[?&]ips_sound=login\b/.test(window.location.search)) {
  ipsWasOffline = false;
  ipsForgetOfflinePeriod();
}
/* V56 (Aamir 2026-12-22: offline work open nahi hota ab): menu se
   IPS WORKSPACE tap ek deliberate manual open hai. Purana offline
   flag (30-min localStorage) ya slow/cold server ke ping failures
   isay arm kar dete thay, phir ping ok hote hi locked PIN page se
   seedha dashboard bounce ho jata tha — unlock ka mauqa hi nahi.
   Manual marker is visit mein locked bounce band karta hai; unlock
   ke baad asal offline period par auto-return pehle jaisa rehta hai. */
let ipsManualWorkspaceOpen = false;
try {
  if (/[?&]ips_manual=1\b/.test(window.location.search)) {
    sessionStorage.setItem("ips_manual_workspace_v1", "1");
  }
  ipsManualWorkspaceOpen =
    sessionStorage.getItem("ips_manual_workspace_v1") === "1";
} catch (_) {}
if (ipsManualWorkspaceOpen && navigator.onLine) {
  ipsWasOffline = false;
  ipsForgetOfflinePeriod();
}
let ipsPinInteracted = false;
function ipsLockedManualStay() {
  // Locked + user yahan PIN ke liye aaya hai (manual open ya PIN
  // field chhua): auto-return kabhi PIN page se bahar na phenke.
  if (currentKey && vaultData) return false;
  if (ipsManualWorkspaceOpen || ipsPinInteracted) return true;
  const pin = document.getElementById("offlinePin");
  if (pin && pin.value) return true;
  const active = document.activeElement;
  return !!(active && ["username", "offlinePin", "offlinePinConfirm",
    "offlineAccountSelect"].includes(active.id));
}
let ipsAutoReturnTimer = null;
let ipsAutoReturning = false;
// Badge flap guard: one failed ping must not flip the badge OFFLINE
// while returning online; two consecutive failures (or a real offline
// event) are required. A recent successful ping also outranks a
// flapping navigator.onLine.
let ipsPingFailures = 0;
let ipsLastPingOkAt = 0;
function ipsNotePingOk() { ipsPingFailures = 0; ipsLastPingOkAt = Date.now(); }
function ipsNotePingFailure() {
  ipsPingFailures += 1;
  if (ipsPingFailures >= 2) {
    /* V56: slow/cold server (subah Render wake) ke ping failures
       asal offline period NAHI hain. navigator.onLine true ho to
       sirf badge flip karo; offline flag arm karne se server jawab
       dete hi locked PIN page dashboard par bounce ho jata tha. */
    if (!navigator.onLine) {
      ipsWasOffline = true;
      ipsRememberOfflinePeriod();
    }
    updateConnection(false);
  }
  // Single failure: keep the current badge, the 2-second ping retries.
}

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
    } else if (/permission|required|please enter|please select|invalid|wrong|failed|unavailable|HTTPS|not allowed|could not|incorrect|forgot/i.test(text)) {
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

  const rendered = icons[type] + "  " + text;
  // Do not re-show the identical message on refresh/sync retries: keep
  // the original auto-hide timer so it cannot stay on screen forever.
  if (!target.hidden && target.textContent === rendered && target._ipsAutoHide) return;
  // A different success/info message must not replace (and re-time) one
  // already showing: refresh/sync chatter after unlock otherwise kept
  // the banner alive well past 4 seconds on the phone.
  if ((type === "success" || type === "info") && !target.hidden &&
      target._ipsAutoHide) return;
  target.hidden = false;
  target.classList.remove("hidden");
  target.classList.remove("status-success", "status-error", "status-info");
  target.classList.add("status-" + type);
  target.setAttribute("role", type === "error" ? "alert" : "status");
  target.setAttribute("aria-live", "polite");
  target.textContent = rendered;
  target.classList.toggle("ips-message-pending",
    /Pending Sync|pending work could not sync/i.test(text));
  if (target._ipsAutoHide) clearTimeout(target._ipsAutoHide);
  target._ipsAutoHide = null;
  if (type === "success" || type === "info") {
    target._ipsAutoHide = setTimeout(() => {
      target.hidden = true;
      target._ipsAutoHide = null;
    }, 4000);
  }
}

// Hide the workspace banner immediately (badge flips online / auto-return
// starts, or locking) instead of leaving a stale success message behind.
let ipsUnlockMessageShown = false;
function hideWorkspaceMessage() {
  const target = $("message");
  if (!target) return;
  if (target._ipsAutoHide) clearTimeout(target._ipsAutoHide);
  target._ipsAutoHide = null;
  target.hidden = true;
}

const LAST_USERNAME_KEY = "ips_offline_last_username";
const SIGNED_IN_USERNAME_KEY = "ips_signed_in_username_v1";

// V57: the account signed in online on this phone, stamped by every
// authenticated online page. Wi-Fi off -> cached PIN shell cannot ask
// the server, so this is how it knows Amir (not the last remembered
// Admin) is the account to auto-fill. Cleared on logout; the
// logged-out flag also vetoes a stale stamp.
function signedInUsername() {
  try {
    if (localStorage.getItem("ips_logged_out_v1") === "1") return "";
    return (localStorage.getItem(SIGNED_IN_USERNAME_KEY) || "").trim();
  } catch (_) { return ""; }
}

function rememberSignedInUsername(username) {
  try {
    if (username) {
      localStorage.setItem(SIGNED_IN_USERNAME_KEY, username);
      localStorage.removeItem("ips_logged_out_v1");
    }
  } catch (_) {}
}

function rememberedUsername() {
  try { return (localStorage.getItem(LAST_USERNAME_KEY) || "").trim(); }
  catch (_) { return ""; }
}

function rememberUsername(username) {
  // Username only, never the PIN, so the offline lock screen can prefill it.
  try {
    if (username) localStorage.setItem(LAST_USERNAME_KEY, username);
  } catch (_) {}
}

function applyLockUsername(username, readonly) {
  const field = $("username");
  if (!field || !username) return;
  field.value = username;
  // V57: stays readonly until the user taps it, so Chrome's saved
  // password popup never attaches to username/PIN and changes the
  // account. A confirmed signed-in account stays readonly.
  field.readOnly = !!readonly || !field.dataset.ipsUserTouched;
  field.classList.toggle("ips-username-readonly", !!readonly);
  field.title = readonly
    ? "This is the IPS account signed in on this phone."
    : "";
  const select = $("offlineAccountSelect");
  if (select && [...select.options].some(option => option.value === username)) {
    select.value = username;
  }
}

async function prefillLockUsername() {
  // Offline (or before the server answers): prefill the last username used
  // on this phone so nobody has to guess it, but keep it editable.
  const signedIn = signedInUsername();
  const remembered = signedIn || rememberedUsername();
  if (remembered) {
    // Signed-in account wins over a stale remembered account and
    // over whatever a saved-password popup may have filled in.
    applyLockUsername(remembered, false);
  }
  if (!navigator.onLine) {
    // No confirmed session offline: the account switcher lists every
    // account with a vault on this phone so each person (Admin, Area
    // Manager, Team Leader, Security, Valet) can pick their own account.
    lockSessionUsername = null;
    const field = $("username");
    if (field && field.value.trim()) applyLockUsername(field.value.trim(), false);
    refreshLockAccountState();
    return;
  }
  try {
    const serverConfig = await fetchBootstrap();
    if (serverConfig && serverConfig.username) {
      // The vault is keyed by the server username. Lock the field to the
      // signed-in account so a typed nickname cannot cause a wrong-vault
      // "Incorrect PIN" failure, and so another account's vault (for
      // example an old test account) cannot be unlocked or reset while
      // this account is signed in.
      lockSessionUsername = serverConfig.username;
      rememberUsername(serverConfig.username);
      rememberSignedInUsername(serverConfig.username);
      applyLockUsername(serverConfig.username, true);
      refreshLockAccountState();
      return;
    }
    lockSessionUsername = null;
  } catch (_) {
    // No valid online session: keep the remembered username editable so
    // the existing offline vault can still be unlocked with its PIN.
    lockSessionUsername = null;
    const field = $("username");
    if (field && field.value.trim()) applyLockUsername(field.value.trim(), false);
  }
  refreshLockAccountState();
}

function clearUnlockedWorkspace(message) {
  // V22: never leave the body scroll-locked (position:fixed) on the
  // PIN page if the workspace locks while the menu is open.
  const _menu=$("offlineCornerMenu"); if(_menu) _menu.open=false;
  if (window.IPSOfflineShell && window.IPSOfflineShell.unlockMenuScroll) window.IPSOfflineShell.unlockMenuScroll(false);
  stopOfflineBarcodeScanner();
  ipsUnlockMessageShown = false;
  hideWorkspaceMessage();
  if ($("ipsOfflineBellRoot")) $("ipsOfflineBellRoot").hidden = true;
  const lockedUsername = currentUsername;
  currentKey=null;
  currentSalt=null;
  currentUsername=null;
  vaultData=null;
  currentFingerprint=null;

  const workspace=$("workspace");
  const lockSection=$("lockSection");
  if(workspace) workspace.classList.add("hidden");
  if(lockSection) lockSection.classList.remove("hidden");
  if($("offlinePin")) $("offlinePin").value="";
  if($("username")) {
    const prefill = lockedUsername || rememberedUsername() || $("username").value.trim();
    if (prefill) applyLockUsername(prefill, $("username").readOnly);
  }

  const lockMessage=$("lockMessage");
  if(lockMessage) {
    if (lockMessage._ipsAutoHide) clearTimeout(lockMessage._ipsAutoHide);
    lockMessage._ipsAutoHide = null;
    lockMessage.hidden = false;
    lockMessage.textContent=String(message || "Offline workspace locked. Enter your IPS username and PIN to unlock.");
    lockMessage.classList.remove("status-success","status-error");
    lockMessage.classList.add("status-info");
    lockMessage.setAttribute("role","status");
  }
  window.dispatchEvent(new CustomEvent("ips-offline-v2-locked"));
  // Show the device account list / fingerprint button for the locked page.
  refreshLockAccountState();
}

window.addEventListener("ips-offline-v2-request-lock", () => {
  clearUnlockedWorkspace("Offline workspace locked. Enter your IPS username and PIN to unlock again.");
});
function lockForAccountSwitch() {
  clearUnlockedWorkspace("A different IPS account is signed in. This offline vault is locked. The encrypted data and pending queue remain saved for the original account.");
  // Rebuild the permission-aware shell for the currently authenticated account.
  // The route is no-store and redirects to login if the session is no longer valid.
  if(navigator.onLine) window.location.replace("/offline-work-v2");
}

function updateConnection(forceOnline) {
  let online=forceOnline===undefined ? !!navigator.onLine : !!forceOnline;
  if (forceOnline===undefined && !online &&
      Date.now() - ipsLastPingOkAt < 10000) {
    // navigator.onLine flapped false seconds after a successful ping
    // (seen on the phone while returning online): trust the ping.
    online = true;
  }
  if(!online && !navigator.onLine) { ipsWasOffline=true; ipsRememberOfflinePeriod(); }
  const queue=(vaultData && vaultData.queue) || [];
  const hasConflict=queue.some(item=>item.status==="Conflict");
  const hasPending=queue.length>0;
  const syncState=!online ? (hasPending ? "Offline — Sync Pending" : "Offline") :
    hasConflict ? "Online — Sync Conflict" : hasPending ? "Online — Sync Pending" : "Online — Synced";
  $("connection").textContent = online
    ? ("Internet: Online | " + syncState)
    : ("OFFLINE MODE — Internet disconnected | " + syncState);
  $("connection").className = online ? "status status-success" : "status status-error";
  // Phase 1: one prominent status badge, same place online and offline.
  // Only this badge changes when the internet goes on or off.
  const badge = $("ipsConnectionBadge");
  if (badge) {
    badge.textContent = online
      ? ("🟢 ONLINE" + (hasPending ? " — Pending sync: " + queue.length : ""))
      : ("🔴 OFFLINE" + (hasPending ? " — Pending sync: " + queue.length : ""));
    badge.className = online ? "is-online" : "is-offline";
    badge.title = hasPending ? "Tap to open Pending Sync" : "";
    badge.style.cursor = hasPending ? "pointer" : "default";
  }
}


function syncItemLabel(item) {
  if(!item) return "offline operation";
  const label=String(item.operation_type || "offline operation").replace(/_/g," ");
  const detail=[item.data && item.data.plate_number ? "plate "+item.data.plate_number : "",
    item.data && item.data.ticket_number ? "ticket "+item.data.ticket_number : ""]
    .filter(Boolean).join(", ");
  return detail ? label+" ("+detail+")" : label;
}
const IPS_SYNC_TIMEOUT_MS=15000;
const IPS_SYNC_STALE_MS=20000;
async function ipsFetchWithTimeout(url, options={}, timeoutMs=IPS_SYNC_TIMEOUT_MS) {
  const controller=("AbortController" in window) ? new AbortController() : null;
  const timer=controller ? setTimeout(()=>controller.abort(), timeoutMs) : null;
  try {
    return await fetch(url, controller ? {...options, signal:controller.signal} : options);
  } catch(error) {
    if(error && error.name==="AbortError") {
      const timeoutError=new Error("Sync timed out after "+Math.round(timeoutMs/1000)+" seconds. The item stays saved on this phone; tap Retry Sync.");
      timeoutError.code="sync_timeout";
      throw timeoutError;
    }
    throw error;
  } finally { if(timer) clearTimeout(timer); }
}
function ipsRecoverStaleSyncing() {
  // V39: an item left in "Syncing" (app closed, fetch hung, phone slept)
  // must never stay stuck on that word. Past the stale limit it becomes
  // Retry with an exact reason; the same operation ID is kept, so the
  // server idempotency check prevents any duplicate if it did save.
  let recovered=0;
  ((vaultData && vaultData.queue) || []).forEach(item=>{
    if(item.status!=="Syncing") return;
    const last=item.last_attempt_at ? Date.parse(item.last_attempt_at) : 0;
    if(!last || Date.now()-last>IPS_SYNC_STALE_MS) {
      item.status="Retry";
      item.error="Previous sync timed out or was interrupted. Tap Retry Sync; IPS will check if it already saved, so it will not duplicate.";
      item.last_error=item.error;
      recovered++;
    }
  });
  return recovered;
}
function syncItemReason(item) {
  let reason=item ? (item.error || item.last_error || item.status || "") : "";
  if(reason==="Syncing") reason="sync in progress — if it does not finish, open Pending Sync and tap Retry Sync";
  return syncItemLabel(item)+(reason ? ": "+reason : "");
}
function openPendingSync() {
  const target=$("queueSection");
  if(!target || !vaultData) return;
  const menu=$("offlineCornerMenu"); if(menu) menu.open=false;
  if(window.IPSOfflineShell && window.IPSOfflineShell.unlockMenuScroll) window.IPSOfflineShell.unlockMenuScroll(false);
  if(window.IPSOfflineShell && window.IPSOfflineShell.activateFor) {
    window.IPSOfflineShell.activateFor(target);
  }
  target.scrollIntoView({block:"start"});
}

const IPS_PENDING_NOTICE_KEY="ips_pending_sync_notice_v1";
function ipsStorePendingNotice() {
  try {
    const queue=(vaultData && vaultData.queue) || [];
    if(!queue.length) { localStorage.removeItem(IPS_PENDING_NOTICE_KEY); return; }
    const first=queue.find(row=>row.error || row.last_error) || queue[0];
    localStorage.setItem(IPS_PENDING_NOTICE_KEY, JSON.stringify({
      count: queue.length, reason: syncItemReason(first),
      username: currentUsername || "", at: Date.now()
    }));
  } catch (_) {}
}
function ipsClearPendingNotice() {
  try { localStorage.removeItem(IPS_PENDING_NOTICE_KEY); } catch (_) {}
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

function deleteVault(username) {
  // Deletes only this account's encrypted record; other users' vault
  // records on this phone are untouched.
  return new Promise((resolve,reject) => {
    const tx = db.transaction(STORE,"readwrite");
    tx.objectStore(STORE).delete(username);
    tx.oncomplete = resolve;
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error);
  });
}

function listVaultUsernames() {
  // Usernames of every offline vault saved on this device (shared phones
  // can hold one vault per account). Keys only; no encrypted data is read.
  return new Promise((resolve,reject) => {
    const request = db.transaction(STORE,"readonly")
      .objectStore(STORE).getAllKeys();
    request.onsuccess = () => resolve(
      (request.result || []).map(key => String(key)).sort()
    );
    request.onerror = () => reject(request.error);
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
    // Extractable only so fingerprint unlock can wrap this same vault key
    // with a PRF-derived key after a PIN unlock; the PIN itself is never
    // stored. The key already decrypts the vault while unlocked.
    material,{name:"AES-GCM",length:256},true,["encrypt","decrypt"]
  );
}

let vaultSaveChain=Promise.resolve();
async function encryptAndSave() {
  const run=()=>encryptAndSaveNow();
  vaultSaveChain=vaultSaveChain.then(run,run);
  return vaultSaveChain;
}
async function encryptAndSaveNow() {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const plaintext = new TextEncoder().encode(JSON.stringify(vaultData));
  const ciphertext = await crypto.subtle.encrypt(
    {name:"AES-GCM",iv},currentKey,plaintext
  );
  const record = {
    username:currentUsername,
    salt:toBase64(currentSalt),
    iv:toBase64(iv),
    ciphertext:toBase64(ciphertext),
    updated_at:new Date().toISOString()
  };
  // Preserve fingerprint wrap metadata across saves; old records without
  // it stay unchanged, and PIN reset deletes the whole record (including
  // fingerprint metadata) before creating fresh storage.
  if (currentFingerprint) record.fingerprint = currentFingerprint;
  await putVault(record);
}

async function decryptVaultWithKey(record,key) {
  const salt=fromBase64(record.salt);
  const iv=fromBase64(record.iv);
  const ciphertext=fromBase64(record.ciphertext);
  const plaintext=await crypto.subtle.decrypt(
    {name:"AES-GCM",iv},key,ciphertext
  );
  return {
    key,salt,
    data:JSON.parse(new TextDecoder().decode(plaintext))
  };
}

async function decryptVault(record,pin) {
  const salt=fromBase64(record.salt);
  const key=await deriveKey(pin,salt);
  return decryptVaultWithKey(record,key);
}

async function fetchBootstrap() {
  const response=await ipsFetchWithTimeout("/api/offline-bootstrap",{
    credentials:"same-origin",cache:"no-store"
  });
  if(response.status===401 || response.status===403) {
    const error = new Error(response.status===401
      ? "Online login expired. Log in again."
      : "Online access denied. Check your IPS account permissions.");
    error.status = response.status;
    throw error;
  }
  if(!response.ok) return null;
  const data=await response.json();
  return data.ok && data.username ? data : null;
}

// ---------- Multi-account lock page + fingerprint unlock ----------
// Every IPS account (Admin/GM, IPS Area Manager, Supervisor / Team
// Leader, Security Staff, Valet Staff) can set up its own offline vault
// on a device: log in online, open the workspace, create an own PIN the
// first time, and data downloads automatically. The bootstrap endpoint
// has no role block, so no role is excluded. Only valet staff mainly
// need sync, but offline + automatic sync stay available for all.

function fingerprintSupported() {
  return !!(window.isSecureContext && "PublicKeyCredential" in window &&
    navigator.credentials &&
    typeof PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable === "function");
}

async function fingerprintPlatformAvailable() {
  if (!fingerprintSupported()) return false;
  try {
    return !!(await PublicKeyCredential
      .isUserVerifyingPlatformAuthenticatorAvailable());
  } catch (_) { return false; }
}

async function refreshLockAccountState() {
  // Populate the shared-device account switcher from IndexedDB vault keys,
  // show first-time vs returning PIN guidance, and show the fingerprint
  // button only when the selected account's vault has fingerprint
  // metadata and this device supports WebAuthn PRF. PIN always remains.
  if (!db) return;
  const token = ++lockStateToken;
  let names = [];
  try { names = await listVaultUsernames(); } catch (_) { names = []; }
  if (token !== lockStateToken) return;
  const select = $("offlineAccountSelect");
  const switcher = $("offlineAccountSwitcher");
  const field = $("username");
  if (!select || !field) return;
  const options = [...names];
  const signedIn = signedInUsername();
  if (lockSessionUsername && !options.includes(lockSessionUsername)) {
    options.unshift(lockSessionUsername);
  } else if (signedIn && !options.includes(signedIn)) {
    options.unshift(signedIn);
  }
  select.innerHTML = "";
  options.forEach(name => {
    const option = document.createElement("option");
    option.value = name;
    option.textContent = names.includes(name)
      ? name
      : name + " (first time on this phone)";
    select.append(option);
  });
  if (switcher) switcher.hidden = options.length === 0;
  const usernameWrap = $("usernameFieldWrap");
  if (usernameWrap) usernameWrap.hidden = options.length > 0;
  // Online with a confirmed session, selection is locked to the signed-in
  // account. Offline, each person selects their own account.
  select.disabled = !!lockSessionUsername;
  select.title = lockSessionUsername
    ? "Signed in as " + lockSessionUsername + ". Sign out online to use another account."
    : "Choose your account saved on this phone.";
  let selected = lockSessionUsername || signedIn || "";
  if (!selected) {
    const typed = field.value.trim();
    const remembered = rememberedUsername();
    selected = names.includes(typed) ? typed
      : names.includes(remembered) ? remembered
      : (names[0] || typed || remembered || "");
  }
  if (selected) {
    if (options.includes(selected)) select.value = selected;
    applyLockUsername(selected, !!lockSessionUsername);
  }
  let record = null;
  if (selected && names.includes(selected)) {
    try { record = await getVault(selected); } catch (_) { record = null; }
    if (token !== lockStateToken) return;
  }
  const setup = $("offlineSetupMessage");
  const unlockButton = $("unlockButton");
  const firstTime = !!(selected && !record);
  const onlineConfirmed = firstTime && lockSessionUsername === selected;
  if (setup) {
    if (onlineConfirmed) {
      setup.textContent = "First time on this phone: create your offline PIN for " +
        selected + " and type it again to confirm. Tap Create PIN & " +
        "Download Data — your data downloads automatically, then " +
        "offline will work.";
    } else if (selected && record) {
      // V25: single clean PIN label below; no repeated instruction.
      setup.textContent = "";
    } else if (firstTime && !navigator.onLine) {
      // V57: offline first time must explain itself. A PIN cannot be
      // created offline; setup is online first, once per account.
      setup.textContent = "Offline setup is not done for " + selected +
        " on this phone yet, so there is no PIN to unlock. Turn the " +
        "internet ON, log in online as " + selected + ", open menu " +
        "\u2192 IPS WORKSPACE, create your PIN and let the data " +
        "download. After that, offline will work.";
    } else if (selected) {
      setup.textContent = "Log in online first as " + selected +
        ", open menu \u2192 IPS WORKSPACE, then create your offline " +
        "PIN on this phone and let the data download.";
    } else {
      setup.textContent = "Log in online first, open menu \u2192 IPS " +
        "WORKSPACE, then create your offline PIN on this phone.";
    }
  }
  // First-time setup shows PIN + Confirm together from the start,
  // instead of revealing Confirm only after a silent-looking tap.
  const confirmWrap = $("offlinePinConfirmWrap");
  if (confirmWrap) confirmWrap.hidden = !firstTime;
  if (unlockButton && !unlockButton.disabled) {
    unlockButton.textContent = onlineConfirmed
      ? "Create PIN & Download Data"
      : (firstTime && !navigator.onLine)
        ? "Create PIN (internet needed)"
        : "Unlock Offline Workspace";
  }
  const fingerprintButton = $("fingerprintUnlockButton");
  if (fingerprintButton) {
    const hasFingerprint = !!(record && record.fingerprint &&
      record.fingerprint.credentialId && record.fingerprint.wrappedKey);
    fingerprintButton.hidden = !(hasFingerprint && fingerprintSupported());
    if (hasFingerprint && fingerprintSupported()) {
      // Confirm a platform authenticator really exists before offering it.
      fingerprintPlatformAvailable().then(available => {
        if (token === lockStateToken && !available) {
          fingerprintButton.hidden = true;
        }
      });
    }
  }
}

async function prfOutputFromAssertion(credentialId, prfSalt) {
  const assertion = await navigator.credentials.get({
    publicKey: {
      challenge: crypto.getRandomValues(new Uint8Array(32)),
      allowCredentials: [{type: "public-key", id: credentialId}],
      userVerification: "required",
      timeout: 60000,
      extensions: {prf: {eval: {first: prfSalt}}}
    }
  });
  const results = assertion && assertion.getClientExtensionResults
    ? assertion.getClientExtensionResults() : null;
  const first = results && results.prf && results.prf.results
    ? results.prf.results.first : null;
  if (!first) {
    throw new Error("Fingerprint PRF is not supported on this device. Enter your PIN instead.");
  }
  return first;
}

async function prfKek(prfOutput) {
  const material = await crypto.subtle.importKey(
    "raw", prfOutput, "HKDF", false, ["deriveKey"]
  );
  return crypto.subtle.deriveKey(
    {name: "HKDF", hash: "SHA-256",
     salt: new TextEncoder().encode("ips-offline-fingerprint-v1"),
     info: new TextEncoder().encode("wrap-vault-key")},
    material, {name: "AES-GCM", length: 256}, false, ["encrypt", "decrypt"]
  );
}

async function enableFingerprintUnlock() {
  // Additive only: PIN unlock always remains as fallback. Stores only
  // credentialId/prfSalt/wrapIv/wrappedKey; never the PIN or biometric.
  if (fingerprintBusy) return;
  if (!currentKey || !vaultData || !currentUsername) {
    showMessage("Unlock with your PIN first, then enable fingerprint unlock.", "error");
    return;
  }
  if (!(await fingerprintPlatformAvailable())) {
    showMessage("Fingerprint unlock is not supported on this device or browser. Your PIN still works.", "error");
    return;
  }
  fingerprintBusy = true;
  const previous = currentFingerprint;
  try {
    const prfSalt = crypto.getRandomValues(new Uint8Array(32));
    const credential = await navigator.credentials.create({
      publicKey: {
        challenge: crypto.getRandomValues(new Uint8Array(32)),
        rp: {name: "IPS Vehicle Tracking System"},
        user: {
          id: new TextEncoder().encode(currentUsername).slice(0, 64),
          name: currentUsername,
          displayName: currentUsername
        },
        pubKeyCredParams: [
          {type: "public-key", alg: -7},
          {type: "public-key", alg: -257}
        ],
        authenticatorSelection: {
          authenticatorAttachment: "platform",
          residentKey: "preferred",
          userVerification: "required"
        },
        timeout: 60000,
        attestation: "none",
        extensions: {prf: {eval: {first: prfSalt}}}
      }
    });
    if (!credential || !credential.rawId) {
      throw new Error("Fingerprint setup was cancelled. Your PIN still works.");
    }
    const ext = credential.getClientExtensionResults
      ? credential.getClientExtensionResults() : null;
    let prfOutput = ext && ext.prf && ext.prf.results
      ? ext.prf.results.first : null;
    if (!prfOutput) {
      // Some platforms only return PRF output on an assertion.
      prfOutput = await prfOutputFromAssertion(credential.rawId, prfSalt);
    }
    const kek = await prfKek(prfOutput);
    const rawVaultKey = await crypto.subtle.exportKey("raw", currentKey);
    const wrapIv = crypto.getRandomValues(new Uint8Array(12));
    const wrappedKey = await crypto.subtle.encrypt(
      {name: "AES-GCM", iv: wrapIv}, kek, rawVaultKey
    );
    currentFingerprint = {
      credentialId: toBase64(credential.rawId),
      prfSalt: toBase64(prfSalt),
      wrapIv: toBase64(wrapIv),
      wrappedKey: toBase64(wrappedKey),
      created_at: new Date().toISOString()
    };
    await encryptAndSave();
    updateFingerprintMenuButton();
    showMessage("Fingerprint unlock enabled for " + currentUsername +
      ". Your PIN still works as a backup.", "success");
  } catch (error) {
    currentFingerprint = previous;
    showMessage((error && error.message) ||
      "Fingerprint unlock could not be enabled. Your PIN still works.", "error");
  } finally {
    fingerprintBusy = false;
  }
}

async function updateFingerprintMenuButton() {
  const button = $("menuFingerprintBtn");
  if (!button) return;
  const available = !!(currentKey && vaultData) &&
    await fingerprintPlatformAvailable();
  button.hidden = !available;
  button.textContent = currentFingerprint
    ? "Replace fingerprint unlock"
    : "Enable fingerprint unlock";
}


async function downloadAllVehicles() {
  const all=[];
  let offset=0;
  const limit=500;
  let accessRevoked=false;

  while(true) {
    const response=await fetch(
      `/api/offline-vehicles?limit=${limit}&offset=${offset}`,
      {credentials:"same-origin",cache:"no-store"}
    );
    if(response.status===401) {
      const error = new Error("Online login expired. Log in again.");
      error.status = response.status;
      throw error;
    }
    if(response.status===403) {
      // The vehicle-list endpoint is the current server authorization source.
      // Drop stale server rows, while refreshOfflineData preserves local rows and queue.
      accessRevoked=true;
      return {vehicles:[], accessRevoked};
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
      if (detailResponse.status === 401) {
        const error = new Error("Online login expired. Log in again.");
        error.status = detailResponse.status;
        throw error;
      }
      if (detailResponse.status === 403) {
        // Authorization may change between the vehicle-list and detail requests.
        // Do not retain stale server vehicle rows when the detail endpoint now denies access.
        // The caller replaces server rows with an empty snapshot while preserving local rows/queue.
        accessRevoked=true;
        return {vehicles:[], accessRevoked};
      }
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
  return {vehicles:all, accessRevoked};
}

function config() {
  return vaultData.config || {};
}

function permission(name) {
  return !!(config().permissions || {})[name];
}

// Offline Workspace v2 shell bridge. Keep the existing encrypted vault and
// server-provided permission snapshot; never invent or override permissions.
window.IPSOfflineV2 = {
  can: name => permission(name),
  role: () => (config() || {}).role || "",
  isReady: () => !!vaultData
};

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
    if(id==="received_staff_id"){
      const self=document.createElement("option");
      self.value="self"; self.textContent="Self-Parked by Guest";
      select.appendChild(self);
    }
    staff.forEach(person=>{
      const option=document.createElement("option");
      option.value=person.id;
      option.textContent=person.name+(person.focal_id?" - "+person.focal_id:"");
      select.appendChild(option);
    });
  });
  if(config().own_staff_id) {
    $("received_staff_id").value=String(config().own_staff_id);
    $("delivery_staff_id").value=String(config().own_staff_id);
  }
}

const FALLBACK_EMIRATES=["Dubai","Abu Dhabi","Sharjah","Ajman","Umm Al Quwain","Ras Al Khaimah","Fujairah","Saudi Arabia","Qatar","Oman","Bahrain","Kuwait"];
function setupOptions() {
  const options=config().options || {};
  const emirates=(options.emirates && options.emirates.length) ? options.emirates : FALLBACK_EMIRATES;
  fillSelect("emirate",emirates,"Select Emirate");
  // Same emirate/country dropdown as online in every offline form;
  // plate number/code stay manual. IDs/values unchanged for queue payloads.
  ["vo_emirate","pm_emirate","sw_emirate"].forEach(id=>fillSelect(id,emirates,"Select Emirate"));
  fillSelect("plate_category",options.categories,"Select Category");
  fillSelect("car_type",options.car_types,"Select Car Brand");
  fillSelect("color",options.colors,"Select Color");
  fillSelect("shift",options.shifts,"Select Shift");
  fillSelect("guest_type",options.guests,"Select Guest Type");
  fillStaff();
  const setDefault=(id,val)=>{const el=$(id);if(el&&[...el.options].some(o=>o.value===val))el.value=val;};
  setDefault("plate_category","Private"); setDefault("color","White");
  setDefault("shift","Morning"); setDefault("guest_type","Room Guest");
  if(config().next_ticket && !$("ticket_number").value) $("ticket_number").value=String(config().next_ticket);
  const _nt=$("offlineNextTicket"); if(_nt) _nt.textContent=config().next_ticket?String(config().next_ticket):"-";
  const ticketTypeEl=$("received_ticket_type");
  if(ticketTypeEl && !ticketTypeEl.dataset.ipsBound){ticketTypeEl.dataset.ipsBound="1";
    ticketTypeEl.addEventListener("change",()=>{const t=$("ticket_number");const without=ticketTypeEl.value!=="with_ticket";t.disabled=without;if(without)t.value="";else if(config().next_ticket&&!t.value)t.value=String(config().next_ticket);});}

  const timeModeEl=$("received_time_mode");
  if(timeModeEl && !timeModeEl.dataset.ipsBound){timeModeEl.dataset.ipsBound="1";
    timeModeEl.addEventListener("change",ipsToggleManualReceivingTime);}
  ipsToggleManualReceivingTime();
  const nowLocal=localDateTime();
  if($("delivery_date")&&!$("delivery_date").value)$("delivery_date").value=nowLocal.slice(0,10);
  if($("delivery_hour")&&$("delivery_hour").value==="")$("delivery_hour").value=nowLocal.slice(11,13);
  if($("delivery_minute")&&$("delivery_minute").value==="")$("delivery_minute").value=nowLocal.slice(14,16);
  const canOperate=permission("operate");
  $("receiveButton").disabled=!canOperate;
  $("deliveryButton").disabled=!canOperate;
  $("checkoutButton").disabled=!permission("guest_checkout");
  const checkoutPanel=$("checkoutButton").closest(".operation-panel");
  if(checkoutPanel) checkoutPanel.hidden=!permission("guest_checkout");
}


// V48 compact table builder (vehicle details jaise: one compact row,
// nowrap headings, side scroll, sticky first column, plate dropdown
// details row, Resolve full word). rows: {cells:[text|node], detail:[..]}
// detail items are strings or nodes; first cell may be a toggle button.
function ipsCompactTable(headers, widths, rows, emptyText) {
  const wrap=document.createElement("div"); wrap.className="tablewrap ips-compact-wrap";
  const table=document.createElement("table"); table.className="ips-compact-table";
  const total=widths.reduce((a,b)=>a+b,0);
  table.style.width=total+"px"; table.style.minWidth=total+"px";
  const colgroup=document.createElement("colgroup");
  widths.forEach(w=>{const c=document.createElement("col");c.style.width=w+"px";colgroup.append(c);});
  table.append(colgroup);
  const thead=document.createElement("thead"); const htr=document.createElement("tr");
  headers.forEach(text=>{const th=document.createElement("th");th.textContent=text;htr.append(th);});
  thead.append(htr); table.append(thead);
  const tbody=document.createElement("tbody");
  if(!rows.length){const tr=document.createElement("tr");const td=document.createElement("td");
    td.colSpan=headers.length; td.textContent=emptyText; tr.append(td); tbody.append(tr);}
  rows.forEach(row=>{
    const tr=document.createElement("tr");
    row.cells.forEach(cell=>{const td=document.createElement("td");
      if(cell instanceof Node) td.append(cell); else {td.textContent=cell==null||cell===""?"-":String(cell); td.title=td.textContent;}
      tr.append(td);});
    tbody.append(tr);
    if(row.detail && row.detail.length){
      const dtr=document.createElement("tr"); dtr.className="ips-detail-row"; dtr.hidden=true;
      const td=document.createElement("td"); td.colSpan=headers.length;
      const box=document.createElement("div"); box.className="ips-record-details";
      row.detail.forEach(item=>{if(item instanceof Node) box.append(item);
        else {const span=document.createElement("span"); span.textContent=item; box.append(span);}});
      td.append(box); dtr.append(td); tbody.append(dtr);
      const toggle=tr.querySelector(".ips-detail-toggle");
      if(toggle) toggle.addEventListener("click",()=>{dtr.hidden=!dtr.hidden;
        toggle.setAttribute("aria-expanded",dtr.hidden?"false":"true");});
    }
  });
  table.append(tbody); wrap.append(table); return wrap;
}
function ipsPlateToggle(plate) {
  const b=document.createElement("button"); b.type="button";
  b.className="ips-detail-toggle"; b.setAttribute("aria-expanded","false");
  b.textContent=(plate||"-")+" ▾"; return b;
}
function ipsResolveWrap(placeholder, label, onResolve) {
  const wrap=document.createElement("div"); wrap.className="ips-action-wrap";
  const input=document.createElement("input"); input.placeholder=placeholder;
  const button=document.createElement("button"); button.type="button";
  button.className="ips-resolve-btn"; button.textContent=label;
  button.addEventListener("click",()=>onResolve(input.value.trim()));
  wrap.append(input,button); return wrap;
}

window.ipsCompactTable=ipsCompactTable; window.ipsPlateToggle=ipsPlateToggle; window.ipsResolveWrap=ipsResolveWrap;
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
  const shown=active.filter(v=>withoutTicket.includes(v)||aged.some(x=>String(x.id)===String(v.id)));
  const rows=shown.map(v=>{
    const age=aged.find(x=>String(x.id)===String(v.id));
    const status=v.received_ticket_type==="without_ticket"?"WITHOUT TICKET":(age?(age.ageDays>=15?"15-DAY ALERT":"7-DAY ALERT"):"Parked");
    return {cells:[age?age.ageDays+" days":"-", v.ticket_number||"-", ipsPlateToggle(v.plate_number),
      [v.room_number,v.guest_name].filter(Boolean).join(" / ")||"-", v.parking_location||"-",
      v.received_time||"-", v.received_staff_name||"-", status],
      detail:["Plate: "+(v.plate_number||"-")+" "+(v.plate_code||""),"Emirate: "+(v.emirate||"-"),
        "Guest: "+(v.guest_name||"-"),"Room: "+(v.room_number||"-"),
        "Location: "+(v.parking_location||"-"),"Received: "+(v.received_time||"-"),
        "Receiving Staff: "+(v.received_staff_name||"-"),"Status: "+status]};
  });
  host.append(ipsCompactTable(["Age","Ticket","Plate","Room / Guest","Location","Received","Receiving Staff","Alert"],
    [90,130,150,150,140,150,140,130], rows, "No long-parked or without-ticket vehicles in saved records."));
}

// Valet quick actions: same four big buttons, order and permission
// gates as the online dashboard, linking to the existing offline pages
// (conditions opens Vehicle Records, exactly like the online anchor).
function renderOfflineQuickActions() {
  const host = $("offlineQuickActions");
  if (!host) return;
  const role = config().role || "";
  const actions = [];
  if (role === "Valet Staff" && permission("use_barcode_scanner") && permission("use_qr_scanner")) {
    actions.push(["CENTRAL BARCODE SCANNER", "phase6ScannerSection", "ips-quick-scanner"]);
  }
  if (role === "Valet Staff" && permission("use_photo_plate_scanner")) {
    actions.push(["SMART NUMBER PLATE SCANNER", "phase6PlateSection", ""]);
  }
  if (role === "Valet Staff" && permission("edit_payments")) {
    actions.push(["PAYMENT STATUS", "paymentUpdateSection", ""]);
  }
  if (role === "Valet Staff" && permission("view_condition_reports")) {
    actions.push(["VEHICLE CONDITIONS", "offlineVehicleRecords", ""]);
  }
  host.replaceChildren();
  host.hidden = !actions.length;
  actions.forEach(([label, targetId, className]) => {
    const button = document.createElement("button");
    button.type = "button";
    if (className) button.className = className;
    button.textContent = label;
    button.setAttribute("data-jump", targetId);
    button.addEventListener("click", () => {
      const target = $(targetId);
      if (!target) return;
      if (window.IPSOfflineShell && window.IPSOfflineShell.activateFor) {
        window.IPSOfflineShell.activateFor(target);
      }
      requestAnimationFrame(() => target.scrollIntoView({block: "start"}));
    });
    host.append(button);
  });
}

// Recently Parked Cars (Valet only, like online): latest 5 still-parked
// vehicles from the cached snapshot, newest first.
function renderOfflineRecentlyParked() {
  const section = $("offlineRecentlyParked");
  const host = $("offlineRecentlyParkedRows");
  if (!section || !host || !vaultData) return;
  const isValet = (config().role || "") === "Valet Staff";
  section.hidden = !isValet;
  if (!isValet) { host.replaceChildren(); return; }
  const recent = (vaultData.vehicles || [])
    .filter(v => !v.delivery_time || v.offline_delivery_pending)
    .slice()
    .sort((a, b) => String(b.received_time || "").localeCompare(String(a.received_time || "")) ||
      (Number(b.id) || 0) - (Number(a.id) || 0))
    .slice(0, 5);
  if ($("offlineRecentlyParkedCount")) {
    $("offlineRecentlyParkedCount").textContent = String(recent.length);
  }
  host.replaceChildren();
  if (!recent.length) {
    const empty = document.createElement("p");
    empty.className = "ips-recently-parked-empty";
    empty.textContent = "No recently parked vehicles.";
    host.append(empty);
    return;
  }
  const table = document.createElement("table");
  const thead = document.createElement("thead");
  const head = document.createElement("tr");
  table.className = "ips-records-one-row";
  ["Ticket", "Vehicle", "Emirate", "Received"].forEach(label => {
    const th = document.createElement("th"); th.textContent = label; head.append(th);
  });
  thead.append(head); table.append(thead);
  const tbody = document.createElement("tbody");
  recent.forEach(v => {
    const tr = document.createElement("tr");
    [v.ticket_number || "-",
     v.plate_number || "-",
     v.emirate || "-",
     v.received_time ? String(v.received_time).replace("T", " ").slice(0, 16) : "-"
    ].forEach(value => {
      const td = document.createElement("td"); td.textContent = String(value); tr.append(td);
    });
    tbody.append(tr);
  });
  table.append(tbody);
  host.append(table);
}

// Notification bell with red unread count from the cached snapshot,
// same look/place as the online injected bell.
function updateOfflineBell() {
  const root = $("ipsOfflineBellRoot");
  const count = $("ipsOfflineBellCount");
  if (!root || !count) return;
  const unlocked = !!vaultData && !$("workspace").classList.contains("hidden");
  root.hidden = !unlocked;
  if (!unlocked) return;
  const notifications = (vaultData.feature_snapshot || {}).notifications || [];
  const unread = notifications.filter(row => !row.is_read).length;
  count.textContent = String(unread);
  count.hidden = unread <= 0;
}

function renderOfflineDashboard() {
  try { updateDubaiClock(); buildOfflineCornerMenu(permission, config()); } catch(e) {}

  if (!vaultData) return;
  renderOfflineQuickActions();
  renderOfflineRecentlyParked();
  updateOfflineBell();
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
  renderOfflineVehicleRecords();
  const panel = $("offlineStaffReport");
  panel.hidden = !canReport;
  const rows = $("offlineStaffRows");
  rows.replaceChildren();
  if (!canReport) return;
  const staff = new Map();
  const ensure = (id, name, focal) => {
    const key = String(id || name || "Unknown");
    if (!staff.has(key)) staff.set(key, {name: name || "Unknown", focal_id: focal || "-", received: 0, delivered: 0, pending: 0});
    const item = staff.get(key);
    if (name && item.name === "Unknown") item.name = name;
    if (focal && item.focal_id === "-") item.focal_id = focal;
    return item;
  };
  // Every staff member from the snapshot, including zero-activity rows,
  // exactly like the online Staff-wise Vehicle Report.
  (config().staff || []).forEach(member => ensure(member.id, member.name, member.focal_id));
  vehicles.forEach(v => {
    if (v.received_staff_id || v.received_staff_name) {
      const item = ensure(v.received_staff_id, v.received_staff_name, v.received_staff_focal_id);
      item.received += 1;
      if (!v.delivery_time || v.offline_delivery_pending) item.pending += 1;
    }
    if (v.delivery_operator_staff_id || v.delivery_operator_staff_name) {
      ensure(v.delivery_operator_staff_id, v.delivery_operator_staff_name, v.delivery_operator_focal_id).delivered += 1;
    }
  });
  const table = document.createElement("table");
  const thead = document.createElement("thead");
  const head = document.createElement("tr");
  ["Staff Name", "Focal ID", "Rec.", "Del.", "Pend."].forEach(label => {
    const th = document.createElement("th"); th.textContent = label; head.appendChild(th);
  });
  thead.appendChild(head); table.appendChild(thead);
  const tbody = document.createElement("tbody");
  [...staff.values()].sort((a,b) => a.name.localeCompare(b.name)).forEach(item => {
    const tr = document.createElement("tr");
    [item.name, item.focal_id, item.received, item.delivered, item.pending].forEach(value => {
      const td = document.createElement("td"); td.textContent = String(value); tr.appendChild(td);
    });
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  rows.appendChild(table);
}


// Vehicle Records at the dashboard bottom, same columns/fields/status
// pills as the online dashboard table, from the cached snapshot.
// Online-only actions (edit/archive) are disabled and marked, never faked.
const IPS_VEHICLE_RECORD_ROLES = ["admin", "GM", "IPS Area Manager", "Security Staff", "Valet Staff"];
function renderOfflineVehicleRecords(filtered) {
  const section = $("offlineVehicleRecords");
  const host = $("offlineVehicleRecordRows");
  if (!section || !host || !vaultData) return;
  const role = config().role || "";
  const allowed = IPS_VEHICLE_RECORD_ROLES.includes(role);
  section.hidden = !allowed;
  if (!allowed) { host.replaceChildren(); return; }
  const all = Array.isArray(filtered) ? filtered : (vaultData.vehicles || []);
  const note = $("offlineVehicleRecordsNote");
  const CAP = 100;
  const list = all.slice(0, CAP);
  if (note) {
    note.hidden = all.length <= CAP;
    note.textContent = all.length > CAP
      ? "Showing latest " + CAP + " of " + all.length + " saved vehicle records. Use Vehicle Search from the menu to narrow the list."
      : "";
  }
  host.replaceChildren();
  if (!list.length) {
    const empty = document.createElement("p");
    empty.className = "ips-vehicle-records-empty";
    empty.textContent = Array.isArray(filtered)
      ? "No matching vehicle records in the saved offline snapshot."
      : "No vehicle records saved on this device yet. Download / Refresh Data while online.";
    host.append(empty);
    return;
  }
  const headers = ["Ticket", "Vehicle", "Received", "Received By", "Delivery",
    "Vehicle Collected By", "Actual Delivered By", "Status", "Payment Status", "Action"];
  const table = document.createElement("table");
  table.className = "ips-records-one-row";
  const thead = document.createElement("thead");
  const head = document.createElement("tr");
  headers.forEach(label => {
    const th = document.createElement("th"); th.textContent = label; head.append(th);
  });
  thead.append(head); table.append(thead);
  const tbody = document.createElement("tbody");
  const dash = value => (value === null || value === undefined || value === "") ? "-" : String(value);
  const time16 = value => value ? String(value).replace("T", " ").slice(0, 16) : null;
  const lines = (td, values) => values.forEach((value, index) => {
    if (index) td.append(document.createElement("br"));
    td.append(document.createTextNode(value));
  });
  const boldLine = (td, label, value) => {
    td.append(document.createElement("br"));
    const b = document.createElement("b"); b.textContent = label; td.append(b);
    td.append(document.createTextNode(" " + value));
  };
  list.forEach(v => {
    const tr = document.createElement("tr");
    const delivered = !!v.delivery_time && !v.offline_delivery_pending;
    // Ticket
    let td = document.createElement("td");
    td.textContent = v.received_ticket_type === "without_ticket"
      ? "WITHOUT TICKET" : dash(v.ticket_number);
    tr.append(td);
    // Vehicle column shows ONLY the plate number (Aamir v28); tapping
    // it opens the details dropdown with every other vehicle detail.
    const vehicleTd = document.createElement("td");
    tr.append(vehicleTd);
    const detailRow = document.createElement("tr");
    detailRow.className = "ips-record-detail-row";
    detailRow.hidden = true;
    const detailCell = document.createElement("td");
    detailCell.colSpan = headers.length;
    const detailGrid = document.createElement("div");
    detailGrid.className = "ips-record-details";
    const contact = v.guest_contact_number
      ? String(v.guest_contact_country_code || "") + String(v.guest_contact_number) : "-";
    const detailFields = [
      ["Vehicle", (((v.car_type || "") + " " + (v.vehicle_model || "")).trim()
        || "-") + " / " + dash(v.color)],
      ["Plate Code", dash(v.plate_code)],
      ["Emirate", dash(v.emirate)],
      ["Guest", dash(v.guest_name)],
      ["Room", dash(v.room_number)],
      ["Contact", dash(v.guest_contact_country) + " " + contact],
      ["Key", dash(v.key_status)],
      ["Issue", v.vehicle_issue || "None"],
      ["Mulkiya", dash(v.mulkiya_number) + " · Expiry: " + dash(v.mulkiya_expiry_date)],
      ["Parking", dash(v.parking_location)]
    ];
    if (role === "admin" || role === "GM") {
      detailFields.push(["Guest Status", dash(v.guest_status)]);
    }
    if (v.delivery_reason && v.delivery_reason !== "normal_ticket") {
      const identityLabels = {emirates_id: "Emirates ID", passport: "Passport",
        driving_licence: "Driving Licence", mobile: "Mobile Number"};
      detailFields.push(
        ["Delivery Type", v.delivery_reason === "missing_ticket"
          ? "Missing / Forgot Ticket" : "Without Ticket"],
        ["Verification", identityLabels[v.delivery_identity_type] || "-"],
        ["Number", v.delivery_identity_masked || "-"],
        ["Remarks", dash(v.delivery_remarks)]);
    }
    detailFields.forEach(([label, value]) => {
      const span = document.createElement("span");
      const b = document.createElement("b"); b.textContent = label + ": ";
      span.append(b); span.append(document.createTextNode(value));
      detailGrid.append(span);
    });
    detailCell.append(detailGrid);
    detailRow.append(detailCell);
    // Action dropdown expand row (same dropdown style as details).
    const actionRow = document.createElement("tr");
    actionRow.className = "ips-record-action-row";
    actionRow.hidden = true;
    const actionCell = document.createElement("td");
    actionCell.colSpan = headers.length;
    const detailActions = document.createElement("div");
    detailActions.className = "ips-record-detail-actions";
    actionCell.append(detailActions);
    actionRow.append(actionCell);
    const makeToggle = (label, targetRow, className) => {
      const button = document.createElement("button");
      button.type = "button"; button.className = className;
      button.textContent = label + " \u25BE";
      button.setAttribute("aria-expanded", "false");
      button.addEventListener("click", () => {
        targetRow.hidden = !targetRow.hidden;
        button.setAttribute("aria-expanded", targetRow.hidden ? "false" : "true");
        button.textContent = label + (targetRow.hidden ? " \u25BE" : " \u25B4");
      });
      return button;
    };
    const plateLabel = v.plate_number ? String(v.plate_number) : "-";
    const toggle = makeToggle(plateLabel, detailRow, "ips-details-toggle");
    toggle.setAttribute("aria-label", "Vehicle details for plate " + plateLabel);
    vehicleTd.append(toggle);
    // Received / Received By / Delivery / Collected By / Actual Delivered By
    td = document.createElement("td"); td.textContent = time16(v.received_time) || "-"; tr.append(td);
    td = document.createElement("td");
    td.textContent = [v.received_staff_name, v.received_focal_id]
      .filter(Boolean).join(" ") || "-";
    tr.append(td);
    td = document.createElement("td");
    td.textContent = v.offline_delivery_pending
      ? (time16(v.offline_delivery_time) || "Pending sync")
      : (time16(v.delivery_time) || "Pending");
    tr.append(td);
    td = document.createElement("td"); td.textContent = dash(v.delivery_staff_name); tr.append(td);
    td = document.createElement("td"); td.textContent = dash(v.delivery_operator_staff_name); tr.append(td);
    // Status pill + warnings, like online
    td = document.createElement("td");
    const pill = document.createElement("span");
    pill.className = "ips-status " + (delivered ? "ips-status-delivered" : "ips-status-pending");
    pill.textContent = delivered ? "Delivered" : "Pending";
    td.append(pill);
    if (v.offline_delivery_pending) {
      td.append(document.createTextNode(" "));
      const pending = document.createElement("b");
      pending.textContent = "DELIVERY PENDING SYNC"; td.append(pending);
    }
    if (v.guest_checkout_id && !delivered) {
      td.append(document.createTextNode(" "));
      const warning = document.createElement("b");
      warning.style.color = "#b45309";
      warning.textContent = "VEHICLE PENDING - GUEST CHECKED OUT"; td.append(warning);
    }
    tr.append(td);
    // Payment Status
    td = document.createElement("td");
    const strong = document.createElement("strong");
    strong.textContent = String(v.payment_status || "unpaid")
      .replace(/_/g, " ").replace(/\b\w/g, ch => ch.toUpperCase());
    td.append(strong); tr.append(td);
    // Action: dropdown only in the row; actions live in the expand row.
    td = document.createElement("td");
    td.append(makeToggle("Action", actionRow, "ips-action-toggle"));
    const actionButton = (label, handler, hostEl) => {
      const button = document.createElement("button");
      button.type = "button"; button.className = "ips-record-action";
      button.textContent = label;
      button.addEventListener("click", handler);
      (hostEl || td).append(button);
      return button;
    };
    const onlineOnlyButton = label => {
      const button = actionButton(label, () => {}, detailActions);
      button.disabled = true;
      button.classList.add("ips-record-online-only");
      button.setAttribute("aria-disabled", "true");
      button.title = "Available when online";
      const tag = document.createElement("span");
      tag.className = "ips-record-online-only-tag"; tag.textContent = " online";
      button.append(tag);
    };
    const showDetail = renderer => {
      const detail = $("offlineVehicleRecordDetail");
      if (!detail) return;
      renderer(detail);
      detail.scrollIntoView({block: "start"});
    };
    if (permission("view_all_vehicles")) {
      actionButton("Vehicle History", () =>
        showDetail(hostEl => renderCachedVehicleHistory(v, hostEl)), detailActions);
    }
    if (permission("view_condition_reports")) {
      actionButton("Vehicle Conditions / Damage Reports", () =>
        showDetail(hostEl => renderCachedVehicleCondition(v, hostEl)), detailActions);
    }
    if (!delivered && !v.offline_delivery_pending && permission("operate")) {
      const deliver = actionButton("Deliver Vehicle", () => {
        $("delivery_vehicle_id").value = v.id;
        loadGuestValuablesDelivery(v.id);
        $("selectedVehicle").textContent =
          "Selected: " + (v.ticket_number || "-") + " / " + (v.plate_number || "-");
        const target = $("deliverySection");
        if (window.IPSOfflineShell && window.IPSOfflineShell.activateFor && target) {
          window.IPSOfflineShell.activateFor(target);
        }
        if (target) target.scrollIntoView({block: "start"});
      }, detailActions);
      deliver.className = "ips-deliver-action";
    } else if (delivered) {
      const start = Date.parse(v.received_time || "");
      const end = Date.parse(v.delivery_time || "");
      const hours = (Number.isFinite(start) && Number.isFinite(end))
        ? Math.round(((end - start) / 3600000) * 100) / 100 : "N/A";
      const span = document.createElement("span");
      span.textContent = hours + " hours"; detailActions.append(span);
    }
    if (permission("edit_vehicle_records") ||
        permission("edit_other_staff_guest_payment_details")) {
      onlineOnlyButton("Edit / Payment");
    }
    if (permission("archive_vehicle_records") && role !== "Valet Staff") {
      onlineOnlyButton("Archive Vehicle");
    }
    if (permission("archive_payments") && role !== "Valet Staff" &&
        !v.payment_archived &&
        (v.payment_amount !== null && v.payment_amount !== undefined ||
         v.payment_method || v.payment_reference)) {
      onlineOnlyButton("Archive Payment");
    }
    tr.append(td);
    [...tr.children].forEach((cell,index)=>{cell.dataset.label=headers[index] || "";});
    tr.className = "ips-record-row";
    tbody.append(tr);
    tbody.append(detailRow);
    tbody.append(actionRow);
  });
  table.append(tbody);
  host.append(table);
}

function renderCachedVehicleCondition(vehicle, host) {
  host.replaceChildren();
  const heading = document.createElement("strong");
  heading.textContent = "Vehicle Condition / Damage Reports — " +
    (vehicle.ticket_number || "WITHOUT TICKET");
  host.append(heading);
  const reports = (vehicle.offline_details || {}).condition_reports || [];
  if (!reports.length) {
    const empty = document.createElement("p");
    empty.textContent = "No cached condition reports.";
    host.append(empty);
    return;
  }
  reports.forEach(report => {
    const row = document.createElement("p");
    row.textContent = [report.report_stage, report.condition_label, report.remarks,
      report.created_by, report.created_at].filter(Boolean).join(" — ");
    host.append(row);
    if (Array.isArray(report.damage_marks) && report.damage_marks.length) {
      renderConditionDamageDiagram(report, host);
    }
  });
}

function showVaultStatus() {
  if ($("paymentUpdateSection")) {
    $("paymentUpdateSection").hidden = !permission("edit_payments");
    if (vaultData && permission("edit_payments")) renderPaymentChoices();
  }
  $("account").textContent=currentUsername;
  if ($("ipsWelcomeRole")) $("ipsWelcomeRole").textContent="ROLE: "+displayRole(config().role);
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
  ipsRecoverStaleSyncing();
  const queue=vaultData.queue || [];
  if(queue.length) ipsStorePendingNotice(); else ipsClearPendingNotice();
  updateConnection();
  const summary=queueStatusSummary();
  $("queueCount").textContent="Pending operations: "+summary.total+
    " (Waiting: "+summary.counts.Waiting+", Syncing: "+summary.counts.Syncing+
    ", Retry: "+summary.counts.Retry+", Conflict: "+summary.counts.Conflict+")";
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

    const detail=[item.data && item.data.plate_number ? "Plate: "+item.data.plate_number : "",
      item.data && item.data.ticket_number ? "Ticket: "+item.data.ticket_number : "",
      item.data && item.data.emirate ? item.data.emirate : ""].filter(Boolean).join(" — ");
    if(detail) {
      const detailEl=document.createElement("p");
      detailEl.textContent=detail;
      div.appendChild(detailEl);
    }
    const lastError=item.error || item.last_error;
    if(lastError) {
      const error=document.createElement("p");
      error.className="offline-queue-error";
      error.textContent="Reason it could not sync: "+String(lastError);
      div.appendChild(error);
    }

    if(item.status === "Conflict") {
      const guidance=document.createElement("p");
      guidance.textContent="IPS rejected this item, so automatic retry has stopped for it. Fix the details below and retry, or delete this pending item.";
      div.appendChild(guidance);
    }
    const actions=document.createElement("div");
    actions.className="grid";
    if(item.operation_type === "vehicle_observation_create" ||
       item.operation_type === "parking_observation_create" || item.operation_type === "receiving") {
      const edit=document.createElement("button");
      edit.type="button";
      edit.className="secondary";
      edit.textContent=item.operation_type==="receiving"?"Edit Ticket / Plate":"Edit Plate / Ticket";
      edit.addEventListener("click",()=>editPendingObservation(item.operation_id));
      actions.appendChild(edit);
    }
    if(item.status === "Conflict" || lastError) {
      const retry=document.createElement("button");
      retry.type="button";
      retry.className="secondary";
      retry.textContent="Retry Sync";
      retry.addEventListener("click",()=>retryConflictedOperation(item.operation_id));
      actions.appendChild(retry);
    }
    const del=document.createElement("button");
    del.type="button";
    del.className="danger";
    del.textContent="Delete Pending Item";
    if(item.status==="Syncing"){del.disabled=true;actions.querySelectorAll("button").forEach(b=>b.disabled=true);}
    del.addEventListener("click",()=>deletePendingOperation(item.operation_id));
    actions.appendChild(del);
    div.appendChild(actions);
    $("queueList").appendChild(div);
  });
}

async function retryConflictedOperation(operationId) {
  ipsRecoverStaleSyncing();
  const item=(vaultData.queue || []).find(row=>row.operation_id===operationId);
  if(!item || (item.status!=="Conflict" && !item.error && !item.last_error)) return;
  if(item.status==="Syncing") return;
  const confirmed=window.confirm(item.status==="Conflict"
    ? "IPS rejected this operation. First correct the reported issue or confirm that the saved details are still valid. Retry the same saved details?"
    : "Sync did not finish. Retry now? IPS will check if it already saved, so it will not duplicate.");
  if(!confirmed) return;
  if(item.status==="Conflict"){
    item.previous_operation_ids=[...(item.previous_operation_ids || []),item.operation_id].slice(-10);
    item.operation_id=uid();
  }
  item.status="Waiting";
  delete item.error;
  delete item.last_error;
  await encryptAndSave();
  showQueue();
  if(navigator.onLine) await syncQueue(true);
  else showMessage("Saved for retry. It will sync when internet returns.");
}

async function editPendingObservation(operationId) {
  const item=(vaultData.queue || []).find(row=>row.operation_id===operationId);
  if(!item) return;
  const plate=window.prompt("Correct vehicle plate number:", String(item.data.plate_number || ""));
  if(plate === null) return;
  if(!plate.trim()) { showMessage("Vehicle plate number is required."); return; }
  let ticket=item.data.ticket_number || "";
  if(item.operation_type === "vehicle_observation_create" || item.operation_type === "receiving") {
    const entered=window.prompt("IPS ticket number:", String(ticket));
    if(entered === null) return;
    ticket=entered.trim();
  }
  item.data.plate_number=plate.trim();
  if(item.operation_type === "vehicle_observation_create" || item.operation_type === "receiving") item.data.ticket_number=ticket;
  // Changed payload must use a new operation ID: the server stored the old
  // conflict against the old ID + payload fingerprint.
  item.previous_operation_ids=[...(item.previous_operation_ids || []),item.operation_id].slice(-10);
  item.operation_id=uid();
  item.status="Waiting";
  delete item.error;
  delete item.last_error;
  const snapshot=vaultData.feature_snapshot || {};
  [...(snapshot.pending_vehicle_observations || []),
   ...(snapshot.manual_parking_observations || [])].forEach(row=>{
    if(String(row.id)===String(item.local_observation_id) ||
       String(row.local_observation_id || "")===String(item.local_observation_id)) {
      row.plate_number=item.data.plate_number;
      if(item.operation_type === "vehicle_observation_create") row.ticket_number=ticket;
    }
  });
  await encryptAndSave();
  showQueue();
  renderFeatureSnapshot();
  if(navigator.onLine) await syncQueue(true);
  else showMessage("Plate corrected and saved. It will sync when internet returns.");
}

async function deletePendingOperation(operationId) {
  ipsRecoverStaleSyncing();
  const item=(vaultData.queue || []).find(row=>row.operation_id===operationId);
  if(!item || item.status==="Syncing") return;
  const label=String(item.operation_type || "operation").replace(/_/g," ");
  if(!window.confirm("Delete this pending "+label+" item? It will NOT be sent to IPS. This cannot be undone.")) return;
  vaultData.queue=(vaultData.queue || []).filter(row=>row.operation_id!==operationId);
  const snapshot=vaultData.feature_snapshot || {};
  if(item.operation_type === "vehicle_observation_create") {
    snapshot.pending_vehicle_observations=(snapshot.pending_vehicle_observations || [])
      .filter(row=>String(row.local_observation_id || row.id)!==String(item.local_observation_id));
  }
  if(item.operation_type === "parking_observation_create") {
    snapshot.manual_parking_observations=(snapshot.manual_parking_observations || [])
      .filter(row=>String(row.id)!==String(item.local_observation_id));
  }
  if(item.operation_type === "short_time_waiting_create") {
    snapshot.short_time_waiting=(snapshot.short_time_waiting || [])
      .filter(row=>String(row.id)!==String(item.local_waiting_id));
  }
  if(item.operation_type === "receiving" && item.local_vehicle_id) {
    vaultData.vehicles=(vaultData.vehicles || []).filter(v=>String(v.id)!==String(item.local_vehicle_id));
    vaultData.queue=vaultData.queue.filter(row=>!(row.operation_type==="delivery" &&
      String(row.data.vehicle_id)===String(item.local_vehicle_id)));
  }
  if(item.operation_type === "delivery") {
    const vehicle=(vaultData.vehicles || []).find(v=>String(v.id)===String(item.data.vehicle_id));
    if(vehicle) { vehicle.offline_delivery_pending=false; delete vehicle.offline_delivery_time; }
  }
  if(item.operation_type === "guest_checkout") {
    (vaultData.vehicles || []).forEach(v=>{ if((item.data.room_number&&String(v.room_number)===String(item.data.room_number))||(item.data.guest_name&&String(v.guest_name||"").toLowerCase()===String(item.data.guest_name).toLowerCase())) v.offline_checkout_pending=false; });
  }
  await encryptAndSave();
  showQueue();
  renderFeatureSnapshot();
  searchVehicles();
  showMessage("Pending item deleted from this phone. Nothing was sent to IPS.");
}

function printCachedVehicleTicket(vehicle) {
  if (!permission("view_vehicle_records")) {
    showMessage("You do not have permission to print vehicle records.");
    return;
  }
  const popup = window.open("", "_blank");
  if (!popup) {
    showMessage("Allow pop-ups to print the cached vehicle ticket.");
    return;
  }
  const esc = value => String(value == null || value === "" ? "-" : value)
    .replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;")
    .replace(/\"/g,"&quot;").replace(/'/g,"&#39;");
  const details = vehicle.offline_details || {};
  const reports = Array.isArray(details.condition_reports) ? details.condition_reports : [];
  const receiving = [...reports].reverse().find(r => r.report_stage === "receiving");
  const delivery = [...reports].reverse().find(r => r.report_stage === "delivery");
  const field = (label,value) => `<div class="field"><b>${esc(label)}:</b> ${esc(value)}</div>`;
  const reportText = report => report
    ? [report.condition_label,report.remarks,report.created_by,report.created_at].filter(Boolean).map(esc).join(" — ")
    : "Not recorded in cached snapshot";
  const sheet = `<section class="sheet"><header><div><b>INTEGRATED PARKING SERVICES</b><small>VEHICLE TRACKING SYSTEM · VALET TICKET</small></div><strong>${esc(vehicle.ticket_number || "WITHOUT TICKET")}</strong></header><div class="fields">${[
    field("Plate",[vehicle.plate_number,vehicle.plate_code].filter(Boolean).join(" ")),
    field("Emirate",vehicle.emirate),field("Vehicle",[vehicle.car_type,vehicle.vehicle_model,vehicle.color].filter(Boolean).join(" ")),
    field("Guest",vehicle.guest_name),field("Room",vehicle.room_number),field("Received",vehicle.received_time),
    field("Received by",vehicle.received_staff_name),field("Parking",vehicle.parking_location),
    field("Key / Issue",[vehicle.key_status,vehicle.vehicle_issue].filter(Boolean).join(" / "))
  ].join("")}</div><div class="sign"><div>Guest Signature</div><div>Valet Staff Signature</div></div><p>Keep this ticket for vehicle collection. Please present it at the valet desk.</p><small>Offline copy from the last saved snapshot. Verify current server status when online.</small></section>`;
  const reverse = `<section class="sheet"><header><div><b>IPS · VEHICLE CONDITION</b><small>TICKET REVERSE — RECEIVING &amp; DELIVERY CHECK</small></div><strong>${esc(vehicle.ticket_number || "WITHOUT TICKET")}</strong></header><div class="fields"><div><b>Receiving Condition</b><p>${reportText(receiving)}</p></div><div><b>Delivery Condition</b><p>${reportText(delivery)}</p></div></div><div class="sign"><div>Receiving Inspection / Staff</div><div>Delivery Inspection / Staff</div></div><small>Condition details are limited to reports included in the cached snapshot.</small></section>`;
  popup.document.open();
  popup.document.write(`<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>IPS Valet Ticket</title><style>body{font-family:Arial,sans-serif;color:#172b40;margin:0}.sheet{max-width:760px;margin:18px auto;padding:22px;border:1px solid #9aaaba;min-height:440px;box-sizing:border-box;page-break-after:always}header{display:flex;justify-content:space-between;border-bottom:3px solid #173e5c;padding-bottom:12px;gap:12px}header b{font-size:20px;color:#173e5c}header strong{font-size:24px}.fields{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:20px}.field{border-bottom:1px solid #9aaaba;padding:8px 2px;min-height:30px}.sign{display:grid;grid-template-columns:1fr 1fr;gap:35px;margin-top:45px}.sign div{border-top:1px solid #445;padding-top:7px;margin-top:28px}small{display:block;color:#526779;font-size:12px;margin-top:10px}.print{position:fixed;right:16px;top:16px;padding:11px 18px;background:#173e5c;color:white;border:0;border-radius:8px}@media print{.print{display:none}.sheet{margin:0 auto;border:0;min-height:100vh}}@media(max-width:520px){.sheet{padding:12px}.fields{grid-template-columns:1fr}}</style></head><body><button class="print" onclick="window.print()">Print Ticket (Front &amp; Back)</button>${sheet}${reverse}</body></html>`);
  popup.document.close();
}

function renderVehicles(list) {
  const container=$("searchResults");
  container.innerHTML="";
  if(!list.length) { container.textContent="No saved vehicles on this device yet. Download / Refresh Data while online."; return; }
  list.forEach(vehicle=>{
    const div=document.createElement("div"); div.className="vehicle";
    const heading=document.createElement("strong");
    heading.textContent="Ticket: "+(vehicle.ticket_number || "-")+" | Plate: "+(vehicle.plate_number || "-");
    div.appendChild(heading);
    const details=document.createElement("p");
    const status=vehicle.delivery_time ? "Delivered" : vehicle.offline_delivery_pending ? "Delivery Sync Pending" : "Pending";
    details.textContent="Plate: "+[vehicle.plate_code,vehicle.plate_number].filter(Boolean).join(" ")+" | Emirate: "+(vehicle.emirate || "-")+" | Car: "+(vehicle.car_type || vehicle.vehicle_model || "-")+" | Guest: "+(vehicle.guest_name || "-")+" | Room: "+(vehicle.room_number || "-")+" | Status: "+status;
    div.appendChild(details);
    const operational = document.createElement("p");
    operational.textContent = [
      vehicle.received_time ? "Received: " + vehicle.received_time : "",
      vehicle.received_staff_name ? "Received by: " + vehicle.received_staff_name : "",
      vehicle.delivery_time ? "Delivered: " + vehicle.delivery_time : "",
      vehicle.delivery_staff_name ? "Delivered by: " + vehicle.delivery_staff_name : "",
      vehicle.parking_location ? "Parking: " + vehicle.parking_location : ""
    ].filter(Boolean).join(" — ");
    div.appendChild(operational);
    if (permission("view_vehicle_records")) {
      const printButton=document.createElement("button");
      printButton.type="button";
      printButton.textContent="Print Ticket";
      printButton.addEventListener("click",()=>printCachedVehicleTicket(vehicle));
      div.appendChild(printButton);
    }
    if(!vehicle.delivery_time && !vehicle.offline_delivery_pending) {
      const button=document.createElement("button"); button.textContent="Select for Delivery";
      button.addEventListener("click",()=>{
        $("delivery_vehicle_id").value=vehicle.id; loadGuestValuablesDelivery(vehicle.id);
        $("selectedVehicle").textContent="Selected: "+(vehicle.ticket_number || "-")+" / "+(vehicle.plate_number || "-");
        const deliveryTarget=$("deliverySection");
        if(window.IPSOfflineShell && window.IPSOfflineShell.activateFor && deliveryTarget) {
          window.IPSOfflineShell.activateFor(deliveryTarget);
        }
        if(deliveryTarget) deliveryTarget.scrollIntoView({block:"start"});
      }); div.appendChild(button);
    }
    if (permission("view_condition_reports") || permission("guest_valuables")) {
      const toggle=document.createElement("button"); toggle.type="button"; toggle.className="secondary";
      toggle.textContent="View Condition & Valuables";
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
            if(Array.isArray(report.damage_marks) && report.damage_marks.length) renderConditionDamageDiagram(report,panel);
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
      historyButton.textContent="View Vehicle History";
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
  const rawQuery = $("searchInput").value.trim();
  const query = normalizedSearchValue(rawQuery);
  const mode = $("searchMode")?.value || "all";
  const vehicles = vaultData.vehicles || [];
  const matches = vehicles.filter(vehicle => {
    if (!query) return true;
    const plateFields = [vehicle.plate_number, vehicle.plate_code,
      String(vehicle.plate_code || "") + String(vehicle.plate_number || "")];
    const ticketFields = [vehicle.ticket_number];
    const nameFields = [vehicle.guest_name];
    const roomFields = [vehicle.room_number];
    let fields;
    if (mode === "plate") fields = plateFields;
    else if (mode === "barcode") fields = ticketFields;
    else if (mode === "name") fields = nameFields;
    else if (mode === "room") fields = roomFields;
    else fields = [...plateFields, ...ticketFields, ...nameFields, ...roomFields,
      vehicle.car_type, vehicle.vehicle_model, vehicle.color, vehicle.emirate,
      vehicle.emirate_arabic, vehicle.parking_location];
    return fields.some(value => normalizedSearchValue(value).includes(query));
  });
  const visible = rawQuery ? matches : matches.slice(0, 30);
  renderVehicles(visible);
  renderOfflineVehicleRecords(rawQuery ? matches : null);
  if (rawQuery && !matches.length) {
    showMessage("No matching vehicle in the saved offline snapshot. Refresh vehicle data while online.");
  } else if (rawQuery) {
    showMessage(matches.length + " saved vehicle record(s) found.");
  }
  if (!rawQuery && matches.length > visible.length) {
    const note = document.createElement("p");
    note.textContent = "Showing the latest " + visible.length + " of " + matches.length + " saved vehicles. Enter a search value to narrow the results.";
    $("searchResults").append(note);
  }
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
  const backScanner=$("backToScannerButton"); if(backScanner) backScanner.hidden=false;
  if(window.IPSOfflineShell&&window.IPSOfflineShell.activateFor)window.IPSOfflineShell.activateFor($("searchSection"));
  if(!matches.length) showMessage("No matching vehicle in the saved offline snapshot. Refresh vehicle data while online.");
  else showMessage(matches.length+" saved vehicle record(s) found.");
}

function renderConditionDamageDiagram(report, host) {
  if (!report || !host) return;
  const marks = Array.isArray(report.damage_marks) ? report.damage_marks.slice(0,100) : [];
  const svgNS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(svgNS,"svg");
  svg.setAttribute("viewBox","0 0 600 300");
  svg.setAttribute("role","img");
  svg.setAttribute("aria-label",(report.report_stage || "Vehicle")+" condition damage diagram");
  svg.setAttribute("width","100%");
  svg.setAttribute("height","auto");
  svg.style.maxWidth="420px";
  svg.style.display="block";
  svg.style.margin="8px 0";
  const body=document.createElementNS(svgNS,"rect");
  body.setAttribute("x","185"); body.setAttribute("y","12");
  body.setAttribute("width","230"); body.setAttribute("height","276");
  body.setAttribute("rx","78"); body.setAttribute("fill","#dbe5ed");
  body.setAttribute("stroke","#30485d"); body.setAttribute("stroke-width","5");
  svg.append(body);
  [[210,65,180,70],[210,165,180,65]].forEach(([x,y,w,h])=>{
    const part=document.createElementNS(svgNS,"rect");
    part.setAttribute("x",String(x)); part.setAttribute("y",String(y));
    part.setAttribute("width",String(w)); part.setAttribute("height",String(h));
    part.setAttribute("rx","20"); part.setAttribute("fill","#9eb5c8");
    part.setAttribute("stroke","#30485d"); part.setAttribute("stroke-width","3");
    svg.append(part);
  });
  const allowed={red:"#d21f3c",blue:"#28669b",green:"#1d9b63"};
  marks.forEach(mark=>{
    if(!mark || typeof mark!=="object") return;
    const x=Number(mark.x), y=Number(mark.y);
    if(!Number.isFinite(x)||!Number.isFinite(y)||x<0||x>600||y<0||y>300) return;
    const circle=document.createElementNS(svgNS,"circle");
    circle.setAttribute("cx",String(x)); circle.setAttribute("cy",String(y));
    circle.setAttribute("r","9"); circle.setAttribute("fill",allowed[String(mark.color||"").toLowerCase()]||"#d21f3c");
    circle.setAttribute("stroke","white"); circle.setAttribute("stroke-width","2");
    svg.append(circle);
  });
  host.append(svg);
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
      if(Array.isArray(report.damage_marks) && report.damage_marks.length) renderConditionDamageDiagram(report,host);
    });
    if(!reports.length) { const empty=document.createElement("p"); empty.textContent="No cached condition reports."; host.append(empty); }
  }
}

function reportVehiclesForDate(date) {
  return (vaultData.vehicles || []).filter(v=>String(v.received_time||"").slice(0,10)===date);
}

function reportRowsForPeriod(period, date, month) {
  const vehicles = Array.isArray(vaultData?.vehicles) ? vaultData.vehicles : [];
  if (period === "monthly") {
    return vehicles.filter(v =>
      String(v.received_time||"").slice(0,7)===month ||
      String(v.delivery_time||"").slice(0,7)===month
    );
  }
  return vehicles.filter(v =>
    String(v.received_time||"").slice(0,10)===date ||
    String(v.delivery_time||"").slice(0,10)===date
  );
}

function reportMetrics(date, month) {
  const vehicles = Array.isArray(vaultData?.vehicles) ? vaultData.vehicles : [];
  const received = vehicles.filter(v=>String(v.received_time||"").slice(0,10)===date).length;
  const delivered = vehicles.filter(v=>String(v.delivery_time||"").slice(0,10)===date).length;
  const pending = vehicles.filter(v=>{
    const receivedDate=String(v.received_time||"").slice(0,10);
    const deliveredDate=String(v.delivery_time||"").slice(0,10);
    return receivedDate && receivedDate<=date && (!deliveredDate || deliveredDate>date);
  }).length;
  const monthReceived=vehicles.filter(v=>String(v.received_time||"").slice(0,7)===month).length;
  const monthDelivered=vehicles.filter(v=>String(v.delivery_time||"").slice(0,7)===month).length;
  const monthPending=vehicles.filter(v=>String(v.received_time||"").slice(0,7)===month && !v.delivery_time).length;
  return {received, delivered, pending, monthReceived, monthDelivered, monthPending};
}

function renderPhase6Reports() {
  const host=$("offlineReportResults");
  if(!host || !vaultData || !(permission("view_reports")||(permission("view_staff_reports")&&permission("view_all_vehicles")))) return;
  host.replaceChildren();
  if(!permission("view_all_vehicles")) {
    const note=document.createElement("p");
    note.className="ips-report-freshness";
    note.textContent="Your account's server report is scoped to records not included in the current offline vehicle cache. Downloading a broader dataset is not permitted.";
    host.append(note);
    return;
  }
  const date=$("offlineReportDate").value || localDateTime().slice(0,10);
  const month=$("offlineReportMonth").value || date.slice(0,7);
  const m=reportMetrics(date,month);
  // Same stat cards as the online Daily & Monthly Vehicle Reports page
  // (Received / Delivered / Pending), daily card then monthly card --
  // never the old plain-text snapshot paragraph.
  const statCard=(title, received, delivered, pending)=>{
    const card=document.createElement("div");
    card.className="ips-report-card";
    const heading=document.createElement("h4");
    heading.textContent=title;
    card.append(heading);
    const stats=document.createElement("div");
    stats.className="ips-report-stats";
    [["Received",received],["Delivered",delivered],["Pending",pending]]
    .forEach(([label,value])=>{
      const stat=document.createElement("div");
      stat.className="ips-report-stat";
      stat.append(document.createTextNode(label));
      const b=document.createElement("b");
      b.textContent=String(value);
      stat.append(b);
      stats.append(stat);
    });
    card.append(stats);
    return card;
  };
  host.append(statCard("Daily Report — "+date, m.received, m.delivered, m.pending));
  host.append(statCard("Monthly Report — "+month, m.monthReceived, m.monthDelivered, m.monthPending));
  const freshness=document.createElement("p");
  freshness.className="ips-report-freshness";
  freshness.textContent="OFFLINE SNAPSHOT — Last downloaded: "+(vaultData.last_vehicle_update||"Unknown")+
    ". Cached vehicle records: "+(vaultData.vehicles||[]).length+
    ". Totals may differ from the live server if records changed after this snapshot.";
  host.append(freshness);
  const detailCard=document.createElement("div");
  detailCard.className="ips-report-card";
  const detailTitle=document.createElement("h4");
  detailTitle.textContent="Monthly Vehicle Details — "+month;
  detailCard.append(detailTitle);
  const rows=reportRowsForPeriod("monthly",date,month);
  const wrap=document.createElement("div");
  wrap.className="ips-report-tablewrap";
  const table=document.createElement("table");
  const headers=["Ticket","Plate","Received","Received By","Delivered","Delivered By","Status"];
  const thead=document.createElement("thead"), headRow=document.createElement("tr");
  headers.forEach(label=>{const th=document.createElement("th");th.textContent=label;headRow.append(th);});
  thead.append(headRow); table.append(thead);
  const tbody=document.createElement("tbody");
  rows.slice(0,500).forEach(v=>{
    const tr=document.createElement("tr");
    const values=[v.ticket_number,v.plate_number,v.received_time,v.received_staff_name,
      v.delivery_time,v.delivery_operator_staff_name||v.delivery_staff_name,
      v.delivery_time?"Delivered":"Pending"];
    values.forEach((value,index)=>{
      const td=document.createElement("td");
      td.dataset.label=headers[index];
      if(index===values.length-1){
        const pill=document.createElement("span");
        pill.className="ips-status-pill "+(v.delivery_time?"ips-status-delivered":"ips-status-pending");
        pill.textContent=value;
        td.append(pill);
      } else {
        td.textContent=String(value??"-");
      }
      tr.append(td);
    });
    tbody.append(tr);
  });
  if(!rows.length){const tr=document.createElement("tr"),td=document.createElement("td");td.colSpan=headers.length;td.dataset.label="Monthly Vehicle Details";td.textContent="No cached vehicle records for this month.";tr.append(td);tbody.append(tr);}
  table.append(tbody); wrap.append(table); detailCard.append(wrap);
  const hint=document.createElement("p");
  hint.className="ips-report-scroll-hint";
  hint.textContent="Scroll inside the table card — the page will not overflow.";
  detailCard.append(hint);
  if(rows.length>500){const cap=document.createElement("p");cap.className="ips-report-scroll-hint";cap.textContent="Showing first 500 rows. CSV export includes all matching records in this cached snapshot.";detailCard.append(cap);}
  host.append(detailCard);
}

function csvSafeCell(value) {
  let text=String(value ?? "");
  // Prevent spreadsheet formula execution when a CSV is opened in Excel/Sheets.
  if (/^[\s\u0000-\u001f]*[=+@-]/.test(text)) text="'"+text;
  return '"'+text.replace(/"/g,'""')+'"';
}

function exportOfflineReportCsv(period="daily") {
  if(!permission("view_reports") || !permission("view_all_vehicles")) {
    showMessage("Full offline report export is not available for this account's cached data.");
    return;
  }
  const date=$("offlineReportDate").value || localDateTime().slice(0,10);
  const month=$("offlineReportMonth").value || date.slice(0,7);
  const rows=reportRowsForPeriod(period,date,month);
  const columns=[
    ["Ticket","ticket_number"],["Plate Number","plate_number"],["Plate Code","plate_code"],
    ["Emirate","emirate"],["Car Type","car_type"],["Color","color"],
    ["Received Time","received_time"],["Received By","received_staff_name"],
    ["Delivery Time","delivery_time"],["Vehicle Collected By","delivery_staff_name"],
    ["Actual Delivered By","delivery_operator_staff_name"],["Delivery Reason","delivery_reason"],
    ["Status",null]
  ];
  const csv=[columns.map(c=>csvSafeCell(c[0])).join(","),...rows.map(v=>columns.map(c=>
    csvSafeCell(c[1] ? v[c[1]] : (v.delivery_time?"Delivered":"Pending"))
  ).join(","))].join("\r\n");
  const blob=new Blob(["\ufeff"+csv],{type:"text/csv;charset=utf-8"});
  const url=URL.createObjectURL(blob);
  const link=document.createElement("a");
  link.href=url;
  link.download="IPS_Offline_"+(period==="monthly"?"Monthly_Report_"+month:"Daily_Report_"+date)+".csv";
  document.body.append(link); link.click(); link.remove();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
  showMessage((period==="monthly"?"Monthly":"Daily")+" offline report CSV exported from the saved snapshot.");
}

function escapeReportHtml(value) {
  return String(value ?? "-").replace(/[&<>"']/g, ch => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]));
}

function printOfflineReport() {
  if(!permission("view_reports") || !permission("view_all_vehicles")) {
    showMessage("Full offline report export is not available for this account's cached data.");
    return;
  }
  const date=$("offlineReportDate").value || localDateTime().slice(0,10);
  const month=$("offlineReportMonth").value || date.slice(0,7);
  const m=reportMetrics(date,month);
  const rows=reportRowsForPeriod("monthly",date,month);
  const win=window.open("","_blank");
  if(!win){showMessage("The print window was blocked. Allow pop-ups and try again.");return;}
  const bodyRows=rows.map(v=>{
    const cells=[v.ticket_number,v.plate_number,v.plate_code,v.received_time,v.received_staff_name,
      v.delivery_time,v.delivery_operator_staff_name||v.delivery_staff_name,v.delivery_time?"Delivered":"Pending"];
    return "<tr>"+cells.map(x=>"<td>"+escapeReportHtml(x)+"</td>").join("")+"</tr>";
  }).join("");
  const html="<!doctype html><html><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>IPS Offline Vehicle Report</title><style>body{font:12px Arial,sans-serif;color:#263748;margin:24px;background:#f7f9fc}h1{margin:0;padding:18px 20px;color:#fff;font-size:20px;letter-spacing:.4px;border-radius:14px;border-bottom:4px solid #328342;background:linear-gradient(120deg,#102b46,#173e5c 58%,#28669b)}h2{color:#173e5c;border-left:5px solid #328342;padding:8px 12px;border-radius:8px;background:#f0f6fa}p{line-height:1.5}.stats{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin:12px 0}.stat{padding:12px;text-align:center;border:1px solid #dce6ee;border-radius:12px;background:#fff;color:#173e5c}.stat b{display:block;font-size:24px;margin-top:5px;color:#28669b}.notice{padding:12px 14px;border:1px solid #f0dfb9;border-left:5px solid #b7791f;border-radius:10px;background:#fff8e6;color:#7a5a12}table{width:100%;border-collapse:collapse;margin-top:16px;background:#fff}th,td{border-bottom:1px solid #e5edf3;padding:8px;text-align:left}th{background:linear-gradient(110deg,#102b46,#28669b);color:#fff}tbody tr:nth-child(even){background:#f5f8fb}tr{break-inside:avoid}@media print{body{margin:10mm;background:#fff}.notice{background:#fff}}@page{size:landscape;margin:10mm}</style></head><body>"+
    "<h1>IPS VEHICLE TRACKING SYSTEM — OFFLINE REPORT</h1><h2>Daily Report — "+escapeReportHtml(date)+"</h2><div class=\"stats\"><div class=\"stat\">Received<b>"+m.received+"</b></div><div class=\"stat\">Delivered<b>"+m.delivered+"</b></div><div class=\"stat\">Pending<b>"+m.pending+"</b></div></div>"+
    "<h2>Monthly Report — "+escapeReportHtml(month)+"</h2><div class=\"stats\"><div class=\"stat\">Received<b>"+m.monthReceived+"</b></div><div class=\"stat\">Delivered<b>"+m.monthDelivered+"</b></div><div class=\"stat\">Pending<b>"+m.monthPending+"</b></div></div>"+
    "<p class=\"notice\"><b>OFFLINE SNAPSHOT:</b> Last downloaded "+escapeReportHtml(vaultData.last_vehicle_update||"Unknown")+". Cached records: "+(vaultData.vehicles||[]).length+". This report may be stale and is not a live server report.</p>"+
    "<h2>Monthly vehicle details</h2><table><thead><tr><th>Ticket</th><th>Plate</th><th>Code</th><th>Received</th><th>Received By</th><th>Delivered</th><th>Actual Delivered By</th><th>Status</th></tr></thead><tbody>"+
    (bodyRows||"<tr><td colspan=\"8\">No cached vehicle records for this month.</td></tr>")+"</tbody></table><script>window.onload=()=>window.print();<\/script></body></html>";
  win.document.open();win.document.write(html);win.document.close();
  showMessage("Print-ready offline report opened. Choose Save as PDF in the print dialog.");
}

let offlineBarcodeStream=null;
let offlineBarcodeDetector=null;
let offlineBarcodeFrame=0;

// After a barcode/QR scan (camera, USB/Bluetooth or manual entry) open the
// Vehicle Receiving form with the scanned ticket filled in, like the online
// scanner's ADD NEW VEHICLE choice (/?new_ticket=...). Roles that cannot
// receive vehicles keep the saved-snapshot search behaviour.

// V19: after a scan show the online /scan choices first -- ADD NEW
// VEHICLE / DELIVERY VEHICLE / SEARCH VEHICLE. Never auto-jump to the
// search results list (delivery options sirf delivery ke liye hain).
let lastScannedValue="";
function scannedTicketValue(rawValue) {
  let value=String(rawValue || "").trim();
  try {
    const url=new URL(value);
    value=(url.searchParams.get("new_ticket") || url.searchParams.get("ticket") || value).trim();
  } catch (_) {}
  return value;
}
function showScannerChoices(rawValue) {
  const value=scannedTicketValue(rawValue);
  if(!value) { showMessage("Scan a ticket barcode / QR code first."); return; }
  lastScannedValue=value;
  $("offlineBarcodeValue").value=value;
  const vehicles=(vaultData && vaultData.vehicles) || [];
  const existing=vehicles.find(v=>normalizedSearchValue(v.ticket_number)===normalizedSearchValue(value));
  const card=$("scanChoiceCard");
  if(card) {
    card.hidden=false;
    $("scanChoiceValue").textContent=value;
    $("scanChoiceNote").textContent=existing
      ? "This ticket is already saved (Plate "+(existing.plate_number || "-")+", Status "+(existing.delivery_time ? "Delivered" : "Pending")+"). Tap DELIVERY VEHICLE for delivery, or ADD NEW VEHICLE for a new vehicle."
      : "Tap ADD NEW VEHICLE to add a new vehicle. Delivery and search are separate options.";
    $("scanAddNewButton").hidden=!permission("operate");
    $("scanDeliveryButton").hidden=!permission("operate");
    card.scrollIntoView({block:"start"});
  }
  const status=$("offlineBarcodeStatus");
  if(status) status.textContent="Code scanned. Choose ADD NEW VEHICLE, DELIVERY VEHICLE or SEARCH VEHICLE.";
  showMessage("Ticket scanned. Choose ADD NEW VEHICLE for a new vehicle.");
  setTimeout(()=>{ const b=$("scanAddNewButton"); if(b && !b.hidden) b.focus(); },150);
}
function openDeliveryFromScan(rawValue) {
  const value=scannedTicketValue(rawValue) || lastScannedValue;
  if(!value) { showMessage("Scan a ticket barcode / QR code first."); return; }
  const vehicles=(vaultData && vaultData.vehicles) || [];
  const existing=vehicles.find(v=>normalizedSearchValue(v.ticket_number)===normalizedSearchValue(value)
    && !v.delivery_time && !v.offline_delivery_pending);
  if(existing) {
    $("delivery_vehicle_id").value=existing.id;
    if(window.loadGuestValuablesDelivery) loadGuestValuablesDelivery(existing.id);
    $("selectedVehicle").textContent="Selected: "+(existing.ticket_number || "-")+" / "+(existing.plate_number || "-");
    const target=$("deliverySection");
    if(window.IPSOfflineShell && window.IPSOfflineShell.activateFor && target) {
      window.IPSOfflineShell.activateFor(target);
    }
    if(target) target.scrollIntoView({block:"start"});
    showMessage("Delivery vehicle selected. Complete the delivery form.");
    return;
  }
  searchCachedValue(value);
  showMessage("Choose a saved vehicle and tap Select for Delivery, or go back to the scanner.");
}

function openReceivingFromScan(rawValue) {
  let value=String(rawValue || "").trim();
  if(!value) { showMessage("Scan a ticket barcode / QR code first."); return; }
  try {
    const url=new URL(value);
    value=(url.searchParams.get("new_ticket") || url.searchParams.get("ticket") || value).trim();
  } catch (_) {}
  if(!permission("operate")) { showMessage("Vehicle Receiving permission required. Use SEARCH VEHICLE."); return; }
  const vehicles=(vaultData && vaultData.vehicles) || [];
  const plateMatch=vehicles.find(v=>normalizedSearchValue(v.plate_number)===normalizedSearchValue(value)
    && normalizedSearchValue(v.ticket_number)!==normalizedSearchValue(value));
  if(plateMatch) {
    $("plate_number").value=plateMatch.plate_number || value;
    if(plateMatch.plate_code) $("plate_code").value=plateMatch.plate_code;
  } else {
    $("received_ticket_type").value="with_ticket";
    $("ticket_number").value=value;
  }
  const target=$("receiveSection") || $("ips-vehicle-receiving");
  if(target) {
    if(window.IPSOfflineShell && window.IPSOfflineShell.activateFor) {
      window.IPSOfflineShell.activateFor(target);
    }
    target.scrollIntoView({block:"start"});
  }
  const status=$("offlineBarcodeStatus");
  if(status) status.textContent="Code scanned. Complete the Vehicle Receiving form.";
  showMessage("Ticket scanned. Complete Vehicle Receiving.");
  setTimeout(()=>{ const plate=$("plate_number"); if(plate) plate.focus(); },350);
}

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
            $("offlineBarcodeStatus").textContent="Code scanned. Choose ADD NEW VEHICLE, DELIVERY VEHICLE or SEARCH VEHICLE.";
            showScannerChoices($("offlineBarcodeValue").value);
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
    attempts:0,
    created_at:new Date().toISOString(),
    last_attempt_at:null,
    last_error:null,
    ...extra
  };
  vaultData.queue.push(item);
  return item;
}

// Recover operations interrupted by a tab close, browser crash, or device restart.
// The encrypted vault remains the source of truth; no queued record is discarded.
function recoverInterruptedQueue() {
  let recovered=0;
  (vaultData.queue || []).forEach(item=>{
    if(item.status === "Syncing") {
      item.status="Retry";
      item.error="Previous sync was interrupted. Review and retry when online.";
      recovered++;
    }
    if(!Number.isFinite(Number(item.attempts))) item.attempts=0;
    if(!Object.prototype.hasOwnProperty.call(item,"last_attempt_at")) item.last_attempt_at=null;
  });
  return recovered;
}

function queueStatusSummary() {
  const queue=vaultData.queue || [];
  const counts={Waiting:0,Syncing:0,Retry:0,Conflict:0,Other:0};
  queue.forEach(item=>{
    const status=String(item.status || "Waiting");
    if(Object.prototype.hasOwnProperty.call(counts,status)) counts[status]++;
    else counts.Other++;
  });
  return {total:queue.length,counts};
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

function ipsToggleManualReceivingTime(){
  const mode=$("received_time_mode"), wrap=$("manualReceivingTimeWrap"), input=$("manual_received_time");
  if(!mode||!wrap||!input) return;
  const manual=mode.value==="manual";
  wrap.hidden=!manual; input.required=manual; input.disabled=!manual;
  if(manual && !input.value){input.value=localDateTime(); input.max=localDateTime();}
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
  // V53: Manual = actual time written on the head-copy ticket when
  // the valet was busy; Automatic = current time (default).
  const receivedTimeMode=($("received_time_mode")?.value || "automatic");
  const manualReceivedTime=($("manual_received_time")?.value || "").trim();
  let chosenReceivedTime=localDateTime();
  if(receivedTimeMode==="manual"){
    if(!manualReceivedTime){showMessage("Please enter the manual receiving date and time from the ticket.");return;}
    const parsed=new Date(manualReceivedTime);
    if(!Number.isFinite(parsed.getTime())){showMessage("Manual receiving time is not a valid date and time.");return;}
    if(parsed.getTime()>Date.now()+5*60000){showMessage("Manual receiving time cannot be in the future.");return;}
    if(parsed.getTime()<Date.now()-30*86400000){showMessage("Manual receiving time cannot be older than 30 days.");return;}
    chosenReceivedTime=manualReceivedTime.slice(0,16);
  }
  // V39: no ticket and no guest usually means it is NOT a hotel guest
  // vehicle. Suggest Vehicle Observation instead of receiving it; the
  // valet can still receive it if it really is a guest vehicle.
  if(ticketType!=="with_ticket" && !ticket &&
     !$("guest_name").value.trim() && !$("room_number").value.trim()) {
    const receiveAnyway=window.confirm(
      "No ticket and no guest details. If this is not a hotel guest vehicle (someone parked it in the hotel parking and left), add it in Vehicle Observation as Wrong / Unknown Vehicle instead.\n\nOK = receive it anyway. Cancel = open Vehicle Observation with these details filled.");
    if(!receiveAnyway) {
      if($("vo_observation_type"))$("vo_observation_type").value="wrong_unknown_vehicle";
      ipsToggleObservationType();
      if($("vo_plate_number"))$("vo_plate_number").value=plate;
      if($("vo_plate_code"))$("vo_plate_code").value=$("plate_code").value.trim();
      if($("vo_emirate"))$("vo_emirate").value=emirate;
      if($("vo_car_brand"))$("vo_car_brand").value=carType;
      if($("vo_car_color"))$("vo_car_color").value=$("color").value;
      if($("vo_parking_location"))$("vo_parking_location").value=$("parking_location").value.trim();
      const target=$("vehicleObservationOfflineSection");
      if(window.IPSOfflineShell && window.IPSOfflineShell.activateFor && target) window.IPSOfflineShell.activateFor(target);
      if(target)target.scrollIntoView({block:"start"});
      showMessage("Add this vehicle as Wrong / Unknown Vehicle Parked. No ticket or guest is required.");
      return;
    }
  }
  // Room number and the other Optional Details never block saving.
  // Guest Valuables declaration is optional, like the online form.
  const receivePaymentAmount=$("payment_amount").value.trim();
  if(receivePaymentAmount && (!Number.isFinite(Number(receivePaymentAmount)) ||
     Number(receivePaymentAmount)<0 || Number(receivePaymentAmount)>99999999)) {
    showMessage("Enter a valid payment amount.");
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
    received_time_mode:receivedTimeMode,
    manual_received_time:receivedTimeMode==="manual" ? chosenReceivedTime : "",
    received_time:chosenReceivedTime,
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
    received_time:chosenReceivedTime,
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
  if($("received_time_mode"))$("received_time_mode").value="automatic";
  if($("manual_received_time"))$("manual_received_time").value="";
  ipsToggleManualReceivingTime();
  showMessage(receivedTimeMode==="manual"
    ? "Vehicle received with manual ticket time "+chosenReceivedTime.replace("T"," ")+" and saved securely on this device. Sync is pending."
    : "Vehicle received and saved securely on this device. Sync is pending.");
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
  // Re-check the current account's cached permission at the point of display;
  // hiding the button alone is not an authorization boundary.
  if (!permission("view_vehicle_photos")) {
    showMessage("Condition photo access is not available.");
    return;
  }
  if (!report || !host) return;
  if (!report.photo_data_url) {
    if (!navigator.onLine) { showMessage("Connect to the internet once to save this condition photo."); return; }
    const reportId=Number(report.id);
    if (!Number.isSafeInteger(reportId) || reportId <= 0) {
      showMessage("This local condition photo is not available on this device.");
      return;
    }
    const response=await fetch("/vehicle_condition_photo/"+encodeURIComponent(reportId),{credentials:"same-origin",cache:"no-store"});
    if(!response.ok){showMessage("Condition photo could not be downloaded.");return;}
    const blob=await response.blob();
    if(blob.size>5*1024*1024 || !["image/jpeg","image/png","image/webp"].includes(String(blob.type||"").toLowerCase())) {
      showMessage("The condition photo has an unsupported format or exceeds 5 MB.");
      return;
    }
    report.photo_data_url=await blobToDataUrl(blob);
    await encryptAndSave();
  }
  const match=String(report.photo_data_url||"").match(/^data:(image\/(?:jpeg|png|webp));base64,([A-Za-z0-9+/]+={0,2})$/);
  if(!match || match[2].length>Math.ceil(5*1024*1024*4/3)+4) {
    showMessage("The saved condition photo is invalid or exceeds 5 MB.");
    return;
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
  if($("delivery_hour").value===""||$("delivery_minute").value===""){
    showMessage("Please enter the delivery hour and minute."); return;
  }
  const hour=String($("delivery_hour").value).padStart(2,"0");
  const minute=String($("delivery_minute").value).padStart(2,"0");

  if(!/^\d{2}$/.test(hour) || Number(hour)>23 ||
     !/^\d{2}$/.test(minute) || Number(minute)>59) {
    showMessage("Please enter a valid delivery hour and minute.");
    return;
  }
  const deliveryPaymentAmount=$("delivery_payment_amount").value.trim();
  if(deliveryPaymentAmount && (!Number.isFinite(Number(deliveryPaymentAmount)) ||
     Number(deliveryPaymentAmount)<0 || Number(deliveryPaymentAmount)>99999999)) {
    showMessage("Enter a valid payment amount.");
    return;
  }
  if($("delivery_payment_status").value &&
     !["unpaid","paid","partial","refunded"].includes($("delivery_payment_status").value)) {
    showMessage("Select a valid payment status.");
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

function ipsToggleObservationType() {
  const wrong=($("vo_observation_type")?.value || "police")==="wrong_unknown_vehicle";
  ["vo_ticket_number","vo_room_number","vo_guest_name","vo_police_reference","vo_vehicle_description"].forEach(id=>{if($(id))$(id).hidden=wrong;});
  ["vo_car_brand","vo_car_color"].forEach(id=>{if($(id))$(id).hidden=!wrong;});
  if($("vo_found_wrap"))$("vo_found_wrap").hidden=!wrong;
  if($("vo_wrong_help"))$("vo_wrong_help").hidden=!wrong;
  if($("vo_help"))$("vo_help").hidden=wrong;
  if($("saveVehicleObservationButton"))$("saveVehicleObservationButton").textContent=wrong?"Save Wrong / Unknown Vehicle":"Save Vehicle Observation";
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
      const expected = Date.parse(row.expected_departure_at || "");
      const remaining = Number.isFinite(expected) ? expected - Date.now() : NaN;
      const countdown = Number.isFinite(remaining)
        ? (remaining <= 0 ? "Waiting time elapsed" : "Time remaining: " + Math.floor(remaining/60000) + "m " + Math.floor((remaining%60000)/1000) + "s")
        : "Countdown unavailable";
      p.textContent = [row.plate_number, row.plate_code, row.emirate, row.vehicle_description,
        row.guest_name, row.room_number, row.parking_location, row.wait_minutes + " min",
        "Expected: " + row.expected_departure_at, countdown].filter(Boolean).join(" — ");
      card.append(p);
      if (featurePermission("operate")) {
        const button = document.createElement("button"); button.type = "button";
        button.textContent = "Mark Departed";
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
    const rows=manual.map(row=>{
      let action="-";
      if(featurePermission("resolve_parking_observation") && !String(row.id).startsWith("local-")) {
        action=ipsResolveWrap("Resolution note","Resolve",async(note)=>{
          if(note.length<3){showMessage("Enter a resolution note of at least 3 characters.");return;}
          if((vaultData.queue||[]).some(q=>q.operation_type==="parking_observation_resolve" && String(q.data.observation_id)===String(row.id))){showMessage("This resolution is already waiting to sync.");return;}
          addQueue("parking_observation_resolve",{observation_id:row.id,resolution_note:note});
          row.status="resolved_pending_sync";
          await encryptAndSave();showQueue();renderFeatureSnapshot();
          showMessage("Resolution saved securely. Server update is pending sync.");
        });
      }
      return {cells:[ipsPlateToggle(row.plate_number),
        [row.room_number,row.guest_name,row.contact_number].filter(Boolean).join(" / ")||"-",
        [row.parking_location,row.notes].filter(Boolean).join(" — ")||"-",
        row.observed_at||"-", row.created_by||"-", action],
        detail:["Type: "+(row.observation_type||"-"),"Plate: "+(row.plate_number||"-")+" "+(row.plate_code||""),
          "Emirate: "+(row.emirate||"-"),"Vehicle: "+(row.vehicle_description||"-"),
          "Room: "+(row.room_number||"-"),"Guest: "+(row.guest_name||"-"),
          "Contact: "+(row.contact_number||"-"),"Location: "+(row.parking_location||"-"),
          "Notes: "+(row.notes||"-"),"Observed: "+(row.observed_at||"-"),
          "Entered By: "+(row.created_by||"-")]};
    });
    manualHost.append(ipsCompactTable(["Plate","Room / Guest / Contact","Location / Notes","Observed","Entered By","Action"],
      [150,190,190,150,140,230], rows, "No cached active manual observations."));
  }
  if (observationHost) {
    observationHost.replaceChildren();
    const snapshot = vaultData.feature_snapshot || {};
    const sourceRows = [...(snapshot.pending_vehicle_observations || []), ...(snapshot.vehicle_observations || [])];
    const rows = sourceRows.map(row => {
      const isPending = String(row.id || row.local_observation_id || "").startsWith("local-") || row.status === "pending_sync";
      const isWrongUnknown = row.observation_type === "wrong_unknown_vehicle";
      const typeStatus = (isWrongUnknown ? "WRONG / UNKNOWN VEHICLE (NON-GUEST)" : "POLICE OBSERVATION") + " — " +
        (row.status === "resolved" ? "Resolved" : "Active") +
        (isPending ? (isWrongUnknown ? " · SYNC PENDING" : " · SYNC PENDING — NOT SUBMITTED TO DUBAI POLICE") : " · Saved in IPS");
      const actionWrap=document.createElement("div"); actionWrap.className="ips-action-wrap";
      let hasAction=false;
      const photoUrl = row.photo && typeof row.photo.data_url === "string" ? row.photo.data_url : "";
      const detail=["Plate: "+(row.plate_number||"-")+" "+(row.plate_code||""),
        "Emirate: "+(row.emirate||"-"),"Vehicle: "+(row.vehicle_description||"-"),
        "Guest: "+(row.guest_name||"-"),"Room: "+(row.room_number||"-"),
        "Location: "+(row.parking_location||"-"),"Notes: "+(row.notes||"-"),
        "Police Reference: "+(row.police_report_reference||"-"),
        "Observed: "+(row.found_at || row.observed_at || "-"),
        "Staff: "+(row.created_by||"-"),
        (row.photo || row.photo_available) ? "Photo attached" : "No photo",
        "Status: "+typeStatus];
      if (/^data:image\/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+$/.test(photoUrl)) {
        const toggle = document.createElement("button"); toggle.type = "button";
        toggle.className = "secondary ips-photo-btn"; toggle.textContent = "Show Photo Evidence";
        const image = document.createElement("img"); image.alt = "Saved vehicle observation photo evidence";
        image.hidden = true; image.loading = "lazy"; image.style.cssText = "display:none;max-width:100%;max-height:320px;border-radius:10px;margin-top:8px";
        image.src = photoUrl;
        toggle.addEventListener("click", () => { image.hidden = !image.hidden; image.style.display = image.hidden ? "none" : "block"; toggle.textContent = image.hidden ? "Show Photo Evidence" : "Hide Photo Evidence"; });
        actionWrap.append(toggle); hasAction=true; detail.push(image);
      }
      if (isWrongUnknown && !isPending && row.status !== "resolved" && featurePermission("resolve_parking_observation")) {
        actionWrap.append(ipsResolveWrap("Removed / resolved note","Resolve — Vehicle Removed",async(note)=>{
          if(note.length<3){showMessage("Enter a resolution note of at least 3 characters.");return;}
          if((vaultData.queue||[]).some(q=>q.operation_type==="parking_observation_resolve" && String(q.data.observation_id)===String(row.id))){showMessage("This resolution is already waiting to sync.");return;}
          addQueue("parking_observation_resolve",{observation_id:row.id,resolution_note:note});
          row.status="resolved_pending_sync";
          await encryptAndSave();showQueue();renderFeatureSnapshot();
          showMessage("Resolution saved securely. Server update is pending sync.");
        }));
        hasAction=true;
      }
      return {cells:[row.found_at || row.observed_at || "-", typeStatus, ipsPlateToggle(row.plate_number),
        [row.parking_location,row.notes].filter(Boolean).join(" — ")||"-",
        row.police_report_reference||"-", row.created_by||"-", hasAction?actionWrap:"-"],
        detail:detail};
    });
    observationHost.append(ipsCompactTable(["Observed","Type / Status","Vehicle","Location / Notes","Police Reference","Staff","Action"],
      [150,220,150,180,150,140,300], rows, "No cached police vehicle observations."));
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
  if(!ipsCanObserve(config().role, featurePermission)){showMessage("Manual parking observation permission required.");return;}
  const type=$("pm_observation_type").value, plate=$("pm_plate_number").value.trim();
  if(!["without_ticket","wrong_parking","wrong_unknown_vehicle"].includes(type) || !plate){showMessage("Select an observation type and enter a plate number.");return;}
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
  if (!ipsCanObserve(config().role, featurePermission)) { showMessage("Vehicle Observation permission required."); return; }
  const plate = $("vo_plate_number").value.trim();
  if (!plate) { showMessage("Vehicle plate number is required."); return; }
  const isWrongUnknown = ($("vo_observation_type")?.value || "police") === "wrong_unknown_vehicle";
  const voTicket = isWrongUnknown ? "" : $("vo_ticket_number").value.trim();
  if (voTicket) {
    const matched = (vaultData.vehicles || []).some(v =>
      String(v.ticket_number || "") === voTicket &&
      String(v.plate_number || "").trim().toLowerCase() === plate.toLowerCase() &&
      !v.delivery_time);
    if (!matched && !window.confirm(
      "Ticket " + voTicket + " and plate " + plate + " do not match a saved IPS vehicle on this phone. " +
      "IPS will reject this observation at sync if they do not match on the server. " +
      "Save anyway, or cancel and clear the ticket number (empty ticket always syncs)?")) return;
  }
  const file = $("vo_photo").files[0];
  let photo = null;
  if (file) {
    if (!["image/jpeg","image/png","image/webp"].includes(file.type) || file.size > 5*1024*1024) {
      showMessage("Photo must be JPG, PNG or WebP and no larger than 5 MB."); return;
    }
    const dataUrl = await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=()=>reject(new Error("Photo could not be read."));reader.readAsDataURL(file);});
    photo = {data_url:dataUrl, filename:file.name};
  }
  const carBrand=$("vo_car_brand")?.value.trim() || "";
  const carColor=$("vo_car_color")?.value.trim() || "";
  const data = {
    observation_type:isWrongUnknown ? "wrong_unknown_vehicle" : "wrong_parking",
    plate_number:plate, plate_code:$("vo_plate_code").value.trim(), emirate:$("vo_emirate").value.trim(),
    ticket_number:voTicket,
    vehicle_description:isWrongUnknown && (carBrand||carColor) ? [carBrand,carColor].filter(Boolean).join(" — ") : $("vo_vehicle_description").value.trim(),
    car_brand:carBrand, car_color:carColor, found_at:$("vo_found_at")?.value || "",
    room_number:isWrongUnknown ? "" : $("vo_room_number").value.trim(),
    guest_name:isWrongUnknown ? "" : $("vo_guest_name").value.trim(),
    contact_number:$("vo_contact_number").value.trim(), parking_location:$("vo_parking_location").value.trim(),
    police_report_reference:isWrongUnknown ? "" : $("vo_police_reference").value.trim(),
    notes:$("vo_notes").value.trim(), photo
  };
  const localObservationId="local-"+uid();
  addQueue("vehicle_observation_create", data, {local_observation_id:localObservationId});
  vaultData.feature_snapshot = vaultData.feature_snapshot || {};
  vaultData.feature_snapshot.pending_vehicle_observations = vaultData.feature_snapshot.pending_vehicle_observations || [];
  vaultData.feature_snapshot.pending_vehicle_observations.unshift({id:localObservationId, local_observation_id:localObservationId, ...data, observed_at:new Date().toISOString(), created_by:currentUsername, status:"pending_sync"});
  ["vo_plate_number","vo_plate_code","vo_emirate","vo_ticket_number","vo_vehicle_description","vo_car_brand","vo_car_color","vo_found_at","vo_room_number","vo_guest_name","vo_contact_number","vo_parking_location","vo_police_reference","vo_notes"].forEach(id=>{if($(id))$(id).value="";});
  $("vo_photo").value="";
  await encryptAndSave(); showQueue(); renderFeatureSnapshot();
  showMessage(isWrongUnknown
    ? "Wrong / Unknown Vehicle saved securely on this device. It will sync to IPS when online; resolve it when the vehicle is removed."
    : "Vehicle Observation saved securely on this device. It will sync to IPS when online.");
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
  updateOfflineBell();
  const snapshot = vaultData.feature_snapshot || {};
  const permissions = config().permissions || {};
  const canManage = !!permissions.manage_staff;
  const isGM = !!permissions.is_gm;
  const canApproveSecond = !!permissions.approve_second_vehicle;
  const canRevokeSecond = !!permissions.revoke_second_vehicle;
  const canViewDocumentExpiry = !!permissions.view_document_expiry;
  const documentPanel = $("phase7StaffDocumentsSection");
  if (documentPanel) documentPanel.hidden = !canViewDocumentExpiry;
  const canViewStaffActivity = !!permissions.view_staff_activity;
  const activityPanel = $("phase10StaffActivitySection");
  if (activityPanel) activityPanel.hidden = !canViewStaffActivity;
  const activityHost = $("offlineStaffActivityRows");
  if (activityHost) {
    activityHost.replaceChildren();
    const activityRows = canViewStaffActivity ? (snapshot.staff_activity || []) : [];
    if (!activityRows.length) activityHost.textContent = "No cached staff activity records.";
    activityRows.forEach(row => {
      const card = document.createElement("div"); card.className = "vehicle";
      const title = document.createElement("strong");
      title.textContent = [row.staff_name || row.username || "Staff", row.role || ""].filter(Boolean).join(" — ");
      const detail = document.createElement("p");
      detail.textContent = [row.event_type || "activity", row.event_at || "", row.source || ""].filter(Boolean).join(" — ");
      card.append(title, detail); activityHost.append(card);
    });
  }
  const canViewAuditHistory = !!(permissions.is_gm || config().role === "IPS Area Manager");
  const auditPanel = $("phase11AuditHistorySection");
  if (auditPanel) auditPanel.hidden = !canViewAuditHistory;
  const auditHost = $("offlineAuditHistoryRows");
  if (auditHost) {
    auditHost.replaceChildren();
    const auditRows = canViewAuditHistory ? (snapshot.audit_logs || []) : [];
    if (!auditRows.length) auditHost.textContent = "No cached audit history records.";
    auditRows.forEach(row => {
      const card = document.createElement("div"); card.className = "vehicle";
      const title = document.createElement("strong");
      title.textContent = ["#" + row.id, row.action || "Audit event", row.status || ""].filter(Boolean).join(" — ");
      const detail = document.createElement("p");
      detail.textContent = [row.created_at || "", row.actor_username || "", row.actor_role || "",
        row.target_type || "", row.target_id || ""].filter(Boolean).join(" — ");
      const raw = document.createElement("pre");
      let details = row.details;
      if (typeof details === "string") { try { details = JSON.parse(details); } catch (_) {} }
      raw.textContent = details == null ? "" : (typeof details === "string" ? details : JSON.stringify(details, null, 2));
      card.append(title, detail);
      if (raw.textContent) card.append(raw);
      auditHost.append(card);
    });
  }
  const checkoutHistoryPanel = $("phase14GuestCheckoutHistorySection");
  if (checkoutHistoryPanel) checkoutHistoryPanel.hidden = false;
  const checkoutHistoryHost = $("offlineGuestCheckoutHistoryRows");
  if (checkoutHistoryHost) {
    checkoutHistoryHost.replaceChildren();
    const checkoutRows = snapshot.guest_checkout_history || [];
    if (!checkoutRows.length) checkoutHistoryHost.textContent = "No cached guest check-out history records.";
    checkoutRows.forEach(row => {
      const card = document.createElement("div"); card.className = "vehicle";
      const title = document.createElement("strong");
      title.textContent = [row.guest_name || "Guest", row.room_number ? ("Room " + row.room_number) : ""].filter(Boolean).join(" — ");
      const detail = document.createElement("p");
      detail.textContent = [row.checkout_time || "", row.checkout_staff_name || "", row.checkout_by || "",
        "Vehicles: " + (row.vehicle_count ?? 0), "Pending delivery: " + (row.pending_count ?? 0), row.remarks || ""].filter(Boolean).join(" — ");
      card.append(title, detail); checkoutHistoryHost.append(card);
    });
  }

  const canViewVehicleTimeline = !!(config().permissions || {}).view_all_vehicles;
  const platePanel = $("phase15PlateScannerSection");
  const platePermissions = config().permissions || {};
  const canUseOfflinePlateSearch = !!(platePermissions.use_photo_plate_scanner && platePermissions.view_all_vehicles);
  if (platePanel) platePanel.hidden = !canUseOfflinePlateSearch;
  const plateInput = $("offlinePlateSearchInput");
  const plateHost = $("offlinePlateScannerRows");
  if (plateHost) {
    const renderPlateMatches = () => {
      plateHost.replaceChildren();
      if (!canUseOfflinePlateSearch) return;
      const allRows = (vaultData.feature_snapshot || {}).plate_scanner_vehicles || [];
      const query = normalizedSearchValue(plateInput ? plateInput.value : "");
      const rows = query ? allRows.filter(row => [row.plate_number, row.plate_code,
        String(row.plate_code || "") + String(row.plate_number || ""), row.ticket_number]
        .some(value => normalizedSearchValue(value).includes(query))) : allRows.slice(0, 30);
      if (!rows.length) { plateHost.textContent = query ? "No matching vehicle in the saved offline plate-search snapshot." : "No cached vehicle records."; return; }
      rows.slice(0, 50).forEach(row => {
        const card = document.createElement("div"); card.className = "vehicle";
        const title = document.createElement("strong");
        title.textContent = [row.plate_code || "", row.plate_number || "Plate unavailable", row.ticket_number || ""].filter(Boolean).join(" — ");
        const detail = document.createElement("p");
        detail.textContent = [row.emirate || "", row.car_type || row.vehicle_model || "",
          row.guest_name || "", row.room_number ? "Room " + row.room_number : "",
          row.received_time || "", row.delivery_time ? "Delivered: " + row.delivery_time : "Currently parked"].filter(Boolean).join(" — ");
        card.append(title, detail); plateHost.append(card);
      });
      if (rows.length > 50) { const note = document.createElement("p"); note.textContent = "Showing first 50 matches. Refine your search to narrow results."; plateHost.append(note); }
    };
    if (plateInput && !plateInput.dataset.bound) { plateInput.addEventListener("input", renderPlateMatches); plateInput.dataset.bound = "1"; }
    renderPlateMatches();
  }

  const timelinePanel = $("phase13VehicleTimelineSection");
  if (timelinePanel) timelinePanel.hidden = !canViewVehicleTimeline;
  const timelineHost = $("offlineVehicleTimelineRows");
  if (timelineHost) {
    timelineHost.replaceChildren();
    const timelineRows = canViewVehicleTimeline ? (snapshot.vehicle_event_timeline || []) : [];
    if (!timelineRows.length) timelineHost.textContent = "No cached vehicle history events.";
    timelineRows.forEach(row => {
      const card = document.createElement("div"); card.className = "vehicle";
      const title = document.createElement("strong");
      title.textContent = [row.plate_code || "", row.plate_number || "Vehicle", row.ticket_number || ""].filter(Boolean).join(" — ");
      const detail = document.createElement("p");
      detail.textContent = [row.event_time || "", row.summary || "Vehicle event", row.staff_name || ""].filter(Boolean).join(" — ");
      card.append(title, detail); timelineHost.append(card);
    });
  }

  const finePanel = $("phase12FineCheckSection");
  const canViewFineChecks = !!(config().permissions || {}).police_fine_check;
  if (finePanel) finePanel.hidden = !canViewFineChecks;
  const fineHost = $("offlineFineCheckRows");
  if (fineHost) {
    fineHost.replaceChildren();
    const rows = canViewFineChecks ? (snapshot.vehicle_fine_checks || []) : [];
    if (!rows.length) fineHost.textContent = "No cached vehicle fine-check records.";
    rows.forEach(row => {
      const card = document.createElement("div"); card.className = "vehicle";
      const title = document.createElement("strong");
      title.textContent = [row.plate_number || "Vehicle", row.ticket_number || "", row.check_status || ""].filter(Boolean).join(" — ");
      const detail = document.createElement("p");
      detail.textContent = [
        row.checked_at || "", row.checked_by || "", row.checked_role || "",
        row.check_method || "", row.fine_amount == null ? "" : ("AED " + row.fine_amount),
        row.fine_reference || "", row.fine_date || "", row.fine_details || "", row.remarks || ""
      ].filter(Boolean).join(" — ");
      card.append(title, detail); fineHost.append(card);
    });
  }

  const mulkiyaPanel = $("phase12MulkiyaSection");
  const canViewMulkiya = !!((config().permissions || {}).view_vehicle_records || permissions.is_gm);
  if (mulkiyaPanel) mulkiyaPanel.hidden = !canViewMulkiya;
  const mulkiyaHost = $("offlineMulkiyaRows");
  if (mulkiyaHost) {
    mulkiyaHost.replaceChildren();
    const rows = canViewMulkiya ? (snapshot.mulkiya_documents || []) : [];
    if (!rows.length) mulkiyaHost.textContent = "No cached Mulkiya document metadata.";
    rows.forEach(row => {
      const card = document.createElement("div"); card.className = "vehicle";
      const title = document.createElement("strong");
      title.textContent = [row.plate_number || "Vehicle", row.ticket_number || "", row.document_filename || ("Mulkiya document #" + row.document_id)].filter(Boolean).join(" — ");
      const detail = document.createElement("p");
      detail.textContent = [row.document_mime || "", row.uploaded_at || "", row.uploaded_by || "", row.uploaded_role || ""].filter(Boolean).join(" — ");
      const access = document.createElement("p");
      access.textContent = snapshot.mulkiya_document_download_allowed
        ? "Document download requires an online connection."
        : "Document metadata only. Your account does not have document download permission.";
      card.append(title, detail, access); mulkiyaHost.append(card);
    });
  }

  const expiryPanel = $("phase19MulkiyaExpirySection");
  const canViewMulkiyaExpiry = !!((config().permissions || {}).view_vehicle_records || permissions.is_gm);
  if (expiryPanel) expiryPanel.hidden = !canViewMulkiyaExpiry;
  const expiryHost = $("offlineMulkiyaExpiryRows");
  if (expiryHost) {
    expiryHost.replaceChildren();
    const rows = canViewMulkiyaExpiry ? (snapshot.mulkiya_expiry_records || []) : [];
    if (!rows.length) expiryHost.textContent = "No cached Mulkiya expiry records.";
    const today = new Date();
    const todayUtc = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate());
    rows.forEach(row => {
      const card = document.createElement("div"); card.className = "vehicle";
      const title = document.createElement("strong");
      title.textContent = [row.plate_code || "", row.plate_number || "Vehicle", row.ticket_number || ""].filter(Boolean).join(" — ");
      const detail = document.createElement("p");
      detail.textContent = [row.guest_name || "", row.room_number ? ("Room " + row.room_number) : "", row.mulkiya_number || "", row.mulkiya_expiry_date || "Expiry date unavailable"].filter(Boolean).join(" — ");
      const status = document.createElement("p");
      const match = String(row.mulkiya_expiry_date || "").match(/^(\d{4})-(\d{2})-(\d{2})/);
      if (!match) status.textContent = "Expiry status unavailable — check the date online.";
      else {
        const expiryUtc = Date.UTC(Number(match[1]), Number(match[2])-1, Number(match[3]));
        const days = Math.round((expiryUtc - todayUtc) / 86400000);
        status.textContent = days < 0 ? ("Expired " + Math.abs(days) + " day(s) ago") : days === 0 ? "Expires today" : ("Expires in " + days + " day(s)");
      }
      card.append(title, detail, status); expiryHost.append(card);
    });
  }

  const archivePermissions = config().permissions || {};
  const canViewArchivedVehicles = !!archivePermissions.archive_vehicle_records && config().role !== "Valet Staff";
  const canViewArchivedPayments = !!archivePermissions.archive_payments && config().role !== "Valet Staff";
  const archivePanel = $("phase9ArchiveSection");
  if (archivePanel) archivePanel.hidden = !(canViewArchivedVehicles || canViewArchivedPayments);
  const renderArchiveRows = (hostId, rows, kind) => {
    const host = $(hostId); if (!host) return;
    host.replaceChildren();
    if (!rows.length) { host.textContent = "No cached archived " + kind + " records."; return; }
    rows.forEach(row => {
      const card = document.createElement("div"); card.className = "vehicle";
      const title = document.createElement("strong");
      title.textContent = ["Ticket: " + (row.ticket_number || "-"), "Plate: " + (row.plate_number || "-")].join(" | ");
      const detail = document.createElement("p");
      detail.textContent = kind === "vehicle"
        ? [row.plate_code, row.guest_name, row.room_number ? "Room " + row.room_number : "", "Archived: " + (row.archived_at || "-"), "By: " + (row.archived_by || "-"), "Reason: " + (row.archive_reason || "-")].filter(Boolean).join(" — ")
        : [row.guest_name, row.room_number ? "Room " + row.room_number : "", "Amount: " + (row.payment_amount ?? "-"), row.payment_method, row.payment_status, row.payment_reference ? "Reference: " + row.payment_reference : "", "Archived: " + (row.payment_archived_at || "-"), "By: " + (row.payment_archived_by || "-"), "Reason: " + (row.payment_archive_reason || "-")].filter(Boolean).join(" — ");
      card.append(title, detail); host.append(card);
    });
  };
  renderArchiveRows("offlineArchivedVehicles", canViewArchivedVehicles ? (snapshot.archived_vehicles || []) : [], "vehicle");
  renderArchiveRows("offlineArchivedPayments", canViewArchivedPayments ? (snapshot.archived_payments || []) : [], "payment");
  const documentAlertsHost = $("offlineStaffDocumentAlerts");
  const documentRowsHost = $("offlineStaffDocumentRows");
  if (documentAlertsHost) {
    documentAlertsHost.replaceChildren();
    const alerts = snapshot.staff_document_alerts || [];
    if (!alerts.length) documentAlertsHost.textContent = "No cached document expiry alerts.";
    alerts.forEach(row => {
      const card = document.createElement("div"); card.className = "vehicle";
      const title = document.createElement("strong");
      title.textContent = [row.name, row.document_type === "emirates_id" ? "Emirates ID" : "Driving Licence"].join(" — ");
      const detail = document.createElement("p");
      detail.textContent = [(row.alert_type || "expiry").replaceAll("_", " ").toUpperCase(), "Expiry: " + (row.expiry_date || "Unknown"), row.created_at].filter(Boolean).join(" — ");
      card.append(title, detail); documentAlertsHost.append(card);
    });
  }
  if (documentRowsHost) {
    documentRowsHost.replaceChildren();
    const rows = snapshot.staff_document_expiry || [];
    if (!rows.length) documentRowsHost.textContent = "No cached staff document records.";
    rows.forEach(row => {
      const card = document.createElement("div"); card.className = "vehicle";
      const title = document.createElement("strong"); title.textContent = [row.name, row.role, row.focal_id].filter(Boolean).join(" — ");
      const detail = document.createElement("p");
      detail.textContent = ["Emirates ID expiry: " + (row.emirates_id_expiry || "Not entered"), "Driving Licence expiry: " + (row.driving_licence_expiry || "Not entered")].join(" | ");
      card.append(title, detail);
      const sensitive = [row.emirates_id_number ? "Emirates ID: " + row.emirates_id_number : "", row.driving_licence_number ? "Licence: " + row.driving_licence_number : "", row.mobile ? "Mobile: " + row.mobile : ""].filter(Boolean);
      if (sensitive.length) { const extra = document.createElement("p"); extra.textContent = sensitive.join(" | "); card.append(extra); }
      documentRowsHost.append(card);
    });
  }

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
        button.textContent = "Mark Read"; button.className = "ips-mark-read";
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
  if (response.status === 401) {
    const error = new Error("Online login expired. Log in again.");
    error.status = response.status;
    throw error;
  }
  // A denied feature endpoint is authoritative: clear server-derived feature rows
  // below, while the merge retains only explicitly local pending work.
  const data = response.status === 403
    ? {ok:true, username:currentUsername}
    : await (async () => {
        if (!response.ok) throw new Error("Feature snapshot could not be refreshed.");
        return await response.json();
      })();
  if (!data.ok || data.username !== currentUsername) throw new Error("Offline feature snapshot account mismatch.");
  // Always ask the server for the current archive authorization decision.
  // Cached bootstrap permissions may be stale after a role/permission change.
  const archiveResponse = await fetch("/api/offline-archives", {credentials:"same-origin", cache:"no-store"});
  let archiveData;
  if (archiveResponse.status === 403) {
    // A 403 is an authoritative denial: discard any previously cached archive rows.
    archiveData = {archived_vehicles:[], archived_payments:[]};
  } else {
    if (!archiveResponse.ok) {
      const error = new Error(archiveResponse.status === 401 ? "Online login expired. Log in again." : "Archive snapshot could not be refreshed.");
      if (archiveResponse.status === 401 || archiveResponse.status === 403) error.status = archiveResponse.status;
      throw error;
    }
    archiveData = await archiveResponse.json();
    if (!archiveData.ok || archiveData.username !== currentUsername) throw new Error("Offline archive snapshot account mismatch.");
  }
  const old = vaultData.feature_snapshot || {};
  const pendingWaiting = (old.short_time_waiting || []).filter(r=>String(r.id).startsWith("local-") || r.status==="departed_pending_sync");
  const pendingObservations = old.pending_vehicle_observations || [];
  vaultData.feature_snapshot = {
    short_time_waiting: [...pendingWaiting, ...(data.short_time_waiting || []).filter(r=>!pendingWaiting.some(p=>String(p.id)===String(r.id)))],
    short_time_waiting_history: Array.isArray(data.short_time_waiting_history) ? data.short_time_waiting_history : [],
    manual_parking_observations: [...(old.manual_parking_observations || []).filter(r=>String(r.id).startsWith("local-") || r.status==="resolved_pending_sync"), ...(data.manual_parking_observations || []).filter(r=>!(old.manual_parking_observations || []).some(p=>String(p.id)===String(r.id)))],
    vehicle_observations: data.vehicle_observations || [],
    pending_vehicle_observations: pendingObservations,
    notifications: Array.isArray(data.notifications) ? data.notifications : [],
    account_approvals: Array.isArray(data.account_approvals) ? data.account_approvals : [],
    second_vehicle_approvals: Array.isArray(data.second_vehicle_approvals) ? data.second_vehicle_approvals : [],
    parked_rooms: Array.isArray(data.parked_rooms) ? data.parked_rooms : [],
    staff_management: Array.isArray(data.staff_management) ? data.staff_management : [],
    manager_management: Array.isArray(data.manager_management) ? data.manager_management : [],
    staff_document_expiry: Array.isArray(data.staff_document_expiry) ? data.staff_document_expiry : [],
    staff_document_alerts: Array.isArray(data.staff_document_alerts) ? data.staff_document_alerts : [],
    // Server snapshot fields are authoritative: missing/empty means no authorized rows.
    // Only explicitly local pending work is merged from the prior vault snapshot.
    // Never retain old archive rows when the current server response denies access.
    archived_vehicles: archiveData.archived_vehicles || [],
    archived_payments: archiveData.archived_payments || [],
    staff_activity: Array.isArray(data.staff_activity) ? data.staff_activity : [],
    audit_logs: Array.isArray(data.audit_logs) ? data.audit_logs : [],
    vehicle_fine_checks: Array.isArray(data.vehicle_fine_checks) ? data.vehicle_fine_checks : [],
    mulkiya_documents: Array.isArray(data.mulkiya_documents) ? data.mulkiya_documents : [],
    mulkiya_document_download_allowed: !!data.mulkiya_document_download_allowed,
    mulkiya_expiry_records: Array.isArray(data.mulkiya_expiry_records) ? data.mulkiya_expiry_records : [],
    vehicle_event_timeline: Array.isArray(data.vehicle_event_timeline) ? data.vehicle_event_timeline : [],
    guest_checkout_history: Array.isArray(data.guest_checkout_history) ? data.guest_checkout_history : [],
    plate_scanner_vehicles: Array.isArray(data.plate_scanner_vehicles) ? data.plate_scanner_vehicles : []
  };
  await encryptAndSave(); renderFeatureSnapshot(); renderPhase5Snapshot();
}

async function syncQueueCore(manual=false) {
  if(busy) return;
  ipsRecoverStaleSyncing();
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
      lockForAccountSwitch();
      return false;
    }

    vaultData.config=serverConfig;

    // A permanent Conflict must not block or loop the whole queue: skip
    // conflicted items in automatic AND manual sync (they need Edit/Retry/
    // Delete in Pending Sync, which assigns a new operation ID), and keep
    // syncing every other eligible item.
    const conflicted=[];
    for(const item of [...vaultData.queue]) {
      if(!vaultData.queue.includes(item)) continue;
      if(item.status==="Conflict" || (item.status==="Permission denied" && !manual)) {
        conflicted.push(item);
        continue;
      }
      // A server-error (HTTP 500) item must not hammer the server every
      // 2-second recovery tick: automatic sync waits 30s between tries,
      // manual Sync / Retry Sync always tries immediately.
      if(!manual && item.status==="Retry" && item.last_attempt_at &&
         Date.now()-Date.parse(item.last_attempt_at) < 30000) {
        conflicted.push(item);
        continue;
      }

      if(item.operation_type==="short_time_waiting_depart" && typeof item.data.waiting_id==="string" && item.data.waiting_id.startsWith("local-")) {
        const mapped = vaultData.waitingIdMap && vaultData.waitingIdMap[item.data.waiting_id];
        if (!mapped) { item.status="Waiting for Short-Time Waiting create"; await encryptAndSave(); continue; }
        item.data.waiting_id = mapped;
      }

      if(item.operation_type==="delivery" &&
         typeof item.data.vehicle_id==="string" &&
         item.data.vehicle_id.startsWith("local-")) {
        const mapped=vaultData.idMap && vaultData.idMap[item.data.vehicle_id];
        if(!mapped) {
          item.status="Waiting for receiving";
          await encryptAndSave();
          continue;
        }
        item.data.vehicle_id=mapped;
      }

      const syncData = {...item.data, queued_at:item.created_at || null};
      const passwordGated=["account_registration_approve","account_registration_reject","staff_management_action","manager_management_action"].includes(item.operation_type);
      if(passwordGated && !manual){ item.status="Waiting for password confirmation (tap Sync Now)"; await encryptAndSave(); showQueue(); conflicted.push(item); continue; }
      if (item.operation_type === "account_registration_approve" ||
          item.operation_type === "account_registration_reject") {
        const password = window.prompt("Enter GM account password to confirm this account approval decision:");
        if (!password) { item.status="Waiting for GM password"; await encryptAndSave(); showQueue(); continue; }
        syncData._manager_password = password;
      }
      if (item.operation_type === "staff_management_action") {
        const managerPassword = window.prompt("Enter your staff-manager account password to confirm this staff change:");
        if (!managerPassword) { item.status="Waiting for manager password"; await encryptAndSave(); showQueue(); continue; }
        syncData._manager_password = managerPassword;
        if (item.data.action === "add_staff" || item.data.action === "reset_staff_password") {
          const newPassword = window.prompt(item.data.action === "add_staff" ? "Enter the new staff login password (minimum 8 characters):" : "Enter the new staff password (minimum 8 characters):");
          if (!newPassword || newPassword.length < 8) { item.status="Waiting for new staff password"; await encryptAndSave(); showQueue(); continue; }
          syncData._new_password = newPassword;
        }
      }
      if (item.operation_type === "manager_management_action") {
        const managerPassword = window.prompt("Enter your account password to confirm this manager change:");
        if (!managerPassword) { item.status="Waiting for manager password"; await encryptAndSave(); showQueue(); continue; }
        syncData._manager_password = managerPassword;
        if (item.data.action === "add_manager" || item.data.action === "reset_manager_password") {
          const newPassword = window.prompt("Enter the new manager account password (minimum 8 characters):");
          if (!newPassword || newPassword.length < 8) { item.status="Waiting for new manager password"; await encryptAndSave(); showQueue(); continue; }
          syncData._new_password = newPassword;
        }
      }

      item.status="Syncing";
      item.attempts=Number(item.attempts || 0)+1;
      item.last_attempt_at=new Date().toISOString();
      delete item.error;
      delete item.last_error;
      await encryptAndSave();
      showQueue();

      let response;
      try {
        // Fresh CSRF before every sync POST (cached shell has none).
        try{ const ping=await ipsFetchWithTimeout("/api/offline-ping",{credentials:"same-origin",cache:"no-store"},5000);
          if(ping.ok){ const pj=await ping.json().catch(()=>({}));
            if(pj.csrf_token){ let m=document.querySelector('meta[name="csrf-token"]');
              if(!m){m=document.createElement("meta");m.name="csrf-token";document.head.append(m);} m.content=pj.csrf_token; } }
        }catch(_){}
        const doPost=()=>ipsFetchWithTimeout("/api/offline-sync",{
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
        response=await doPost();
        if(response.status===403){
          const peek=await response.clone().json().catch(()=>({}));
          if(String(peek.code||peek.message||"").toLowerCase().includes("csrf")){
            const ping=await ipsFetchWithTimeout("/api/offline-ping",{credentials:"same-origin",cache:"no-store"},5000).catch(()=>null);
            if(ping&&ping.ok){const pj=await ping.json().catch(()=>({}));
              if(pj.csrf_token){let m=document.querySelector('meta[name="csrf-token"]');if(m)m.content=pj.csrf_token;}}
            response=await doPost();
          }
        }
      } catch(networkError) {
        item.status="Retry";
        item.error=(networkError && networkError.code==="sync_timeout")
          ? networkError.message
          : "Network connection interrupted. The operation remains safely queued; tap Retry Sync.";
        item.last_error=item.error;
        await encryptAndSave();
        showQueue();
        conflicted.push(item);
        continue;
      }

      let result={};
      try { result=await response.json(); } catch (_) {}

      if(!response.ok || !result.ok) {
        item.status=response.status===409 ? "Conflict" :
          response.status===401 ? "Waiting for online login" :
          result.code==="password_required" ? "Waiting for password confirmation (tap Sync Now)" :
          response.status===403 ? "Permission denied" : "Retry";
        item.error=result.message || "IPS could not sync this item yet. It stays saved on this phone; tap Retry Sync.";
        if(response.status===401) item.error="Online login expired. Log in again; this operation remains queued.";
        if(response.status===403 && result.code!=="password_required") item.error=result.message || "This account does not have permission for this operation. It stays saved on this phone.";
        item.last_error=item.error;
        if(response.status===401 || response.status===403) syncAuthorizationBlocked = true;
        await encryptAndSave();
        showQueue();
        if(response.status===409) { conflicted.push(item); continue; }
        if(response.status===401) throw new Error(item.error);
        if(response.status===403 || result.code==="password_required") { conflicted.push(item); continue; }
        continue;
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

      vaultData.queue=vaultData.queue.filter(row=>row.operation_id!==item.operation_id);
      await encryptAndSave();
      showVaultStatus();
      showQueue();
    }

    if(!vaultData.queue.length) {
      showMessage("All pending operations have been synced to the server.");
      try{ await refreshOfflineData(true); }
      catch(_){ showMessage("All pending operations synced. Refreshing saved data failed; tap Download / Refresh Data."); }
      return true;
    } else {
      const first=vaultData.queue.find(row=>row.error || row.last_error) || vaultData.queue[0];
      const reason=first ? syncItemReason(first) : "";
      showMessage("Pending work could not sync: "+reason+"."+
        " Open Pending Sync to fix, retry or delete the item.", "error");
      return false;
    }

  } catch(error) {
    if(error && (error.status===401 || error.status===403)) syncAuthorizationBlocked = true;
    showMessage("Sync: "+(error.message || "Retry required."));
    return false;
  } finally {
    busy=false;
    $("syncButton").disabled=false;
    $("syncButtonBottom").disabled=false;
  }
}


// Serialize sync across tabs for the same signed-in account. The Web Locks API
// releases the lock automatically if a tab closes or the callback throws.
async function syncQueue(manual=false) {
  if (!currentUsername) {
    showMessage("Please unlock the Offline Workspace first.");
    return false;
  }
  if (manual) syncAuthorizationBlocked = false;
  else if (syncAuthorizationBlocked) return false;
  if (navigator.locks && typeof navigator.locks.request === "function") {
    const lockName = "ips-offline-sync-v2:" + String(currentUsername).toLowerCase();
    try {
      return await navigator.locks.request(lockName, { mode: "exclusive", ifAvailable: true }, async lock => {
        if (!lock) {
          showMessage("Sync is already running in another IPS tab. Please wait.");
          return false;
        }
        return await syncQueueCore(manual);
      });
    } catch (error) {
      showMessage("Sync could not obtain the account sync lock. Your queue remains saved.");
      return false;
    }
  }
  // Older browsers retain the existing per-tab busy guard; no cross-tab
  // guarantee is claimed when Web Locks is unavailable.
  return await syncQueueCore(manual);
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
    const downloadResult=await downloadAllVehicles();
    const downloaded=downloadResult.vehicles;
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
    if(downloadResult.accessRevoked) {
      showMessage("Vehicle access changed on the server. Cached server vehicle records were removed. Pending offline operations remain saved.", "error");
    } else if(!silent) {
      showMessage("Vehicle records have been securely refreshed.");
    }
  } catch(error) {
    if(error && (error.status===401 || error.status===403)) syncAuthorizationBlocked = true;
    if(!silent) showMessage(error.message || "Refresh failed.");
    throw error;
  } finally {
    $("refreshButton").disabled=false;
  }
}

// Keep one decrypted vault writer active per browser profile. Separate tabs
// otherwise hold independent stale copies and whole-vault IndexedDB writes are
// last-writer-wins. The newest successful unlock wins; other tabs return to
// the PIN gate without deleting encrypted data or pending operations.
function announceVaultOpen() {
  const notice = {type:"ips-vault-open", at:Date.now()};
  try {
    if (sessionEventChannel) sessionEventChannel.postMessage(notice);
  } catch (_) {}
  try {
    localStorage.setItem("ips_session_event_v1", JSON.stringify(notice));
  } catch (_) {}
}

let ipsAuthBusy=false; let ipsFailCount=0;
async function unlockOrCreate() {
  // V57: every tap explains itself in the PIN card (lockMessage now
  // lives under the buttons) and the button shows it is working.
  // Nothing here may fail silently off-screen again.
  if(ipsAuthBusy) {
    showMessage("Please wait — checking your PIN…", "info");
    return;
  }
  const pin=$("offlinePin").value;
  const select=$("offlineAccountSelect");
  const enteredUsername=$("username").value.trim() ||
    (select && select.value ? select.value.trim() : "") ||
    signedInUsername();

  if(!enteredUsername) {
    showMessage("Choose your account first, then enter your PIN.", "error");
    return;
  }
  if(pin.length<6) {
    showMessage("Enter your offline PIN (at least 6 characters), then tap Unlock.", "error");
    return;
  }
  if(!crypto.subtle || !window.isSecureContext) {
    showMessage("HTTPS is required for secure encryption. Open IPS from the staging/live HTTPS address.", "error");
    return;
  }

  ipsAuthBusy=true;
  const unlockButton=$("unlockButton");
  const unlockLabel=unlockButton.textContent;
  unlockButton.disabled=true;
  unlockButton.textContent="Checking PIN…";

  try {
    let serverConfig=null;
    if(navigator.onLine) {
      try { serverConfig=await fetchBootstrap(); } catch (_) {}
    }

    currentUsername=serverConfig ? serverConfig.username : enteredUsername;
    if(!currentUsername) throw new Error("Please enter your IPS username.");

    if(serverConfig) {
      lockSessionUsername = currentUsername;
      rememberUsername(currentUsername);
      rememberSignedInUsername(currentUsername);
      applyLockUsername(currentUsername, true);
    }

    let record=await getVault(currentUsername);
    if(!record && !serverConfig){
      const names=await listVaultUsernames().catch(()=>[]);
      const match=names.find(n=>String(n).toLowerCase()===String(currentUsername).toLowerCase());
      if(match){ currentUsername=match; record=await getVault(match); }
    }
    if(!record && !serverConfig){
      // No vault for this account and no confirmed online session:
      // a PIN cannot be created here. Say exactly what to do.
      throw new Error(!navigator.onLine
        ? ("Offline setup is not done for " + currentUsername +
           " on this phone yet. Turn the internet ON, log in online as " +
           currentUsername + ", open menu \u2192 IPS WORKSPACE, create " +
           "your PIN and let the data download. After that, offline " +
           "will work.")
        : ("Log in online first as " + currentUsername +
           ", open menu \u2192 IPS WORKSPACE, then create your PIN " +
           "and let the data download."));
    }
    if(!record){
      const wrap=$("offlinePinConfirmWrap");
      if(wrap && wrap.hidden){ wrap.hidden=false;
        showMessage("New offline storage for " + currentUsername +
          ": type the same PIN again to confirm, then tap Create PIN & Download Data.", "info"); return; }
      if(wrap && $("offlinePinConfirm").value!==pin){
        showMessage("PINs do not match. Type the same PIN in both boxes.", "error"); return; }
    }
    let createdOfflineStorage = false;

    if(record) {
      const unlocked=await decryptVault(record,pin);
      currentFingerprint=record.fingerprint || null;
      currentKey=unlocked.key;
      currentSalt=unlocked.salt;
      vaultData=unlocked.data;
      if(serverConfig) vaultData.config=serverConfig;
      vaultData.queue=vaultData.queue || [];
      vaultData.vehicles=vaultData.vehicles || [];
      const recoveredQueueItems=recoverInterruptedQueue();
      if(recoveredQueueItems) await encryptAndSave();
    } else {
      if(!serverConfig) {
        throw new Error("Log in online first as " + currentUsername +
          ", then create your PIN and let the data download.");
      }
      createdOfflineStorage = true;
      currentFingerprint=null;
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

    await finishUnlock(serverConfig, createdOfflineStorage);
  } catch(error) {
    currentKey=null;
    currentSalt=null;
    vaultData=null;
    currentFingerprint=null;
    $("refreshButton").disabled=true;
    showMessage(
      error.name==="OperationError"
        ? ("Incorrect PIN for " + (currentUsername || "this account") +
           ". Use the PIN created for this account on this phone " +
           "(it is not your IPS password), or tap Forgot PIN? Reset " +
           "offline storage while online to create a new PIN.")
        : (error.message || "Secure storage could not be unlocked.")
    );
  } finally {
    ipsAuthBusy=false;
    unlockButton.disabled=false;
    // Restore the right label for the current state (Create PIN &
    // Download Data / Create PIN (internet needed) / Unlock).
    if ($("lockSection") && !$("lockSection").classList.contains("hidden")) {
      unlockButton.textContent=unlockLabel;
      refreshLockAccountState();
    }
  }
}

async function finishUnlock(serverConfig, createdOfflineStorage) {
  rememberUsername(currentUsername);
  if(!vaultData.idMap) vaultData.idMap={};
  $("workspace").classList.remove("hidden");
  $("lockSection").classList.add("hidden");
  $("offlinePin").value="";
  setupOptions();
  showVaultStatus();
  showQueue();
  if(new URLSearchParams(window.location.search).get("pending")==="1") openPendingSync();
  renderFeatureSnapshot();
  $("shortWaitingOfflineSection").hidden=!(featurePermission("operate") || featurePermission("view_all_vehicles"));
  $("shortWaitingForm").hidden=!featurePermission("operate");
  const ipsObserve = ipsCanObserve(config().role, featurePermission);
  $("vehicleObservationOfflineSection").hidden=!ipsObserve;
  $("vehicleObservationForm").hidden=!ipsObserve;
  $("parkingManualOfflineSection").hidden=!ipsObserve;
  $("parkingManualForm").hidden=!ipsObserve;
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
  window.dispatchEvent(new CustomEvent("ips-offline-v2-unlocked"));
  // Show the unlock banner once per unlock only; refresh/sync/render
  // cycles after it must never bring it back.
  if (!ipsUnlockMessageShown) {
    ipsUnlockMessageShown = true;
    if (createdOfflineStorage) {
      showMessage("First time setup complete for " + currentUsername + ". Data downloads automatically.");
    } else {
      showMessage("Secure offline storage unlocked successfully.");
    }
  }
  announceVaultOpen();
  updateFingerprintMenuButton();

  if(serverConfig && navigator.onLine) {
    // A refresh/sync failure here must never fail the unlock itself or
    // leave a half-locked workspace; recovery retries automatically.
    try {
      await refreshOfflineData(true);
      if(vaultData.queue.length) {
        const synced = await syncQueue();
        if (synced && !(vaultData.queue || []).length) await recoverWhenOnline();
      } else {
        await recoverWhenOnline();
      }
    } catch (_) {
      recoverWhenOnline();
    }
  }
}

async function unlockWithFingerprint() {
  // Same post-unlock path as PIN. Any failure leaves PIN unlock available.
  if (fingerprintBusy) return;
  if (!crypto.subtle || !window.isSecureContext) {
    showMessage("HTTPS is required for fingerprint unlock. Enter your PIN instead.", "error");
    return;
  }
  fingerprintBusy = true;
  const button = $("fingerprintUnlockButton");
  if (button) button.disabled = true;
  try {
    let serverConfig = null;
    if (navigator.onLine) {
      try { serverConfig = await fetchBootstrap(); } catch (_) {}
    }
    const selected = serverConfig ? serverConfig.username
      : $("username").value.trim();
    if (!selected) throw new Error("Choose your account first, then use fingerprint or enter your PIN.");
    if (serverConfig) {
      // Online, only the signed-in account can be unlocked on this device.
      lockSessionUsername = serverConfig.username;
      rememberUsername(serverConfig.username);
      applyLockUsername(serverConfig.username, true);
    }
    const record = await getVault(selected);
    if (!record || !record.fingerprint) {
      throw new Error("Fingerprint unlock is not set up for " + selected +
        ". Enter your PIN, then enable fingerprint unlock from the menu.");
    }
    if (!(await fingerprintPlatformAvailable())) {
      throw new Error("Fingerprint unlock is not supported on this device or browser. Enter your PIN instead.");
    }
    const meta = record.fingerprint;
    const prfOutput = await prfOutputFromAssertion(
      fromBase64(meta.credentialId), fromBase64(meta.prfSalt)
    );
    const kek = await prfKek(prfOutput);
    const rawVaultKey = await crypto.subtle.decrypt(
      {name: "AES-GCM", iv: fromBase64(meta.wrapIv)}, kek,
      fromBase64(meta.wrappedKey)
    );
    const key = await crypto.subtle.importKey(
      "raw", rawVaultKey, {name: "AES-GCM", length: 256}, true,
      ["encrypt", "decrypt"]
    );
    const unlocked = await decryptVaultWithKey(record, key);
    currentUsername = selected;
    currentFingerprint = meta;
    currentKey = unlocked.key;
    currentSalt = unlocked.salt;
    vaultData = unlocked.data;
    if (serverConfig) vaultData.config = serverConfig;
    vaultData.queue = vaultData.queue || [];
    vaultData.vehicles = vaultData.vehicles || [];
    const recoveredQueueItems = recoverInterruptedQueue();
    if (recoveredQueueItems) await encryptAndSave();
    await finishUnlock(serverConfig, false);
  } catch (error) {
    currentKey = null;
    currentSalt = null;
    vaultData = null;
    currentFingerprint = null;
    showMessage((error && error.message) ||
      "Fingerprint unlock failed or was cancelled. Enter your PIN instead.", "error");
  } finally {
    fingerprintBusy = false;
    if (button) button.disabled = false;
  }
}

async function resetOfflineStorage() {
  if (pinResetBusy) return;
  const pin = $("offlinePin").value;
  if (pin.length < 6) {
    showMessage("Enter a new PIN of at least 6 characters first, then tap Forgot PIN? Reset offline storage.");
    return;
  }
  if (!crypto.subtle || !window.isSecureContext) {
    showMessage("HTTPS is required for secure encryption.");
    return;
  }
  if (!navigator.onLine) {
    showMessage("Forgot PIN reset needs internet. Log in online first, then reset offline storage.");
    return;
  }
  pinResetBusy = true;
  $("unlockButton").disabled = true;
  const resetButton = $("resetOfflineStorageButton");
  if (resetButton) resetButton.disabled = true;
  try {
    let serverConfig = null;
    try { serverConfig = await fetchBootstrap(); } catch (_) {}
    if (!serverConfig || !serverConfig.username) {
      showMessage("Please log in online first, then tap Forgot PIN? Reset offline storage. If you forgot your IPS password, use Forgot Password on the online login page first, then reset your PIN here.");
      return;
    }
    const username = serverConfig.username;
    rememberUsername(username);
    applyLockUsername(username, true);
    const confirmed = window.confirm(
      "Reset offline storage for " + username + " on this phone?\n\n" +
      "This deletes the encrypted offline data and any pending " +
      "unsynced operations saved on this phone. They cannot be recovered.\n\n" +
      "Fingerprint unlock for this account will also be removed.\n\n" +
      "Fresh offline storage will be created with the PIN you just " +
      "entered, and the latest data will be downloaded."
    );
    if (!confirmed) return;
    // Deletes only this account's vault, including its fingerprint
    // metadata; other accounts on this phone are untouched.
    currentFingerprint = null;
    await deleteVault(username);
    // Record is now absent, so unlockOrCreate creates fresh storage with
    // the entered PIN and downloads fresh data while online.
    await unlockOrCreate();
  } catch (error) {
    showMessage(error.message || "Offline storage could not be reset.");
  } finally {
    pinResetBusy = false;
    $("unlockButton").disabled = false;
    if (resetButton) resetButton.disabled = false;
  }
}

function scheduleAutoReturnOnline(message) {
  if(ipsAutoReturning || ipsAutoReturnTimer) return;
  hideWorkspaceMessage();
  updateConnection(true);
  showMessage(message || "Back online — synced. Opening online IPS…", "success");
  ipsAutoReturnTimer=setTimeout(async ()=>{
    ipsAutoReturnTimer=null;
    // Do NOT re-check navigator.onLine here: on the phone it flapped
    // false 800ms after a successful ping, cancelling the return and
    // stranding the user on the PIN page while ONLINE. A real offline
    // event clears this timer; otherwise confirm with one last ping.
    try {
      const controller = ("AbortController" in window) ? new AbortController() : null;
      const t = controller ? setTimeout(()=>controller.abort(), 1500) : null;
      const res = await fetch("/api/offline-ping", {
        credentials: "same-origin", cache: "no-store",
        signal: controller ? controller.signal : undefined
      });
      if (t) clearTimeout(t);
      if (!res.ok && res.status !== 401) throw new Error("ping failed");
      ipsNotePingOk();
    } catch (_) {
      // Server unreachable again: keep the offline-period flag and let
      // the 2-second recovery ping retry the whole return. Badge is
      // not flipped on this single failure.
      ipsWasOffline=true;
      ipsRememberOfflinePeriod();
      return;
    }
    ipsAutoReturning=true;
    // V40: show navy splash for the return, but if the server/navigation
    // hangs (splash stuck 30s+ in Aamir's video) recover in 8s: hide the
    // splash, unlock auto-return and let the recovery ping retry.
    try {
      let sp=document.getElementById("ipsReturnSplash");
      if(!sp){sp=document.createElement("div");sp.id="ipsReturnSplash";
        sp.setAttribute("role","status");
        sp.style.cssText="position:fixed;inset:0;z-index:3000;background:#123b63;color:#fff;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:14px;font-family:Arial,sans-serif;text-align:center;padding:20px";
        sp.innerHTML='<div style="font-size:22px;font-weight:800">Vehicle Tracking System</div><div class="ips-spinner ips-spinner-large" aria-hidden="true"></div><div style="font-size:15px;font-weight:700">Opening online IPS…</div>';
        document.body.appendChild(sp);}
      sp.style.display="flex";
      setTimeout(()=>{ if(document.getElementById("ipsReturnSplash")){
        sp.remove(); ipsAutoReturning=false; ipsWasOffline=true;
        ipsRememberOfflinePeriod();
        showMessage("Server is slow. Still opening online IPS, or tap Back to Online IPS to retry.","error");
      }},8000);
    } catch(_){}
    ipsWasOffline=false;
    ipsForgetOfflinePeriod();
    // Grace flag: the online dashboard must not bounce straight back to
    // the PIN shell while Wi-Fi/server are still settling (first pings
    // can fail for a few seconds after return). The explicit
    // ips_online=1 target also tells the service worker this navigation
    // must reach the network, never the cached offline shell.
    try { localStorage.setItem("ips_just_returned_online_v1", String(Date.now())); } catch (_) {}
    try { sessionStorage.setItem("ips_just_returned_online_v1", String(Date.now())); } catch (_) {}
    window.location.replace("/?ips_online=1");
  }, 150);
}

async function recoverWhenOnline() {
  if (recoveryBusy || ipsAutoReturning) return;
  // Already online, unlocked and nothing pending: stay in the workspace.
  if (!ipsWasOffline && (!currentKey || !vaultData)) {
    // Opened while online and still locked: stay on the PIN page so the
    // user can unlock / reset PIN / download data. No auto-bounce.
    updateConnection();
    return;
  }
  if (!ipsWasOffline && currentKey && vaultData && !(vaultData.queue || []).length) {
    updateConnection();
    return;
  }
  recoveryBusy = true;
  const controller = ("AbortController" in window) ? new AbortController() : null;
  const pingTimeout = controller ? setTimeout(()=>controller.abort(), 1500) : null;
  try {
    const pingResponse = await fetch("/api/offline-ping", {
      credentials: "same-origin",
      cache: "no-store",
      signal: controller ? controller.signal : undefined
    });
    ipsNotePingOk();  // server reachable, even if session expired
    if (pingResponse.status === 401) {
      if (ipsWasOffline && !ipsLockedManualStay()) {
        // Internet is back but the online session expired: go to the
        // online login page automatically, no manual refresh.
        scheduleAutoReturnOnline("Back online. Opening online IPS login…");
        return;
      }
      if (!onlineSessionExpired) {
        showMessage("Your online IPS session has expired. Offline PIN access remains available; log in online again before syncing pending operations.", "error");
        onlineSessionExpired = true;
      }
      return;
    }
    if (!pingResponse.ok) { ipsNotePingFailure(); return; }
    onlineSessionExpired = false;
    const ping = await pingResponse.json();
    if (ping.csrf_token) {
      let csrfMeta = document.querySelector('meta[name="csrf-token"]');
      if (!csrfMeta) {
        csrfMeta = document.createElement("meta");
        csrfMeta.name = "csrf-token";
        document.head.appendChild(csrfMeta);
      }
      csrfMeta.content = ping.csrf_token;
    }

    // The queue is encrypted. Do not redirect to the online dashboard while the
    // vault is locked: the user must unlock it so pending work can be inspected
    // and synchronized before leaving the offline workspace.
    if (!currentKey || !vaultData) {
      if (ipsWasOffline && !ipsLockedManualStay()) {
        scheduleAutoReturnOnline("Back online. Opening online IPS…");
      } else if (ipsLockedManualStay()) {
        ipsWasOffline = false;
        ipsForgetOfflinePeriod();
        updateConnection(true);
      } else {
        showMessage("Internet restored. Unlock your encrypted offline workspace to sync pending operations before returning online.");
      }
      return;
    }

    if (currentUsername && ping.username !== currentUsername) {
      lockForAccountSwitch();
      return;
    }

    if (currentKey && vaultData) {
      if ((vaultData.queue || []).length) {
        if (syncAuthorizationBlocked) {
          if (ipsWasOffline) {
            ipsStorePendingNotice();
            scheduleAutoReturnOnline("Back online. Opening online IPS\u2026");
          }
          return;
        }
        const serverConfig = await Promise.race([
          fetchBootstrap(),
          new Promise(resolve=>setTimeout(()=>resolve(null), 2500))
        ]);
        if (!serverConfig || serverConfig.username !== currentUsername) {
          if (ipsWasOffline) {
            ipsStorePendingNotice();
            scheduleAutoReturnOnline("Back online. Opening online IPS\u2026");
          } else {
            showMessage("Please verify your IPS account before syncing.");
          }
          return;
        }
        vaultData.config = serverConfig;
        const onlyConflicts=(vaultData.queue || []).every(row=>
          row.status==="Conflict" || row.status==="Permission denied");
        // Cap the sync attempt at 5s: a stuck/slow sync must never strand
        // the user in the offline workspace after internet returns.
        const synced = onlyConflicts ? false : await Promise.race([
          syncQueue(),
          new Promise(resolve=>setTimeout(()=>resolve(false), 5000))
        ]);
        if (!synced || (vaultData.queue || []).length) {
          updateConnection(true);
          ipsStorePendingNotice();
          if (ipsWasOffline) {
            // Internet is back: ALWAYS return to the original online
            // dashboard/menu, even if pending sync failed. The queue
            // stays encrypted on this phone; the online badge/banner
            // shows the pending count + reason, tap opens Pending Sync.
            scheduleAutoReturnOnline("Back online. Opening online IPS\u2026 Pending sync: "+
              (vaultData.queue || []).length);
            return;
          }
          const first=(vaultData.queue || []).find(row=>row.error || row.last_error);
          const reason=first ? syncItemReason(first) : "waiting to sync";
          const noticeKey=first ? first.operation_id+":"+reason : "";
          if(window.__ipsConflictNoticeKey!==noticeKey) {
            window.__ipsConflictNoticeKey=noticeKey;
            showMessage("Back online, but pending work could not sync: "+reason+
              ". It stays saved on this phone. Tap this message or the badge to open Pending Sync to fix, retry or delete it.", "error");
          }
          return;
        }
        ipsClearPendingNotice();
      } else if (ipsWasOffline) {
        // V25: ping confirmed online and queue is empty -- return
        // immediately. The old heavy data refresh here kept the badge
        // OFFLINE / shell on screen for ~11s in Aamir's video; the
        // online dashboard loads fresh data itself.
      }
    }
    updateConnection(true);
    if (ipsWasOffline) {
      scheduleAutoReturnOnline("Back online — synced. Opening online IPS…");
    }
  } catch (error) {
    if (error && (error.status===401 || error.status===403)) syncAuthorizationBlocked = true;
    // Only a genuinely unreachable server counts as still-offline; do
    // not flip the badge OFFLINE for other recovery errors.
    if (!navigator.onLine || (error && error.name === "AbortError") ||
        (error && error instanceof TypeError)) {
      // Two consecutive failures (or the offline event) flip the badge;
      // a single failed ping while returning online must not flap it.
      ipsNotePingFailure();
    }
    // Keep the offline workspace open while the server is unreachable.
    // The 2-second ping retries automatically when internet returns.
  } finally {
    if (pingTimeout) clearTimeout(pingTimeout);
    recoveryBusy = false;
  }
}

function start() {
  // V25 dedupe guard for shells cached before this fix: remove the
  // server-injected online bell and any duplicate PIN-confirm block
  // so labels/buttons never appear twice.
  document.querySelectorAll("#ips-notification-root").forEach(node=>node.remove());
  document.querySelectorAll("#offlinePinConfirmWrap").forEach((node,index)=>{
    if(index>0) node.remove();
  });
  const splash=$("ipsSplash");
  if(splash){splash.hidden=true;splash.remove();}
  document.body.style.background="";document.documentElement.style.background="";
  // V40: PIN fields start readonly so Chrome autofill/password
  // suggestion never attaches; first tap makes them editable.
  ["offlinePin","offlinePinConfirm"].forEach(id=>{
    const el=$(id); if(!el) return;
    const unlock=()=>{el.removeAttribute("readonly");ipsPinInteracted=true;};
    el.addEventListener("pointerdown",unlock);
    el.addEventListener("focus",unlock);
    el.addEventListener("input",()=>{ipsPinInteracted=true;});
  });
  ["username","offlineAccountSelect"].forEach(id=>{
    const el=$(id); if(!el) return;
    el.addEventListener("pointerdown",()=>{
      ipsPinInteracted=true;
      // V57: username is readonly until tapped, so Chrome's saved
      // password popup cannot fill/change it (or the PIN). A
      // confirmed signed-in account stays readonly.
      if(id==="username" && !lockSessionUsername) {
        el.dataset.ipsUserTouched="1";
        el.removeAttribute("readonly");
      }
    });
    el.addEventListener("focus",()=>{ipsPinInteracted=true;});
  });
  updateConnection();
  prefillLockUsername();

  // A logout in another same-origin IPS tab must immediately hide decrypted
  // workspace data. This deliberately keeps the encrypted IndexedDB vault and
  // pending operations intact, and the PIN gate still supports offline access.
  const handleRemoteSessionEvent = event => {
    const notice = event && event.data;
    if (!notice || typeof notice !== "object" ||
        !["ips-logout", "ips-vault-open"].includes(notice.type) ||
        !Number.isSafeInteger(notice.at) || notice.at <= 0 ||
        notice.at > Date.now() + 5 * 60 * 1000) return;
    // Repeated valid notices are harmless: once locked, no decrypted key/data
    // remains for this handler to clear again. Older logout notices are kept
    // valid so a suspended tab still locks after it resumes.
    if (currentKey && vaultData) {
      const message = notice.type === "ips-logout"
        ? "Your IPS session was signed out in another tab. The encrypted offline data and pending queue remain saved. Enter your IPS username and PIN to continue offline."
        : "The Offline Workspace was unlocked in another tab. This tab is locked to prevent concurrent edits from overwriting saved changes. The encrypted data and pending queue remain saved.";
      clearUnlockedWorkspace(message);
    }
  };
  const openSessionEventChannel = () => {
    if (!("BroadcastChannel" in window) || sessionEventChannel) return;
    try {
      sessionEventChannel = new BroadcastChannel("ips-session-events-v1");
      sessionEventChannel.addEventListener("message", handleRemoteSessionEvent);
    } catch (_) {
      sessionEventChannel = null;
    }
  };
  openSessionEventChannel();
  // pagehide also fires when the browser places this document in BFCache.
  // Recreate the channel on pageshow so cross-tab logout and single-writer
  // notices continue to work after a BFCache restoration.
  window.addEventListener("pagehide", () => {
    if (sessionEventChannel) {
      try { sessionEventChannel.close(); } catch (_) {}
      sessionEventChannel = null;
    }
  });
  window.addEventListener("pageshow", () => {
    openSessionEventChannel();
    updateConnection();
    recoverWhenOnline();
  });
  window.addEventListener("storage", event => {
    if (event.key !== "ips_session_event_v1" || !event.newValue) return;
    try { handleRemoteSessionEvent({data:JSON.parse(event.newValue)}); } catch (_) {}
  });

  window.addEventListener("online",()=>{
    hideWorkspaceMessage();
    // Badge flips ONLINE immediately on the online event; the 1s ping
    // then confirms and drives sync + auto-return.
    updateConnection(true);
    if (!$("workspace") || $("workspace").classList.contains("hidden")) {
      prefillLockUsername();
    }
    recoverWhenOnline();
  });
  window.setInterval(recoverWhenOnline, 1000);
  // Reload / pull-refresh after an offline period: check right away,
  // not up to 2 seconds later. If the flag is set and ping confirms
  // online, recoverWhenOnline returns to '/' without PIN entry, even
  // though the reload locked the vault.
  recoverWhenOnline();
  window.addEventListener("offline",()=>{
    // Net drop while unlocked must NOT lock the workspace: only the
    // badge flips to OFFLINE and work continues; sync resumes later.
    ipsWasOffline=true;
    ipsRememberOfflinePeriod();
    ipsLastPingOkAt=0;
    if(ipsAutoReturnTimer){ clearTimeout(ipsAutoReturnTimer); ipsAutoReturnTimer=null; }
    updateConnection(false);
    if (!$("workspace") || $("workspace").classList.contains("hidden")) {
      // Net is gone: no confirmed session, so each person can select
      // their own account saved on this phone and enter their PIN.
      lockSessionUsername = null;
      const field = $("username");
      if (field && field.value.trim()) applyLockUsername(field.value.trim(), false);
      refreshLockAccountState();
    }
  });
  document.addEventListener("visibilitychange",()=>{
    if(!document.hidden){ updateConnection(); recoverWhenOnline(); }
  });
  window.addEventListener("pagehide",()=>{
    stopOfflineBarcodeScanner();
    // Leaving for the online dashboard (auto-return) is not a lock
    // event, and a reload after an offline period keeps the persisted
    // offline-period flag so recovery still returns online instead of
    // demanding the PIN again while ONLINE.
    if (ipsAutoReturning || ipsAutoReturnTimer) return;
    if(currentKey && vaultData) {
      clearUnlockedWorkspace("Offline workspace locked after leaving this page. Enter your IPS username and PIN to unlock again.");
    }
  });
  window.addEventListener("focus",()=>{
    updateConnection();
    recoverWhenOnline();
  });

  if(!("indexedDB" in window) || !crypto.subtle || !window.isSecureContext) {
    showMessage("HTTPS and secure browser storage are required.");
    return;
  }

  openDatabase().then(database=>{
    db=database;
    document.addEventListener("click",event=>{
      if (event.target.closest && event.target.closest("#menuOnlineBtn")) {
        ipsWasOffline=false;
        ipsForgetOfflinePeriod();
      }
    });
    $("unlockButton").addEventListener("click",unlockOrCreate);
    $("ipsConnectionBadge")?.addEventListener("click",()=>{
      if(vaultData && (vaultData.queue || []).length) openPendingSync();
    });
    $("message")?.addEventListener("click",event=>{
      if(vaultData && (vaultData.queue || []).length &&
         /Pending Sync|pending work could not sync/i.test(event.currentTarget.textContent || "")) {
        openPendingSync();
      }
    });
    $("ipsOfflineBell")?.addEventListener("click",()=>{
      const target=$("phase5NotificationsSection");
      if(!target) return;
      if(window.IPSOfflineShell && window.IPSOfflineShell.activateFor) {
        window.IPSOfflineShell.activateFor(target);
      }
      target.scrollIntoView({block:"start"});
    });
    $("resetOfflineStorageButton")?.addEventListener("click",resetOfflineStorage);
    $("fingerprintUnlockButton")?.addEventListener("click",unlockWithFingerprint);
    // Delegated: buildOfflineCornerMenu rewrites the menu panel HTML on
    // first unlock, which would drop a directly bound listener.
    document.addEventListener("click",event=>{
      if (!event.target.closest || !event.target.closest("#menuFingerprintBtn")) return;
      const menu = $("offlineCornerMenu");
      if (menu) menu.open = false;
      if (window.IPSOfflineShell && window.IPSOfflineShell.unlockMenuScroll) window.IPSOfflineShell.unlockMenuScroll(false);
      enableFingerprintUnlock();
    });
    $("offlineAccountSelect")?.addEventListener("change",event=>{
      if (lockSessionUsername) {
        // Online, selection stays locked to the signed-in account.
        event.target.value = lockSessionUsername;
        return;
      }
      const chosen = event.target.value;
      if (chosen) {
        applyLockUsername(chosen, false);
        rememberUsername(chosen);
      }
      if ($("offlinePin")) $("offlinePin").value = "";
      refreshLockAccountState();
    });
    $("username")?.addEventListener("change",()=>{
      if (!lockSessionUsername) refreshLockAccountState();
    });
    // Database is ready: list device accounts, first-time guidance and
    // fingerprint availability, then confirm the online session account.
    refreshLockAccountState();
    prefillLockUsername();
    $("refreshButton").addEventListener("click",()=>refreshOfflineData());
    $("syncButton").addEventListener("click",()=>syncQueue(true));
    $("syncButtonBottom").addEventListener("click",()=>syncQueue(true));
    $("searchButton").addEventListener("click",searchVehicles);
    $("searchMode")?.addEventListener("change",searchVehicles);
    $("startOfflineBarcodeButton")?.addEventListener("click",startOfflineBarcodeScanner);
    $("stopOfflineBarcodeButton")?.addEventListener("click",stopOfflineBarcodeScanner);
    $("searchOfflineBarcodeButton")?.addEventListener("click",()=>searchCachedValue($("offlineBarcodeValue").value));
    $("deliveryOfflineBarcodeButton")?.addEventListener("click",()=>openDeliveryFromScan($("offlineBarcodeValue").value));
    $("scanAddNewButton")?.addEventListener("click",()=>openReceivingFromScan(lastScannedValue || $("offlineBarcodeValue").value));
    $("scanDeliveryButton")?.addEventListener("click",()=>openDeliveryFromScan(lastScannedValue || $("offlineBarcodeValue").value));
    $("scanSearchButton")?.addEventListener("click",()=>searchCachedValue(lastScannedValue || $("offlineBarcodeValue").value));
    $("backToScannerButton")?.addEventListener("click",()=>{
      const target=$("phase6ScannerSection");
      if(window.IPSOfflineShell && window.IPSOfflineShell.activateFor && target) {
        window.IPSOfflineShell.activateFor(target);
      }
      if(target) target.scrollIntoView({block:"start"});
    });
    $("receiveOfflineBarcodeButton")?.addEventListener("click",()=>openReceivingFromScan($("offlineBarcodeValue").value));
    $("offlineBarcodeValue")?.addEventListener("keydown",e=>{
      if(e.key==="Enter") { e.preventDefault(); showScannerChoices($("offlineBarcodeValue").value); }
    });
    $("searchOfflinePlateButton")?.addEventListener("click",()=>{
      const number=$("offlinePlateNumber").value.trim();
      const code=$("offlinePlateCode").value.trim();
      if(!number) { showMessage("Enter the number plate."); return; }
      searchCachedValue(code ? code+number : number);
    });
    $("runOfflineReportButton")?.addEventListener("click",renderPhase6Reports);
    $("exportOfflineReportButton")?.addEventListener("click",()=>exportOfflineReportCsv("daily"));
    $("exportOfflineMonthlyReportButton")?.addEventListener("click",()=>exportOfflineReportCsv("monthly"));
    $("printOfflineReportButton")?.addEventListener("click",printOfflineReport);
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
    if($("vo_observation_type")){$("vo_observation_type").addEventListener("change",ipsToggleObservationType);ipsToggleObservationType();}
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
