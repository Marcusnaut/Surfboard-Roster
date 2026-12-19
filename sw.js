/* Surfboard Tracker service worker.
   Network first so a newly pushed build shows up on the next open;
   falls back to the cached copy when offline or the network is slow.
   Only the app's own files are cached; map tiles and swell lookups go straight to the network. */
const CACHE = 'surfboard-tracker-v86';
const ASSETS = [
  './', './index.html', './manifest.json', './spots.json', './places.json', './tidestations.json',
  './icon-192.png', './icon-512.png', './apple-touch-icon.png',
  './vendor/leaflet.js', './vendor/leaflet.css', './vendor/chart.umd.min.js',
  './vendor/images/layers.png', './vendor/images/layers-2x.png'
];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(ASSETS)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET' || new URL(req.url).origin !== self.location.origin) return;
  e.respondWith((async () => {
    const cache = await caches.open(CACHE);
    const cached = await cache.match(req, { ignoreSearch: true });
    const fromNet = fetch(req).then(res => {
      if (res && res.ok) cache.put(req, res.clone());
      return res;
    });
    if (!cached) return fromNet;
    const timeout = new Promise(resolve => setTimeout(() => resolve(cached), 3000));
    return Promise.race([fromNet.catch(() => cached), timeout]);
  })());
});
