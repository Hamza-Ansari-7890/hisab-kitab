const CACHE_NAME = "hisab-kitab-static-v1";
const PRECACHE_URLS = [
  "/offline",
  "/static/manifest.json",
  "/static/css/custom.css",
  "/static/js/main.js",
  "/static/js/pwa.js",
  "/static/icons/icon-180.png",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(PRECACHE_URLS))
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((names) =>
      Promise.all(
        names
          .filter((name) => name.startsWith("hisab-kitab-static-") && name !== CACHE_NAME)
          .map((name) => caches.delete(name))
      )
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request).catch(async () => {
        const offlinePage = await caches.match("/offline");
        return offlinePage || Response.error();
      })
    );
    return;
  }

  if (url.pathname.startsWith("/static/")) {
    const cachePromise = caches.open(CACHE_NAME);
    const networkUpdate = cachePromise.then((cache) =>
      fetch(request).then((response) => {
        if (response.ok && response.type === "basic") {
          return cache.put(request, response.clone()).then(() => response);
        }
        return response;
      })
    );
    event.waitUntil(networkUpdate.then(() => undefined, () => undefined));
    event.respondWith(
      cachePromise.then((cache) => cache.match(request)).then((cached) => {
        return cached || networkUpdate;
      })
    );
  }
});
