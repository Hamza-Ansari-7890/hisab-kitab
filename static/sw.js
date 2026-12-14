const CACHE_NAME = "hisab-kitab-static-v3";
const PRECACHE_URLS = [
  "/offline",
  "/static/manifest.json",
  "/static/css/custom.css",
  "/static/js/main.js",
  "/static/js/pwa.js",
  "/static/js/push.js",
  "/static/icons/icon-180.png",
  "/static/icons/icon-192x192.png",
  "/static/icons/icon-512.png"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    Promise.all([
      caches.open(CACHE_NAME).then((cache) =>
        Promise.all(
          PRECACHE_URLS.map((url) =>
            fetch(new Request(url, { cache: "reload", redirect: "error" })).then(
              (response) => {
                if (response.status !== 200 || response.type !== "basic" || response.redirected) {
                  throw new Error("PWA precache request failed: " + url);
                }
                return cache.put(url, response);
              }
            )
          )
        )
      ),
      self.skipWaiting()
    ])
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    Promise.all([
      caches.keys().then((names) =>
        Promise.all(
          names
            .filter((name) => name.startsWith("hisab-kitab-static-") && name !== CACHE_NAME)
            .map((name) => caches.delete(name))
        )
      ),
      self.clients.claim()
    ])
  );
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
        if (response.status === 200 && response.type === "basic" && !response.redirected) {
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

self.addEventListener("push", (event) => {
  let payload = {};
  if (event.data) {
    const raw = event.data.text();
    try {
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === "object") payload = parsed;
    } catch (error) {
      payload = { body: raw };
    }
  }
  const title = payload.title || "Hisab Kitab";
  const options = {
    body: payload.body || "Your ledger has a new update.",
    icon: payload.icon || "/static/icons/icon-192x192.png",
    badge: payload.badge || "/static/icons/icon-180.png",
    tag: payload.tag || "hisab-kitab-update",
    data: { url: payload.url || "/" },
  };
  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil((async () => {
    let target = new URL(
      event.notification.data?.url || "/",
      self.location.origin
    );
    if (target.origin !== self.location.origin) {
      target = new URL("/", self.location.origin);
    }

    const windows = await self.clients.matchAll({
      type: "window",
      includeUncontrolled: true,
    });
    for (const client of windows) {
      if (new URL(client.url).origin !== self.location.origin) continue;
      if ("navigate" in client) await client.navigate(target.href);
      return client.focus();
    }
    return self.clients.openWindow(target.href);
  })());
});
