/*
 * Phoenix service worker. Makes the web app installable ("Add to Home
 * Screen" / "Install app") and shows a friendly page when it's opened with
 * no connection. Deliberately caches nothing else: every page and API
 * request goes to the network as usual, so a new deploy is picked up
 * immediately and stale data is never served.
 */
const CACHE = 'phoenix-shell-v1';
const OFFLINE_URL = '/offline.html';

self.addEventListener('install', event => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.add(OFFLINE_URL)));
  self.skipWaiting();
});

self.addEventListener('activate', event => {
  event.waitUntil(
    caches
      .keys()
      .then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', event => {
  // Only full page loads; assets and API calls are left to the browser.
  if (event.request.mode !== 'navigate') return;
  event.respondWith(fetch(event.request).catch(() => caches.match(OFFLINE_URL)));
});
