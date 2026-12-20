/* Qwen3-TTS Studio service worker.
 *
 * Hand-written on purpose: no build-time PWA dependency is added to the
 * offline package (see IMPLEMENTATION_PLAN.md §5).
 *
 * During `vite build` a small writeBundle plugin in vite.config.ts replaces
 * the RAW_CACHE_NAME string and the precache-list marker below with the exact
 * hashed bundle filenames so every build invalidates old caches.
 *
 * CRITICAL: /api/* (including audio byte-range requests) is never intercepted.
 * iOS Safari sends `Range:` headers before playing WAVs and Starlette's
 * FileResponse answers them with 206 Partial Content; routing those through
 * the Cache API breaks seeking/playback.  Non-GET, cross-origin, docs and
 * openapi requests are likewise passed through untouched.
 */

const RAW_CACHE_NAME = "__SW_CACHE_NAME__";
const CACHE_NAME = RAW_CACHE_NAME.startsWith("__") ? "qwen3-tts-dev" : RAW_CACHE_NAME;

const PRECACHE_URLS = /*__SW_PRECACHE_LIST__*/ [
  "/",
  "/index.html",
  "/manifest.webmanifest",
  "/assets/theme.js",
  "/icons/icon.svg",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
];

const PASSTHROUGH_PREFIXES = ["/api/", "/docs", "/redoc"];
const PASSTHROUGH_EXACT = ["/openapi.json"];

function shouldPassthrough(url) {
  if (PASSTHROUGH_EXACT.includes(url.pathname)) return true;
  return PASSTHROUGH_PREFIXES.some(
    (prefix) => url.pathname === prefix || url.pathname.startsWith(prefix),
  );
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(CACHE_NAME);
      // Add individually so one missing file (e.g. dev mode) does not fail
      // the whole install; prod builds emit every listed file.
      await Promise.allSettled(PRECACHE_URLS.map((url) => cache.add(url)));
      // First install: activate immediately so the app is controlled on load.
      // Later updates wait for the user to accept via SKIP_WAITING.
      if (!self.registration.active) await self.skipWaiting();
    })(),
  );
});

self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const names = await caches.keys();
      await Promise.all(
        names
          .filter((name) => name.startsWith("qwen3-tts-") && name !== CACHE_NAME)
          .map((name) => caches.delete(name)),
      );
      await self.clients.claim();
    })(),
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  // Never touch the API, docs or audio byte-range endpoints.
  if (shouldPassthrough(url)) return;

  // Navigations: network first, fall back to the cached app shell so the
  // installed PWA still opens (and shows the offline banner) without a laptop.
  if (request.mode === "navigate") {
    event.respondWith(
      (async () => {
        try {
          const res = await fetch(request);
          if (res && res.ok) {
            const cache = await caches.open(CACHE_NAME);
            cache.put("/index.html", res.clone()).catch(() => {});
          }
          return res;
        } catch {
          const cached =
            (await caches.match("/index.html")) || (await caches.match("/"));
          if (cached) return cached;
          throw new Error("Offline and no cached app shell");
        }
      })(),
    );
    return;
  }

  // Static shell assets: cache first, refresh in the background.
  if (
    url.pathname.startsWith("/assets/") ||
    url.pathname.startsWith("/icons/") ||
    url.pathname === "/manifest.webmanifest" ||
    url.pathname === "/assets/theme.js"
  ) {
    event.respondWith(
      (async () => {
        const cached = await caches.match(request);
        if (cached) {
          // Refresh opportunistically; ignore failures (offline).
          fetch(request)
            .then((res) => {
              if (res && res.ok) {
                caches.open(CACHE_NAME).then((cache) => cache.put(request, res.clone()));
              }
            })
            .catch(() => {});
          return cached;
        }
        const res = await fetch(request);
        if (res && res.ok) {
          const cache = await caches.open(CACHE_NAME);
          cache.put(request, res.clone()).catch(() => {});
        }
        return res;
      })(),
    );
  }
});

// Notification clicks: focus the app (or open it) instead of leaving the
// toast behind.
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = (event.notification.data && event.notification.data.url) || "/";
  event.waitUntil(
    (async () => {
      const windows = await self.clients.matchAll({
        type: "window",
        includeUncontrolled: true,
      });
      for (const client of windows) {
        if ("focus" in client) {
          await client.focus();
          if ("navigate" in client) {
            try {
              await client.navigate(target);
            } catch {
              // Navigation may be restricted; focusing is enough.
            }
          }
          return;
        }
      }
      await self.clients.openWindow(target);
    })(),
  );
});
