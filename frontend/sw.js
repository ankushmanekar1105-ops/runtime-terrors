/* Sukrut Service Worker — App Shell Offline Cache
 * Caches static frontend assets so citizens with poor connectivity can still
 * open the portal, draft reports, and queue submissions in IndexedDB.
 * Never caches /api/ responses so submission status is always honest.
 */
const CACHE_NAME = "sukrut-shell-v7";
const SHELL_ASSETS = [
  "./",
  "./index.html",
  "./css/styles.css?v=20261230g",
  "./css/chatbot.css?v=20261230g",
  "./js/config.js?v=20261230g",
  "./js/api.js?v=20261230g",
  "./js/offline.js?v=20261230g",
  "./js/categories.js?v=20261230g",
  "./js/roles.js?v=20261230g",
  "./js/app.js?v=20261230g",
  "./js/evidence.js?v=20261230g",
  "./js/hotspots.js?v=20261230g",
  "./js/tasks.js?v=20261230g",
  "./js/chatbot.js?v=20261230g"
];

self.addEventListener("install", event => {
  event.waitUntil(
    caches.open(CACHE_NAME).then(cache => cache.addAll(SHELL_ASSETS)).catch(() => undefined)
  );
  self.skipWaiting();
});

self.addEventListener("activate", event => {
  event.waitUntil(
    caches.keys().then(keys =>
      Promise.all(keys.filter(k => k !== CACHE_NAME).map(k => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", event => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin || url.pathname.includes("/api/")) return;

  event.respondWith(
    fetch(req)
      .then(res => {
        if (res && res.ok) {
          const copy = res.clone();
          caches.open(CACHE_NAME).then(cache => cache.put(req, copy)).catch(() => undefined);
        }
        return res;
      })
      .catch(() => caches.match(req).then(cached => cached || caches.match("./index.html")))
  );
});
