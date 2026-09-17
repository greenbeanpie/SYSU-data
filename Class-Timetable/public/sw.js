const CACHE_NAME = "class-timetable-shell-v12";
const SHELL = ["/", "/index.html", "/styles.css", "/app.js?v=12", "/manifest.webmanifest", "/icon.svg", "/icon-192.svg", "/icon-512.svg"];

self.addEventListener("install", event => {
  event.waitUntil(caches.open(CACHE_NAME).then(cache => cache.addAll(SHELL)));
});

self.addEventListener("message", event => {
  if (event.data?.type === "SKIP_WAITING") self.skipWaiting();
});

self.addEventListener("activate", event => {
  event.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(key => key !== CACHE_NAME).map(key => caches.delete(key)))).then(() => self.clients.claim()));
});

self.addEventListener("push", event => {
  let payload = { title: "课程提醒", body: "即将开始上课", url: "/#/week", tag: "class-reminder" };
  try { if (event.data) payload = { ...payload, ...event.data.json() }; } catch { /* ignore malformed push payloads */ }
  event.waitUntil(self.registration.showNotification(payload.title, {
    body: payload.body,
    icon: "/icon-192.svg",
    badge: "/icon-192.svg",
    tag: payload.tag,
    renotify: true,
    data: { url: payload.url }
  }));
});

self.addEventListener("notificationclick", event => {
  event.notification.close();
  const target = new URL(event.notification.data?.url || "/#/week", self.location.origin);
  event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(clients => {
    const open = clients.find(client => new URL(client.url).origin === target.origin);
    return open ? open.focus() : self.clients.openWindow(target.href);
  }));
});

self.addEventListener("fetch", event => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== self.location.origin || url.pathname.startsWith("/api/")) return;
  if (request.mode === "navigate") {
    event.respondWith(fetch(request).then(response => {
      if (response.ok && response.url.startsWith(self.location.origin) && (response.headers.get("content-type") || "").includes("text/html")) {
        const copy = response.clone();
        void caches.open(CACHE_NAME).then(cache => cache.put("/index.html", copy));
      }
      return response;
    }).catch(() => caches.match("/index.html")));
    return;
  }
  event.respondWith(caches.match(request).then(cached => cached ?? fetch(request).then(response => {
    if (response.ok && response.url.startsWith(self.location.origin)) {
      const copy = response.clone();
      void caches.open(CACHE_NAME).then(cache => cache.put(request, copy));
    }
    return response;
  })));
});
