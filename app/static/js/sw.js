/* Service worker ECO-RADIOLOGY: cache aset statis saja; data medis tidak pernah di-cache. */
/* __ASSET_V__ diganti server dengan versi aset (asset_v) yang sama dengan yang dipakai templat */
const V = "__ASSET_V__";
const CACHE = "eco-static-" + V;
const ASSETS = [
  "/offline", `/static/css/app.css?v=${V}`, `/static/css/utilitas.css?v=${V}`, `/static/js/app.js?v=${V}`,
  `/static/js/aksi.js?v=${V}`, `/static/js/viewer.js?v=${V}`, `/static/js/bahasa.js?v=${V}`,
  "/static/icons/sprite.svg", "/static/icons/logo-light.svg", "/static/icons/logo-dark.svg",
  "/static/icons/icon-192.png", "/static/fonts/InterVariable.woff2", "/static/img/sidebar-illustration.svg",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(ASSETS)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;
  if (url.pathname.startsWith("/static/")) {
    event.respondWith(caches.match(req).then((hit) => hit || fetch(req).then((res) => {
      const copy = res.clone();
      caches.open(CACHE).then((c) => c.put(req, copy));
      return res;
    })));
    return;
  }
  if (req.mode === "navigate") {
    event.respondWith(fetch(req).catch(() => caches.match("/offline")));
  }
});
