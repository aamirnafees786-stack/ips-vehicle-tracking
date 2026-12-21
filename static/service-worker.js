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

const V2_CACHE_NAME = "ips-offline-v2-shell-20261221-v40";
const V2_SHELL_URLS = [
  "/static/offline-work-v2.js?v=20261221-v40",
  "/static/offline-work-v2-shell.js?v=20261221-v40"
];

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
      // Explicit auto-return navigation (/?ips_online=1): this MUST
      // reach the original online dashboard. Never serve the cached
      // PIN shell for it, however slow Wi-Fi/server are settling —
      // that was landing the user back on the PIN page while ONLINE.
      if (url.searchParams.get("ips_online") === "1") {
        try {
          // V40: never hang on a slow server (splash stuck 30s+).
          // 6s timeout, then the navy shell paints and recovery retries.
          const ctl = new AbortController();
          const ctlTimer = setTimeout(() => ctl.abort(), 6000);
          const r = await fetch(req, { cache: "no-store", signal: ctl.signal })
            .finally(() => clearTimeout(ctlTimer));
          if (![502,503,504].includes(r.status)) return r;
          const v2Cache2 = await caches.open(V2_CACHE_NAME);
          const shell2 = await v2Cache2.match("/offline-work-v2");
          return shell2 || r;
        } catch (_) {
          const v2Cache = await caches.open(V2_CACHE_NAME);
          const shell = await v2Cache.match("/offline-work-v2");
          if (shell) return shell;
          throw _;
        }
      }
      // Race the network against a short timeout so reopening the app
      // offline paints the shell quickly instead of a blank white page.
      // But when the device says it is online, a slow server must not
      // be mistaken for offline: wait for the real response (only a
      // rejected fetch falls back to the shell).
      const network = fetch(req, { cache: "no-store" }).then(r => ({response: r})).catch(() => ({response: null}));
      if (self.navigator && self.navigator.onLine) {
        const timeout = new Promise(resolve => setTimeout(() => resolve({response: null, timedOut: true}), 4000));
        const onlineResult = await Promise.race([network, timeout]);
        if (onlineResult.response && ![502,503,504].includes(onlineResult.response.status))
          return onlineResult.response;
        if (onlineResult.response) {
          const v2Cache3 = await caches.open(V2_CACHE_NAME);
          const shell3 = await v2Cache3.match("/offline-work-v2");
          if (shell3) return shell3;
          return onlineResult.response;
        }
      } else {
        const timeout = new Promise(resolve => setTimeout(() => resolve({response: null, timedOut: true}), 2500));
        const first = await Promise.race([network, timeout]);
        if (first.response) return first.response;
      }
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
