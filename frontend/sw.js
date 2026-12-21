/* BâtiSwift Laz — Service Worker
 * Stratégie :
 * - Précachage de la coque applicative (HTML, CSS, JS, icônes)
 * - Cache-first pour les polices externes (DM Sans)
 * - Network-only strict pour les appels API (/api/) afin de ne jamais servir
 *   de données sensibles d'une session à une autre.
 */

const CACHE_NAME = 'batiswift-laz-shell-v5';
const PRECACHE_URLS = [
  '/',
  '/index.html',
  '/manifest.webmanifest',
  '/css/laz.css',
  '/css/laz-modules.css',
  '/css/brand.css',
  '/css/loading.css',
  '/assets/icon.svg',
  '/assets/batiswift-logo.svg',
  '/js/app.js',
  '/js/core/security.js',
  '/js/core/i18n.js',
  '/js/core/icons.js',
  '/js/core/api.js',
  '/js/core/store.js',
  '/js/core/ui.js',
  '/js/core/loading.js',
  '/js/core/remote.js',
  '/js/core/sync.js',
  '/js/core/pwa.js',
  '/js/views/dashboard.js',
  '/js/views/contacts.js',
  '/js/views/commercial.js',
  '/js/views/projects.js',
  '/js/views/profitability.js',
  '/js/views/finance.js',
  '/js/views/purchases.js',
  '/js/views/planning.js',
  '/js/views/documents.js',
  '/js/views/collaboration.js',
  '/js/views/notifications.js',
  '/js/views/settings.js',
  '/js/views/help.js',
  '/js/views/auth.js',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(PRECACHE_URLS))
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))
      )
    )
  );
  self.clients.claim();
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;

  const url = new URL(request.url);

  // Jamais de cache sur les routes API authentifiées
  if (url.pathname.startsWith('/api/')) {
    return;
  }

  // Fonts Google : cache-first avec expiration gérée par le navigateur
  if (
    url.origin === 'https://fonts.googleapis.com' ||
    url.origin === 'https://fonts.gstatic.com'
  ) {
    event.respondWith(
      caches.match(request).then(
        (cached) =>
          cached ||
          fetch(request)
            .then((response) => {
              if (response.ok) {
                const clone = response.clone();
                caches.open(CACHE_NAME).then((cache) => cache.put(request, clone));
              }
              return response;
            })
            .catch(() => cached || Response.error())
      )
    );
    return;
  }

  // Ressources locales : network-first pour garder la prévisualisation fraîche, fallback cache hors connexion
  if (url.origin === self.location.origin) {
    event.respondWith(
      fetch(request)
        .then((response) => {
          if (response.ok) {
            const clone = response.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(request, clone));
          }
          return response;
        })
        .catch(() =>
          caches.match(request).then((cached) => {
            if (cached) return cached;
            if (request.mode === 'navigate') {
              return caches.match('/index.html');
            }
            return Response.error();
          })
        )
    );
  }
});
