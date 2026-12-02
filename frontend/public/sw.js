/* Sunway Express Lane service worker.
 *
 * Deliberately conservative caching. Ordering and payment data must always be
 * live, so this worker only ever caches files that are identical for every
 * user and never change under the same URL:
 *
 *   - /_next/static/*        build assets with content hashes  -> cache first
 *   - icons, images, fonts   from /public                      -> stale while revalidate
 *   - page navigations       always from the network; if the phone is offline
 *                            we show /offline.html instead of the browser's
 *                            error page. HTML is never cached.
 *
 * Everything else is left alone and goes straight to the network, including:
 *   - every cross-origin request (FastAPI backend on Render, Supabase auth and
 *     storage, the payment gateway, CDN scripts), so tokens, orders, payments
 *     and live order status are never served from a cache;
 *   - non-GET requests (POST/PUT/PATCH/DELETE);
 *   - Next.js React Server Component and data requests;
 *   - any same-origin /api/* route.
 *
 * Bump CACHE_VERSION when this file's caching rules change; old caches are
 * deleted on activate.
 */

const CACHE_VERSION = "v1";
const STATIC_CACHE = `sel-static-${CACHE_VERSION}`;
const BUILD_CACHE = `sel-build-${CACHE_VERSION}`;
const ASSET_CACHE = `sel-assets-${CACHE_VERSION}`;
const OFFLINE_URL = "/offline.html";
const MAX_BUILD_ENTRIES = 300;
const MAX_ASSET_ENTRIES = 120;

const PRECACHE_URLS = [
  OFFLINE_URL,
  "/icons/icon-192.png",
  "/icons/icon-512.png",
  "/apple-touch-icon.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(STATIC_CACHE)
      .then((cache) => cache.addAll(PRECACHE_URLS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const keep = new Set([STATIC_CACHE, BUILD_CACHE, ASSET_CACHE]);
      const names = await caches.keys();
      await Promise.all(
        names
          .filter((name) => name.startsWith("sel-") && !keep.has(name))
          .map((name) => caches.delete(name))
      );
      if (self.registration.navigationPreload) {
        await self.registration.navigationPreload.enable();
      }
      await self.clients.claim();
    })()
  );
});

function isStaticBuildAsset(url) {
  return url.pathname.startsWith("/_next/static/");
}

function isPublicAsset(url) {
  return (
    url.pathname.startsWith("/icons/") ||
    /\.(?:png|jpe?g|gif|webp|avif|svg|ico|woff2?)$/i.test(url.pathname)
  );
}

function isNextDataRequest(request, url) {
  return (
    request.headers.get("RSC") === "1" ||
    request.headers.has("Next-Router-State-Tree") ||
    url.searchParams.has("_rsc") ||
    url.pathname.startsWith("/_next/data/") ||
    url.pathname.startsWith("/_next/image")
  );
}

async function trimCache(cacheName, maxEntries) {
  const cache = await caches.open(cacheName);
  const keys = await cache.keys();
  for (let i = 0; i < keys.length - maxEntries; i++) {
    await cache.delete(keys[i]);
  }
}

// Hashed build files never change under the same URL, so a cached copy is
// always correct. Old deploys' files are trimmed oldest-first.
async function cacheFirst(event) {
  const { request } = event;
  const cache = await caches.open(BUILD_CACHE);
  const cached = await cache.match(request);
  if (cached) return cached;
  const response = await fetch(request);
  if (response.ok && response.type === "basic") {
    event.waitUntil(
      cache
        .put(request, response.clone())
        .then(() => trimCache(BUILD_CACHE, MAX_BUILD_ENTRIES))
    );
  }
  return response;
}

async function staleWhileRevalidate(event) {
  const { request } = event;
  const cache = await caches.open(ASSET_CACHE);
  const cached = await cache.match(request);
  const network = fetch(request)
    .then((response) => {
      if (response.ok && response.type === "basic") {
        return cache
          .put(request, response.clone())
          .then(() => trimCache(ASSET_CACHE, MAX_ASSET_ENTRIES))
          .then(() => response);
      }
      return response;
    })
    .catch(() => cached || Response.error());
  if (cached) {
    event.waitUntil(network);
    return cached;
  }
  return network;
}

async function networkWithOfflineFallback(event) {
  try {
    const preloaded = await event.preloadResponse;
    if (preloaded) return preloaded;
    return await fetch(event.request);
  } catch {
    const cache = await caches.open(STATIC_CACHE);
    const offline = await cache.match(OFFLINE_URL);
    return (
      offline ||
      new Response("You are offline.", {
        status: 503,
        headers: { "Content-Type": "text/plain; charset=utf-8" },
      })
    );
  }
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/")) return;
  if (url.pathname === "/sw.js") return;

  if (request.mode === "navigate") {
    event.respondWith(networkWithOfflineFallback(event));
    return;
  }

  if (isNextDataRequest(request, url)) return;

  if (isStaticBuildAsset(url)) {
    event.respondWith(cacheFirst(event));
    return;
  }

  if (isPublicAsset(url)) {
    event.respondWith(staleWhileRevalidate(event));
  }
});

// Lets the page tell a waiting worker to take over straight away.
self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") {
    self.skipWaiting();
  }
});
