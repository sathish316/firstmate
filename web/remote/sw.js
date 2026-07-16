// sw.js - minimal service worker so the PWA is installable and the app shell
// works offline. Only the local app shell is precached; the Whisper model is
// large and cross-origin, so transformers.js manages its own Cache API storage.

const CACHE = 'fm-remote-v1';
const SHELL = [
  './',
  'index.html',
  'styles.css',
  'app.js',
  'stt.js',
  'stt-worker.js',
  'manifest.webmanifest',
  'icon.svg',
];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  // Only serve same-origin shell requests from cache; never intercept the CDN
  // model fetch or the WebSocket upgrade.
  if (url.origin !== location.origin) return;
  e.respondWith(
    fetch(e.request).catch(() => caches.match(e.request).then((r) => r || caches.match('index.html'))),
  );
});
