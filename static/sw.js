// Balding AI service worker. Caches ONLY the public app shell (code, styles, icons).
// Never caches /api/ (balances, scans, screenshots, receipts, journals, admin) and never queues requests:
// a paid action made offline simply fails and nothing is charged.
const CACHE = "balding-shell-v4";
const SHELL = ["/", "/static/style.css", "/static/app.js", "/static/account.js", "/static/pages.js", "/static/d.js",
  "/static/manifest.webmanifest", "/static/icons/icon-192.png", "/static/icons/icon-512.png",
  "/static/icons/apple-touch-icon.png", "/favicon.ico"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/api/")) return;
  const shellPath = e.request.mode === "navigate" ? "/" : url.pathname;
  if (!SHELL.includes(shellPath)) return;  // anything else goes straight to the network, uncached
  // network first so updates arrive; the cached shell is only an offline fallback
  e.respondWith(fetch(e.request).then((r) => {
    if (r.ok && r.type === "basic") { const copy = r.clone(); caches.open(CACHE).then((c) => c.put(shellPath, copy)); }
    return r;
  }).catch(() => caches.match(shellPath)));
});
