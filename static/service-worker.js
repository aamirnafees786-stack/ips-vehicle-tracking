// Previous caches: ips-pwa-v6-offline-phase5 and ips-pwa-v7-offline-phase6 (removed during activation).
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

async function cacheOfflineAssets() {
  const cache = await caches.open(CACHE_NAME);
  await cache.addAll(OFFLINE_ASSETS);
}

self.addEventListener("install", event => {
  event.waitUntil(cacheOfflineAssets());
  self.skipWaiting();
});

self.addEventListener("activate", event => {
  event.waitUntil(
    caches.keys().then(keys =>
      Promise.all(
        keys
          .filter(key =>
            key.startsWith("ips-pwa-") && key !== CACHE_NAME
          )
          .map(key => caches.delete(key))
      )
    ).then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", event => {
  const req = event.request;

  if (req.method !== "GET") return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname === "/service-worker.js") return;

  // Never cache authenticated HTML pages or API responses. If a page
  // cannot be reached, open the static, PIN-protected offline workspace.
  if (req.mode === "navigate") {
    event.respondWith(
      fetch(req).catch(async () => {
        const cached = await caches.match(OFFLINE_PAGE, { ignoreSearch: true });
        if (cached) return cached;
        return caches.match("/static/offline.html", { ignoreSearch: true });
      })
    );
    return;
  }

  // Static offline assets are cache-first. ignoreSearch supports versioned
  // URLs such as offline-work.js?v=... without caching private responses.
  if (OFFLINE_ASSETS.includes(url.pathname)) {
    event.respondWith((async () => {
      const cached = await caches.match(req, { ignoreSearch: true });
      if (cached) {
        fetch(req).then(response => {
          if (response && response.ok) {
            caches.open(CACHE_NAME).then(cache =>
              cache.put(url.pathname, response.clone())
            );
          }
        }).catch(() => {});
        return cached;
      }

      const response = await fetch(req);
      if (response && response.ok) {
        const copy = response.clone();
        caches.open(CACHE_NAME).then(cache =>
          cache.put(url.pathname, copy)
        );
      }
      return response;
    })());
  }
});
