// PhotoAtlas service worker: caches the app shell so the PWA starts instantly.
// API calls and photos always go to the network (they need the session cookie
// and must never be served stale to another user after sign-out).
// Vite stamps __PA_BUILD__ and __PA_ASSETS__ at build time so every deploy
// installs a versioned cache and removes stale UI files on activation.
const BUILD = '__PA_BUILD__';
const SHELL = `pa-shell-${BUILD}`;
const SHELL_FILES = ['/', '/manifest.webmanifest', '/icons/icon-192.png', ...([] /* __PA_ASSETS__ */)];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(SHELL).then((cache) =>
      Promise.all(
        SHELL_FILES.map((url) =>
          fetch(new Request(url, { cache: url.startsWith('/assets/') ? 'default' : 'reload' })).then((res) => {
            if (!res.ok) throw new Error(`Precache ${url} failed (${res.status})`);
            return cache.put(url, res);
          }),
        ),
      ),
    ),
  );
});

self.addEventListener('message', (event) => {
  if (event.data?.type === 'SKIP_WAITING') self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== SHELL).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  // Leave API calls, service-worker metadata, and server-handled auth routes to the browser.
  if (
    url.origin !== self.location.origin ||
    url.pathname.startsWith('/api/') ||
    url.pathname.startsWith('/enroll') ||
    url.pathname.startsWith('/guest') ||
    url.pathname === '/sw.js' ||
    url.pathname === '/build.json'
  )
    return;

  if (url.pathname.startsWith('/assets/')) {
    // Hashed file names: cache forever in this version's shell cache.
    event.respondWith(
      caches.open(SHELL).then((cache) =>
        cache.match(req).then(
          (hit) =>
            hit ||
            fetch(req).then((res) => {
              if (res.ok) cache.put(req, res.clone());
              return res;
            }),
        ),
      ),
    );
    return;
  }

  if (req.mode === 'navigate') {
    event.respondWith(
      fetch(req)
        .then((res) => {
          // Only cache the root app shell.
          if (res.ok && url.pathname === '/') {
            const copy = res.clone();
            caches.open(SHELL).then((c) => c.put('/', copy));
          }
          return res;
        })
        .catch(() => caches.open(SHELL).then((c) => c.match('/'))),
    );
    return;
  }

  if (url.pathname === '/manifest.webmanifest' || url.pathname.startsWith('/icons/')) {
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res.ok) {
            const copy = res.clone();
            caches.open(SHELL).then((c) => c.put(req, copy));
          }
          return res;
        })
        .catch(() => caches.open(SHELL).then((c) => c.match(req))),
    );
  }
});
