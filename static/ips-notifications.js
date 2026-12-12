(function () {
  "use strict";
  const root = document.getElementById("ips-notification-root");
  if (!root) return;
  const bell = document.getElementById("ips-notification-bell");
  const panel = document.getElementById("ips-notification-panel");
  const close = document.getElementById("ips-notification-close");
  const readAll = document.getElementById("ips-notification-read-all");
  const items = document.getElementById("ips-notification-items");
  const count = document.getElementById("ips-notification-count");
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || "";
  let knownIds = new Set();
  let initialized = false;
  let busy = false;

  function formatDate(value) {
    try { return new Date(value).toLocaleString(); } catch (_) { return ""; }
  }
  function showToast(notification) {
    let toast = document.getElementById("ips-notification-toast");
    if (!toast) {
      toast = document.createElement("div");
      toast.id = "ips-notification-toast";
      toast.style.cssText = "position:fixed;z-index:99991;right:16px;bottom:18px;max-width:min(360px,calc(100vw - 32px));background:#102b46;color:#fff;padding:13px 16px;border-radius:10px;box-shadow:0 6px 22px #0004;font:13px Arial,sans-serif";
      document.body.appendChild(toast);
    }
    toast.replaceChildren();
    const heading = document.createElement("strong");
    heading.textContent = notification.title || "IPS update";
    const body = document.createElement("div");
    body.style.marginTop = "4px";
    body.textContent = notification.message || "";
    toast.append(heading, body);
    window.clearTimeout(toast._hideTimer);
    toast._hideTimer = window.setTimeout(() => toast.remove(), 6500);
  }
  function setCount(value) {
    const n = Number(value || 0);
    count.textContent = n > 99 ? "99+" : String(n);
    count.hidden = n < 1;
  }
  async function markRead(id) {
    try {
      await fetch("/api/notifications/" + encodeURIComponent(id) + "/read", {
        method: "POST", credentials: "same-origin", headers: {"X-CSRF-Token": csrf}
      });
    } catch (_) {}
  }
  function render(data) {
    const notifications = Array.isArray(data.notifications) ? data.notifications : [];
    setCount(data.unread_count);
    if (!notifications.length) {
      items.innerHTML = '<p class="ips-notice-empty">No notifications yet.</p>';
      return;
    }
    items.replaceChildren();
    notifications.forEach((n) => {
      const row = document.createElement("div");
      row.className = "ips-notice" + (n.is_read ? "" : " unread");
      const title = document.createElement("strong");
      title.textContent = n.title || "IPS update";
      const message = document.createElement("div");
      message.textContent = n.message || "";
      const date = document.createElement("small");
      date.textContent = formatDate(n.created_at);
      row.append(title, message, date);
      row.addEventListener("click", async () => {
        if (!n.is_read) await markRead(n.id);
        if (n.action_url && n.action_url.startsWith("/")) window.location.assign(n.action_url);
        else load();
      });
      items.appendChild(row);
    });
  }
  async function load() {
    if (busy) return;
    busy = true;
    try {
      const response = await fetch("/api/notifications", {credentials: "same-origin", cache: "no-store"});
      if (response.status === 401) return;
      if (!response.ok) throw new Error("Notification request failed");
      const data = await response.json();
      const current = new Set((data.notifications || []).map((n) => String(n.id)));
      if (initialized) {
        (data.notifications || []).forEach((n) => {
          if (!knownIds.has(String(n.id)) && !n.is_read) {
            showToast(n);
            if ("Notification" in window && Notification.permission === "granted") {
              try { new Notification(n.title || "IPS update", {body: n.message || ""}); } catch (_) {}
            }
          }
        });
      }
      knownIds = current;
      initialized = true;
      render(data);
    } catch (_) {
      if (!initialized) items.innerHTML = '<p class="ips-notice-empty">Notifications are temporarily unavailable.</p>';
    } finally { busy = false; }
  }
  bell.addEventListener("click", () => {
    panel.hidden = !panel.hidden;
    if (!panel.hidden) load();
  });
  close.addEventListener("click", () => { panel.hidden = true; });
  readAll.addEventListener("click", async () => {
    try {
      await fetch("/api/notifications/read-all", {
        method: "POST", credentials: "same-origin", headers: {"X-CSRF-Token": csrf}
      });
      await load();
    } catch (_) {}
  });
  document.addEventListener("click", (event) => {
    if (!panel.hidden && !root.contains(event.target)) panel.hidden = true;
  });
  load();
  window.setInterval(load, 30000);
})();
