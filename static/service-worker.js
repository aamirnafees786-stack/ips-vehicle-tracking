/* IPS service worker: preserve the established legacy offline workspace while
 * adding the isolated, sanitized Offline Workspace v2 shell. Never cache API
 * responses, authenticated route HTML, CSRF tokens, or user records.
 */
"use strict";

// Keep the existing legacy PWA cache name and asset inventory so an update to
// this worker does not remove the already-installed offline workspace.
const CACHE_NAME = "ips-pwa-v8-offline-phase7";
const OFFLINE_PAGE = "/static/offline-work.html";
const OFFLINE_ASSETS = [
  "/static/offline.html",
  "/static/offline-work.html",
  "/static/offline-work.js",
  "/static/manifest.webmanifest",
  "/static/ips_logo.png",
  "/static/ips-confirmations.js",
  "/static/ips-damage-marking.js",
  "/static/ips-notifications.js",
  "/static/vehicle-damage-multiview.png",
  "/static/icons/ips-180.png",
  "/static/icons/ips-192.png",
  "/static/icons/ips-512.png"
];

const V2_CACHE_NAME = "ips-offline-v2-shell-20261221-v42";
const V2_SHELL_URLS = [
  "/static/offline-work-v2.js?v=20261221-v42",
  "/static/offline-work-v2-shell.js?v=20261221-v42"
];

/* V41 startup splash (Aamir: online app open hi nahi hoti, seedha
 * offline workplace page open hota hai, 3 bar try kia).
 * Root cause: the online navigation raced the network for only 4s;
 * a slow/waking Render server lost the race and the SW served the
 * cached offline PIN shell even though the phone was ONLINE. The
 * login page's own connection script then also redirected to PIN
 * after two slow pings. Fix: when the phone is online, NEVER serve
 * the offline PIN shell for a normal navigation. Paint this navy
 * splash (spinner, no white/navy blank) within ~1.2s, poll the
 * server, and go to the real online page (login first when logged
 * out) as soon as it answers. Offline PIN only when the device is
 * actually offline, or the user taps Open Offline Workspace. */
