/* Offline shell for the field tablet: the app files are cached; /api and /ws are never cached. */
const CACHE = "saathi-shell-v2";
const SHELL = ["./", "index.html", "styles.css", "app.js", "saathi.js", "saathi-config.js", "manifest.webmanifest", "icon.svg"];
self.addEventListener("install", (e) => e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting())));
self.addEventListener("activate", (e) => e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim())));
self.addEventListener("fetch", (e) => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.pathname.startsWith("/api") || u.pathname.startsWith("/ws") || u.pathname.startsWith("/cmms")) return;
  // network first so new versions arrive; the cache is the fallback when the plant Wi-Fi drops
  e.respondWith(fetch(e.request).then((r) => { const copy = r.clone(); caches.open(CACHE).then((c) => c.put(e.request, copy)); return r; }).catch(() => caches.match(e.request)));
});
