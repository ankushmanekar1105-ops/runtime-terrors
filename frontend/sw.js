/* Sukrut Service Worker — App Shell Offline Cache
 * Caches static frontend assets so citizens with poor connectivity can still
 * open the portal, draft reports, and queue submissions in IndexedDB.
 * Never caches /api/ responses so submission status is always honest.
 */
const CACHE_NAME = "sukrut-shell-v15";
const SHELL_ASSETS = [
  "./",
  "./index.html",
  "./css/styles.css?v=20261230i",
  "./css/chatbot.css?v=20261230i",
  "./js/config.js?v=20261230i",
  "./js/api.js?v=20261230i",
  "./js/offline.js?v=20261230i",
  "./js/categories.js?v=20261230i",
  "./js/roles.js?v=20261230i",
  "./js/i18n.js?v=20261230i",
  "./js/app.js?v=20261230i",
  "./js/officers.js?v=20261230i",
  "./js/evidence.js?v=20261230i",
  "./js/hotspots.js?v=20261230i",
  "./js/tasks.js?v=20261230i",
  "./js/chatbot.js?v=20261230i"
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