const IPS_STARTUP_HTML = `<!DOCTYPE html>
<html lang="en" style="background:#102b46"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#102b46"><title>IPS Vehicle Tracking</title>
<style>html,body{background:#102b46!important;margin:0;padding:0}
body{font-family:Arial,sans-serif;color:#fff;min-height:100vh;display:flex;
flex-direction:column;align-items:center;justify-content:center;gap:14px;
text-align:center;padding:20px;box-sizing:border-box}
img{width:92px;height:92px;object-fit:contain;background:#fff;border-radius:18px;padding:8px}
.t{font-size:22px;font-weight:800}.s{font-size:12px;letter-spacing:1.6px;opacity:.85}
.l{font-size:15px;font-weight:700}
@keyframes ips-spin{to{transform:rotate(360deg)}}
.sp{width:44px;height:44px;border-radius:50%;box-sizing:border-box;
border:5px solid rgba(255,255,255,.35);border-top-color:#fff;
border-right-color:#7fd6a4;animation:ips-spin .7s linear infinite}
#slow{display:none;max-width:320px;font-size:14px;line-height:1.5}
#slow button{display:block;width:100%;margin-top:12px;padding:13px;border:0;
border-radius:10px;background:#246b37;color:#fff;font-size:15px;font-weight:800}
</style></head><body>
<img src="/static/ips_logo.png" alt="IPS logo">
<div class="t">Vehicle Tracking System</div>
<div class="s">INTEGRATED PARKING SERVICES \u00b7 UAE</div>
<div class="sp" role="status" aria-label="Loading"></div>
<div class="l" id="msg">Loading\u2026</div>
<div id="slow">Server is starting, please wait\u2026
<button type="button" id="goOffline">Open Offline Workspace</button></div>
<script>
(function(){
  /* V42 splash-loop fix (Aamir video: Loading splash 56s,
     disappears/reappears, never login, net ON). Root cause: ping
     answered (401, no DB) -> splash sent browser to /?ips_start=1
     -> real page was slow/502 -> SW served splash AGAIN -> ping
     answered again -> loop forever. Now: splash lives max 5s,
     then force-navigates to /?ips_start=1 which the SW passes
     straight to the network (never splash again). Attempt count
     in sessionStorage: a second splash in the same tab goes
     direct to the network immediately, no polling loop. */
  var target = window.location.pathname + window.location.search;
  if (target.indexOf("ips_start=1") === -1)
    target += (target.indexOf("?") === -1 ? "?" : "&") + "ips_start=1";
  var attempts = 1;
  try {
    attempts = (parseInt(sessionStorage.getItem(
      "ips_start_attempts_v42") || "0", 10) || 0) + 1;
    sessionStorage.setItem("ips_start_attempts_v42", String(attempts));
  } catch (_) {}
  var done = false;
  function go(){ if(!done){ done = true;
    window.location.replace(target); } }
  function goOffline(){ if(!done){ done = true;
    window.location.replace("/offline-work-v2"); } }
  document.getElementById("goOffline").addEventListener("click", goOffline);
  window.addEventListener("offline", goOffline);
  if (!navigator.onLine) { goOffline(); return; }
  /* Second splash in this tab = previous force-navigation came
     back here. Do not poll again: direct network, bounded. */
  if (attempts >= 2) { setTimeout(go, 300); return; }
  /* Hard deadline: max 5s on splash, then force the real page. */
  setTimeout(go, 5000);
  setTimeout(function(){
    if (!done) document.getElementById("slow").style.display = "block";
  }, 3000);
  var started = Date.now();
  function poll(){
    if (done) return;
    if (!navigator.onLine) { goOffline(); return; }
    if (Date.now() - started >= 5000) { go(); return; }
    var ctl = ("AbortController" in window) ? new AbortController() : null;
    var timer = ctl ? setTimeout(function(){ ctl.abort(); }, 2500) : null;
    fetch("/api/offline-ping", {credentials:"same-origin", cache:"no-store",
      signal: ctl ? ctl.signal : undefined}).then(function(r){
      if (timer) clearTimeout(timer);
      /* Any real answer incl. 401 (login required) = server up:
         go to the real page ONCE. ips_start bypasses the splash
         in the SW, so a 401 can never bounce back here. */
      if (r.status < 500) go();
      else if (!done) setTimeout(poll, 800);
    }).catch(function(){
      if (timer) clearTimeout(timer);
      if (!navigator.onLine) goOffline();
      else if (!done) setTimeout(poll, 800);
    });
  }
  poll();
})();
<\/script></body></html>`;
function ipsStartupResponse() {
  return new Response(IPS_STARTUP_HTML, {
    status: 200,
    headers: { "Content-Type": "text/html; charset=utf-8",
               "Cache-Control": "no-store" }
  });
}

/* V42: shown only if the forced ips_start navigation itself fails
 * at network level. Static page, NO polling script, so it can
 * never loop back into the splash. User taps Retry or Offline. */
const IPS_STARTUP_ERROR_HTML = `<!DOCTYPE html>
<html lang="en" style="background:#102b46"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#102b46"><title>IPS Vehicle Tracking</title>
<style>html,body{background:#102b46!important;margin:0;padding:0}
body{font-family:Arial,sans-serif;color:#fff;min-height:100vh;display:flex;
flex-direction:column;align-items:center;justify-content:center;gap:14px;
text-align:center;padding:20px;box-sizing:border-box}
.t{font-size:22px;font-weight:800}
a{display:block;width:100%;max-width:320px;padding:13px;border-radius:10px;
background:#246b37;color:#fff;font-size:15px;font-weight:800;
text-decoration:none;box-sizing:border-box}
a.alt{background:#173e5c}</style></head><body>
<div class="t">Vehicle Tracking System</div>
<div>Server is starting, please tap Retry.</div>
<a href="/?ips_start=1">Retry</a>
<a class="alt" href="/offline-work-v2">Open Offline Workspace</a>
</body></html>`;
function ipsStartupErrorResponse() {
  return new Response(IPS_STARTUP_ERROR_HTML, {
    status: 503,
    headers: { "Content-Type": "text/html; charset=utf-8",
               "Cache-Control": "no-store" }
  });
}

