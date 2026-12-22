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

const V2_CACHE_NAME = "ips-offline-v2-shell-20261222-v57";
const V2_SHELL_URLS = [
  "/static/offline-work-v2.js?v=20261222-v57",
  "/static/offline-work-v2-shell.js?v=20261222-v57"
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
  let cached = false;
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
      cached = true;
    }
  } catch (_) {}
  return cached;
}

async function cacheV2StaticAssets(cache) {
  let cached = 0;
  for (const url of V2_SHELL_URLS) {
    try {
      const response = await fetch(url, {
        credentials: "same-origin",
        cache: "reload"
      });
      if (response.ok) { await cache.put(url, response); cached += 1; }
    } catch (_) {
      // A temporary network failure must not prevent the legacy worker install.
    }
  }
  return cached;
}

/* V56: naya cache version activate hote hi purana v2 cache delete ho
   jata tha — agar install ke waqt slow/cold server se naya shell
   cache na ho saka, to phone par offline shell hi gayab (offline
   work open nahi hota) aur clear-data hi rasta bachta tha. Ab jo
   cheez naye cache mein na aa saki, wo purane cache se copy ho jati
   hai; purana shell kabhi khali naye cache se replace nahi hota. */
async function preservePreviousV2Cache(cache) {
  try {
    if (await cache.match("/offline-work-v2")) {
      const haveAssets = await Promise.all(
        V2_SHELL_URLS.map(url => cache.match(url, { ignoreSearch: true })));
      if (haveAssets.every(Boolean)) return;
    }
    const keys = await caches.keys();
    for (const key of keys) {
      if (!key.startsWith("ips-offline-v2-shell-") || key === V2_CACHE_NAME) continue;
      const previous = await caches.open(key);
      if (!(await cache.match("/offline-work-v2"))) {
        const shell = await previous.match("/offline-work-v2");
        if (shell) await cache.put("/offline-work-v2", shell.clone());
      }
      for (const url of V2_SHELL_URLS) {
        if (await cache.match(url, { ignoreSearch: true })) continue;
        const asset = await previous.match(url, { ignoreSearch: true });
        if (asset) await cache.put(url, asset.clone());
      }
    }
  } catch (_) {}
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
    await preservePreviousV2Cache(v2Cache);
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
    await preservePreviousV2Cache(cache);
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

    // V43 simple navigation: no startup splash interception, no
    // polling, no redirect loop. Online navigations go straight to
    // the network and the browser shows its own loading until the
    // real server page (login/dashboard, or the server's own error
    // page) arrives -- however slow the server is. The cached
    // offline PIN shell is served only when the network fetch
    // itself fails (device offline / unreachable).
    event.respondWith((async () => {
      try {
        return await fetch(req, { cache: "no-store" });
      } catch (_) {
        const v2Cache = await caches.open(V2_CACHE_NAME);
        const shell = await v2Cache.match("/offline-work-v2");
        if (shell) return shell;
        const cached = await caches.match(OFFLINE_PAGE, { ignoreSearch: true });
        if (cached) return cached;
        const legacy = await caches.match("/static/offline.html", { ignoreSearch: true });
        if (legacy) return legacy;
        return new Response(
          "IPS is offline and the offline workspace is not cached on this device yet. Connect to the internet and open IPS once before using offline mode.",
          { status: 503, headers: { "Content-Type": "text/plain; charset=utf-8" } }
        );
      }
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
