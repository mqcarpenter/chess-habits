// Keeps the dashboard page on the phone so it opens away from home.
// Stats come from localStorage (see load() in index.html); the API itself is never cached here.
const CACHE = 'chess-shell-v1';
const SHELL = ['/', '/manifest.webmanifest', '/static/icon-180.png', '/static/icon-192.png', '/static/icon-512.png'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

function timeout(ms) { return new Promise((_, no) => setTimeout(() => no(new Error('timeout')), ms)); }

self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.origin !== location.origin || url.pathname.startsWith('/api/')) return;
  const key = e.request.mode === 'navigate' ? '/' : e.request;
  // Network first (so updates show up at home), cached copy when the server can't be reached.
  e.respondWith(
    Promise.race([fetch(e.request), timeout(4000)]).then(r => {
      if (r.ok) { const copy = r.clone(); caches.open(CACHE).then(c => c.put(key, copy)); }
      return r;
    }).catch(() => caches.match(key).then(r => r || Response.error()))
  );
});