async function cacheLegacyOfflineAssets() {
  const cache = await caches.open(CACHE_NAME);
  // Cache one by one: with cache.addAll(), a single missing/slow file
  // makes the whole install fail, so Offline Workspace v2 never caches.
  await Promise.all(OFFLINE_ASSETS.map(async url => {
    try { await cache.add(url); } catch (_) {}
  }));
}

async function cacheV2Shell(cache) {
  // Cache only a sanitized static shell at the offline route. The live route
  // and its session-specific CSRF token are never stored in Cache Storage.
  try {
    const response = await fetch("/static/offline-work-v2.html", {
      credentials: "same-origin",
      cache: "reload"
    });
    if (response.ok && response.headers.get("content-type")?.includes("text/html")) {
      const source = await response.text();
      const safeShell = source
        .replace(/<meta\s+name=["']csrf-token["'][^>]*>/ig, "")
        .replace(/<input\b(?=[^>]*\bname=["']_csrf_token["'])[^>]*>/ig, "");
      await cache.put("/offline-work-v2", new Response(safeShell, {
        status: 200,
        headers: {
          "Content-Type": "text/html; charset=utf-8",
          "Cache-Control": "no-store"
        }
      }));
    }
  } catch (_) {}
}

async function cacheV2StaticAssets(cache) {
  for (const url of V2_SHELL_URLS) {
    try {
      const response = await fetch(url, {
        credentials: "same-origin",
        cache: "reload"
      });
      if (response.ok) await cache.put(url, response);
    } catch (_) {
      // A temporary network failure must not prevent the legacy worker install.
    }
  }
}

self.addEventListener("install", event => {
  event.waitUntil((async () => {
    await cacheLegacyOfflineAssets();
    const v2Cache = await caches.open(V2_CACHE_NAME);
    // Cache the v2 page itself during install, not only later via a
    // postMessage from the online page (which can be missed if the tab
    // is closed quickly, leaving "not cached on this device yet").
    await cacheV2Shell(v2Cache);
    await cacheV2StaticAssets(v2Cache);
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", event => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter(key =>
      (key.startsWith("ips-pwa-") && key !== CACHE_NAME) ||
      (key.startsWith("ips-offline-v2-shell-") && key !== V2_CACHE_NAME)
    ).map(key => caches.delete(key)));
    await self.clients.claim();
  })());
});

self.addEventListener("message", event => {
  if (!event.data || event.data.type !== "CACHE_IPS_OFFLINE_V2") return;
  event.waitUntil((async () => {
    const cache = await caches.open(V2_CACHE_NAME);
    await cacheV2Shell(cache);
    await cacheV2StaticAssets(cache);
  })());
});

self.addEventListener("fetch", event => {
  const req = event.request;
  if (req.method !== "GET") return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin || url.pathname === "/service-worker.js") return;

  if (req.mode === "navigate") {
    if (url.pathname === "/offline-work-v2") {
      event.respondWith((async () => {
        const cache = await caches.open(V2_CACHE_NAME);
        const shell = await cache.match("/offline-work-v2");
        // Cache-first: the sanitized shell paints instantly (PIN page in
        // under 2s) instead of a blank white page waiting on a network
        // fetch that times out offline. The shell holds no session data;
        // account/CSRF come from the ping/bootstrap after paint, and the
        // cached copy is refreshed in the background when online.
        const refresh = fetch(req).then(async response => {
          if (response && response.ok && !response.redirected &&
              new URL(response.url).pathname === "/offline-work-v2") {
            const source = await response.clone().text();
            if (!source.includes('id="lockSection"')) return response;
            const safeShell = source
              .replace(/<meta\s+name=["']csrf-token["'][^>]*>/ig, "")
              .replace(/<input\b(?=[^>]*\bname=["']_csrf_token["'])[^>]*>/ig, "");
            await cache.put("/offline-work-v2", new Response(safeShell, {
              status: 200,
              headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" }
            }));
          }
          return response;
        }).catch(() => null);
        if (shell) {
          event.waitUntil(refresh);
          return shell;
        }
        const response = await refresh;
        if (response) return response;
        return new Response(
          "IPS Offline Workspace v2 is not cached on this device yet. Connect to the internet and open IPS once before using offline mode.",
          { status: 503, headers: { "Content-Type": "text/plain; charset=utf-8" } }
        );
      })());
      return;
    }

    // Phase 1: any IPS page opened offline lands in the same-look shell
    // (sanitized, PIN-protected), not the old different-looking legacy
    // page. Legacy assets stay cached only as a last-resort fallback.
    event.respondWith((async () => {
      const online = !self.navigator || self.navigator.onLine;
      // V42: explicit startup navigation from the splash (and
      // explicit auto-return) goes STRAIGHT to the network and
      // NEVER returns the startup splash. V41 returned the splash
      // on slow/502, splash pinged OK, navigated here again, and
      // looped for 56s without ever showing login (Aamir video).
      // No abort timer either: the browser waits for the real
      // page (login/dashboard or the server's own 502 page).
      if (url.searchParams.get("ips_start") === "1" ||
          url.searchParams.get("ips_online") === "1") {
        try {
          return await fetch(req, { cache: "no-store" });
        } catch (_) {
          if (online) return ipsStartupErrorResponse();
          const v2Cache = await caches.open(V2_CACHE_NAME);
          const shell = await v2Cache.match("/offline-work-v2");
          if (shell) return shell;
          throw _;
        }
      }
      // V41 network-first online: race only 1.2s so the navy startup
      // splash (spinner) paints fast instead of 3s white blank +
      // splash + navy blank. A slow server is NOT offline: while
      // navigator.onLine, the PIN shell is never served here.
      const network = fetch(req, { cache: "no-store" })
        .then(r => ({response: r})).catch(() => ({response: null}));
      if (online) {
        const timeout = new Promise(resolve =>
          setTimeout(() => resolve({response: null, timedOut: true}), 1200));
        const result = await Promise.race([network, timeout]);
        if (result.response && ![502,503,504].includes(result.response.status))
          return result.response;
        return ipsStartupResponse();
      }
      // Device actually offline: PIN shell quickly (1s race).
      const timeout = new Promise(resolve =>
        setTimeout(() => resolve({response: null, timedOut: true}), 1000));
      const first = await Promise.race([network, timeout]);
      if (first.response && ![502,503,504].includes(first.response.status))
        return first.response;
      const v2Cache = await caches.open(V2_CACHE_NAME);
      const shell = await v2Cache.match("/offline-work-v2");
      if (shell) return shell;
      const late = await network;
      if (late.response) return late.response;
      const cached = await caches.match(OFFLINE_PAGE, { ignoreSearch: true });
      if (cached) return cached;
      return caches.match("/static/offline.html", { ignoreSearch: true });
    })());
    return;
  }

  const isV2Asset = url.pathname === "/static/offline-work-v2.js" ||
    url.pathname === "/static/offline-work-v2-shell.js";
  if (isV2Asset) {
    event.respondWith((async () => {
      const cache = await caches.open(V2_CACHE_NAME);
      const cached = await cache.match(req, { ignoreSearch: true });
      if (cached) {
        event.waitUntil(fetch(req).then(response => {
          if (response && response.ok && !response.redirected &&
              (response.headers.get("content-type")||"").includes("javascript"))
            return cache.put(req, response.clone());
        }).catch(() => {}));
        return cached;
      }
      const response = await fetch(req);
      if (response && response.ok && !response.redirected &&
          (response.headers.get("content-type")||"").includes("javascript"))
        await cache.put(req, response.clone());
      return response;
    })());
    return;
  }

  // Keep the pre-existing cache-first strategy for the legacy offline assets.
  if (OFFLINE_ASSETS.includes(url.pathname)) {
    event.respondWith((async () => {
      const cached = await caches.match(req, { ignoreSearch: true });
      if (cached) {
        fetch(req).then(response => {
          if (response && response.ok) {
            caches.open(CACHE_NAME).then(cache => cache.put(url.pathname, response.clone()));
          }
        }).catch(() => {});
        return cached;
      }
      const response = await fetch(req);
      if (response && response.ok) {
        const copy = response.clone();
        caches.open(CACHE_NAME).then(cache => cache.put(url.pathname, copy));
      }
      return response;
    })());
  }
});
