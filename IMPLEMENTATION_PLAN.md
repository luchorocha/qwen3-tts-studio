# IMPLEMENTATION_PLAN.md — PWA Support, First-Visit Install Prompt, Laptop-to-Mobile Server & Mobile UI Overhaul

> **Document Purpose:** Self-contained technical handoff specification for an independent implementation session. Every file path, symbol name, API contract, dependency, and behavior marked as *Verified* was directly inspected in the repository; proposed changes are explicitly separated from verified facts.
>
> **Scope Constraint:** This document specifies the approved architecture and step-by-step plan. **No application changes have been made yet.**

---

## 1. Project Context

### Overview
**Qwen3-TTS Studio** is a fully offline-capable local voice-cloning and multi-character expressive dialogue studio built around Alibaba's official `qwen-tts` models (`Qwen3-TTS-12Hz-0.6B-Base`, `Qwen3-TTS-12Hz-1.7B-Base`, and `Qwen3-TTS-12Hz-1.7B-CustomVoice`).

### Verified Architecture & Stack
- **Backend:** Python 3.12 (`.venv`), FastAPI `0.168.2`, Uvicorn `0.58.0`, Starlette `1.10.0`, Pydantic `2.14.4`, stdlib `sqlite3` (`backend/app/db.py`), FFmpeg/soundfile audio normalization (24 kHz mono PCM16 WAV).
- **Inference Worker:** Isolated subprocess (`backend/worker/main.py`, `backend/worker/engine.py`) managed by `WorkerClient` (`backend/app/worker_client.py`) and fed sequentially by `Scheduler` (`backend/app/queue.py`). Loads one model at a time and processes one generation at a time.
  - Note: CPU inference is inherently slow (~6–12× real time; e.g., 15–60+ seconds per line).
- **Frontend:** React `19.2.0`, React DOM `19.2.0`, React Router `7.9.0`, TypeScript `5.9.3`, Vite `7.1.0` (`frontend/`). Zero UI component libraries and zero external CDNs/fonts; custom CSS in `frontend/src/styles.css`.
- **Serving Model:**
  - **Production (`./start.sh`):** FastAPI serves the static Vite build (`frontend/dist/`) directly alongside `/api/*` and `/docs` on a single port (`8000` by default).
  - **Development (`./scripts/dev.sh`):** FastAPI runs with `--reload` on `:8000` and Vite runs HMR on `:5173` proxying `/api`, `/docs`, and `/openapi.json` to `127.0.0.1:8000`.
- **Static Showcase Site (`site/`):** Separate GitHub Pages demo site built via `scripts/build-site.sh` (which copies `frontend/public/assets/theme.js` into `_site/assets/`).

---

## 2. Objectives & User Requirements

The user wants to **run Qwen3-TTS Studio on their laptop as a server, install it onto their mobile phone(s), and operate it comfortably from mobile**.

Confirmed requirements from user alignment:
1. **Target Mobile Platforms:** **Both Android** (Chrome/Brave/Edge) **and iOS** (iPhone/iPad Safari).
2. **Server Networking & Security Mode:**
   - Keep `./start.sh` backward-compatible on `127.0.0.1:8000` by default, and add ergonomic **`--lan`** (binds `0.0.0.0`) and **`--https`** (TLS flags / auto-generated SAN certs via `mkcert` or `openssl`, or custom `TLS_CERT`/`TLS_KEY`), plus documentation for **`tailscale serve`** / reverse-proxy HTTPS (needed on non-localhost origins for full PWA + mobile microphone support).
   - Print a **scannable terminal QR code and reachable LAN/Tailscale URL(s)** on startup (`--lan` or `--qr`).
3. **Full PWA Support:**
   - Valid Web App Manifest, icons (192, 512, maskable, SVG, Apple Touch Icon 180), synced `theme-color` meta tags, Apple/Android standalone meta tags, and a build-versioned Service Worker that caches the app shell without interfering with `/api/*` or `<audio>` byte-range streaming.
4. **First-Visit Install Prompt:**
   - Automatic, dismissible first-visit prompt adapted to the client's real context:
     1. Chromium native `beforeinstallprompt` (Android HTTPS / localhost)
     2. iOS Safari step-by-step "Share → Add to Home Screen" guide
     3. Plain HTTP LAN fallback guidance (explaining why HTTPS is required for 1-tap install & mic recording, while showing manual "Add to Home screen" shortcut steps)
   - Re-openable later from the **System** page.
5. **Comprehensive Mobile UI Overhaul + Conveniences:**
   - Streamline the mobile bottom bar from 6 items to **5 primary tabs** (`Studio`, `Voices`, `Dialogues`, `History`, `System`), moving API Docs into `System`.
   - Add a **persistent mobile mini-bar** across all pages showing active generation progress (even across tab switches) and acting as a quick **mini-player** when audio is ready or playing.
   - Add **in-app completion toasts** and **optional Web Notifications** when a queued/running generation finishes or fails.
   - Upgrade **Studio** mobile flow (compact direction hints, clear text action, auto-scroll/surface Current Job on submit), **Voices** mobile recording & editing (explicit Save button on transcript, inline emotion/delivery tag editing, proactive HTTPS hint in `ReferenceAudio`), **DialogueEditor** mobile layout (3-tab mobile workspace `Lines` / `Cast` / `Export & Settings`, collapsible per-line direction controls), a **custom touch-friendly AudioPlayer**, and custom **ConfirmDialog** bottom-sheet modals replacing `window.confirm`.

---

## 3. Current State & Codebase Findings

### Verified Existing Mobile & Theme Foundation
- Commit `7a28e29` already implemented basic responsive rules in `frontend/src/styles.css` (lines 382–491) and `frontend/src/components/Layout.tsx`:
  - `.sidebar` hides at `@media (max-width: 820px)` and `.mobile-nav` appears fixed at the bottom (`z-index: 40`).
  - `16px` font-size is applied to form inputs below `820px` to prevent iOS Safari auto-zoom.
  - `.studio-grid`, `.editor-grid`, and `.sys-grid` stack to 1 column at `@media (max-width: 1100px)`.
  - `.hist-card`, `.line-card`, `.voice-head`, `.export-item`, `.ref-top`, and `.char-item` stack vertically below `820px`.
- Commit `d392707` added `frontend/public/assets/theme.js`, which reads/writes `localStorage` key `"qwen3-tts-theme"` and toggles `document.documentElement.dataset.theme` (`"dark"` / `"light"`) and `dataset.themeMode` (`"auto"` / `"light"` / `"dark"`).

### Identified Gaps & Issues (Verified)
1. **No LAN or HTTPS Launcher Ergonomics:**
   - `start.sh` defaults `HOST="${HOST:-127.0.0.1}"`, making it unreachable from phones unless manually overridden. No TLS options or QR URL output exist.
   - `scripts/dev.sh` hardcodes `--host 127.0.0.1` for Vite (line 39).
   - `backend/app/main.py` (`CORSMiddleware`, lines 53–60) only lists `localhost` and `127.0.0.1` origins (`5173`, `8000`).
2. **Zero PWA Assets or Registration:**
   - `frontend/index.html` lacks `manifest.webmanifest`, icon links, `theme-color`, `viewport-fit=cover`, `apple-mobile-web-app-capable`, and `apple-mobile-web-app-status-bar-style`.
   - No `frontend/public/manifest.webmanifest`, no `frontend/public/sw.js`, and no PNG/SVG icons in `frontend/public/icons/`.
   - `backend/app/main.py` (`spa()` lines 70–88) serves files from `FRONTEND_DIST` with default `FileResponse` headers — `sw.js` and `index.html` lack `Cache-Control: no-cache` headers, and `.webmanifest` needs `application/manifest+json`.
3. **Starlette Audio Range Behavior & SW Interaction (Verified):**
   - Verified in `.venv`: Starlette `1.10.0`'s `FileResponse` supports HTTP `Range` requests (`206 Partial Content`), which iOS Safari requires for `<audio>` playback/seeking.
   - **Critical Risk:** If a Service Worker intercepts `/api/*/audio` GET requests without handling `206` ranges, iOS audio playback breaks. Therefore `sw.js` must **strictly ignore** `/api/*`.
4. **Mobile Bottom Nav & Cross-Page State Gaps:**
   - `Layout.tsx` currently puts **6** links in `.mobile-nav` (`Studio`, `Voices`, `Dialogues`, `History`, `System`, `Docs`), crowding narrow screens (`360px`–`390px`) with an external Swagger link.
   - `Layout.tsx` polls `/api/health` every 4000ms, but `/api/health` (`backend/app/routes/system.py:83–90`) does not return `active_generation_id`, `active_progress`, `active_stage`, or `queued_count`. Navigating away from `Studio` or `DialogueEditor` hides progress completely.
5. **Mobile Page UX Friction:**
   - **`Studio.tsx`:** Mode tabs (`Preset speaker + instructions CustomVoice 1.7B`), verbose notice boxes, and advanced parameters sit above `Current job`. On mobile, tapping "Generate speech" leaves the progress bar and player off-screen below the form.
   - **`ReferenceAudio.tsx`:** Only checks `navigator.mediaDevices?.getUserMedia` after clicking "Record voice" (line 44). Over plain HTTP LAN (`!window.isSecureContext`), users hit a delayed error instead of seeing an upfront explanation and file-upload prompt. Recording ext detection (line 65) checks `mp4` and `ogg` and defaults to `webm` (missing `aac`/`wav`/`mpeg` edge cases).
   - **`Voices.tsx`:** Reference transcripts rely solely on `onBlur` (line 305), which is unreliable with mobile soft keyboards; emotion/delivery tags (`emotion_tag`, `delivery_tag`) cannot be edited after upload even though `PATCH /api/references/{ref_id}` in `backend/app/routes/voices.py:212–221` already supports them!
   - **`DialogueEditor.tsx`:** On mobile, `Characters`, all `LineEditor` cards, `Combine & export`, and `Project settings` are stacked into one long scroll. Every `LineEditor` renders 4 select/input controls + textarea + hint text expanded at once.
   - **`Common.tsx`:** `AudioPlayer` renders raw browser `<audio controls>`, which varies drastically on iOS/Android and offers no cross-component pause coordination.
   - **Native Dialogs:** `window.confirm(...)` is called in `Voices.tsx` (lines 83, 120), `Dialogues.tsx` (line 64), `DialogueEditor.tsx` (lines 140, 166, 201, 256), and `History.tsx` (line 59), feeling jarring inside installed PWAs.
6. **Test & Schema Constraints (Verified):**
   - `backend/tests/` currently contains **14 passing tests** (`6.75s` with `QWEN_TTS_FAKE_ENGINE=1`).
   - `backend/tests/test_openapi.py` asserts `GET /openapi.json` matches the committed `openapi.json` snapshot byte-for-byte (via `scripts/export_openapi.py`).
   - `frontend/tsconfig.json` has `"strict": true` and `"lib": ["ES2022", "DOM", "DOM.Iterable"]` (does NOT include `"WebWorker"`, and does not declare `BeforeInstallPromptEvent`).
   - `frontend/tsconfig.tsbuildinfo` is tracked in git; `frontend/dist/` and `data/` are gitignored.
   - Installed host utilities verified present: `/usr/bin/qrencode`, `/usr/bin/tailscale`, `/usr/bin/openssl`, `/usr/bin/python3`.

---

## 4. Scope

### In Scope (Must Be Changed/Added)
- **Server / Scripts / Docs:** `start.sh`, `scripts/dev.sh`, `scripts/show_qr.py` [NEW], `scripts/generate_icons.py` [NEW], `README.md`.
- **Backend:** `backend/app/main.py`, `backend/app/routes/system.py`, `openapi.json` (regenerated if needed), `backend/tests/test_api.py` (new tests).
- **Frontend PWA & Assets:** `frontend/index.html`, `frontend/vite.config.ts`, `frontend/public/assets/theme.js`, `frontend/public/manifest.webmanifest` [NEW], `frontend/public/sw.js` [NEW], `frontend/public/icons/*` [NEW].
- **Frontend App & Mobile UI:** `frontend/src/main.tsx`, `frontend/src/pwa.tsx` [NEW], `frontend/src/context/StudioStateContext.tsx` [NEW], `frontend/src/components/InstallPrompt.tsx` [NEW], `frontend/src/components/MobileMiniBar.tsx` [NEW], `frontend/src/components/ToastRack.tsx` [NEW], `frontend/src/components/Layout.tsx`, `frontend/src/components/Common.tsx`, `frontend/src/components/ReferenceAudio.tsx`, `frontend/src/pages/Studio.tsx`, `frontend/src/pages/Voices.tsx`, `frontend/src/pages/Dialogues.tsx`, `frontend/src/pages/DialogueEditor.tsx`, `frontend/src/pages/History.tsx`, `frontend/src/pages/System.tsx`, `frontend/src/styles.css`.

### Out of Scope (Must Remain Untouched)
- **Do not add new external npm or pip dependencies** (`package-lock.json`, `requirements.txt`, `requirements.lock.txt` stay untouched so `scripts/install.sh` remains strictly reproducible and offline-safe).
- **Do not modify inference logic or worker:** `backend/worker/*`, `backend/app/worker_client.py`, `backend/app/queue.py`, `backend/app/audio.py`, `backend/app/directions.py`, `backend/app/services.py`, `backend/app/db.py` schema.
- **Do not break existing API routes or `site/` static page:** `site/index.html`, `site/style.css`, `site/player.js`, and `scripts/build-site.sh` remain intact (note `theme.js` changes must remain safe when run on `site/index.html`).
- **Do not add authentication** (explicitly outside scope; README/UI should remind users to keep `--lan` on trusted private networks / Tailscale).

---

## 5. Technical Decisions & Rationale

| Decision | Chosen Approach | Rationale | Rejected Alternatives |
|---|---|---|---|
| **Service Worker & Precaching** | Hand-written `frontend/public/sw.js` + small `writeBundle` Vite plugin in `vite.config.ts` | Zero new npm dependencies; injects exact Vite hashed `/assets/*.js` & `.css` filenames into `dist/sw.js` while keeping a safe dev fallback in `public/sw.js`. | `vite-plugin-pwa` (requires `npm install` + updating `package-lock.json`, breaks pure offline dependency lock). |
| **PWA Icons** | Deterministic Python stdlib PNG/SVG generator (`scripts/generate_icons.py`) committing assets under `frontend/public/icons/` | Zero external image-library dependencies (`Pillow` is not in `requirements.lock.txt`); builds cleanly in `npm run build` without running Python at build time. | Runtime SVG-only icons (iOS Safari requires PNG `apple-touch-icon` and Chrome prefers 192/512 PNGs). |
| **HTTPS / Secure Context** | `start.sh --lan` + `--https` (`mkcert` or `openssl` SAN cert in `data/certs/`, or `TLS_CERT`/`TLS_KEY`) + documented `tailscale serve` | Browsers block Service Workers, `beforeinstallprompt`, and `getUserMedia` on plain `http://192.168.x.x`. Supporting both `--lan` (easy testing) and `--https` / Tailscale solves Android & iOS cleanly. | Forcing self-signed HTTPS by default (causes scary browser warnings and breaks iOS PWA install unless root CA is manually trusted). |
| **Terminal QR Code** | `scripts/show_qr.py` calling `qrencode -t UTF8` when available + small pure-Python QR matrix fallback | `/usr/bin/qrencode` is present on target machine; pure-Python fallback ensures portability on machines without `qrencode` and requires zero pip packages. | Adding `qrcode`/`segno` to `requirements.txt` (would alter `requirements.lock.txt`). |
| **Audio Streaming vs SW** | `sw.js` immediately returns (`if (url.pathname.startsWith("/api/")) return;`) without `respondWith()` | Starlette `FileResponse` already handles `206 Partial Content` byte-range requests needed by iOS `<audio>`. Letting `/api/*` bypass SW preserves Range requests and prevents stale status/history responses. | Caching WAVs in SW CacheStorage (breaks `206` Range requests on Safari and bloats mobile storage). |
| **Cross-Page Active Job Tracking** | Extend `GET /api/health` with lightweight queue/active fields + shared `StudioStateContext` | `Layout.tsx` already polls `/api/health` every 4s. Adding `active_generation_id`, `active_progress`, `active_stage`, `queued_count` lets the mini-bar and toasts work across all pages—even for jobs queued from the laptop! | Polling `/api/system/status` globally (runs `psutil` + recursive `DATA_DIR.rglob` disk calculation on every poll—too heavy!). |
| **Custom Audio Player** | React `AudioPlayer` component backed by hidden `<audio>` element + `StudioStateContext` coordination | Native `<audio controls>` is cramped on 360px screens and lets multiple clips overlap. Custom controls give 42px+ touch targets and sync playback with `MobileMiniBar`. | Third-party audio UI libraries (unnecessary bundle size & dependency churn). |

---

## 6. Code References

### Backend & Tooling
- `start.sh` (lines 1–47): Env vars (`HOST`, `PORT`, `QWEN_TTS_THREADS`, `QWEN_TTS_DEVICE`, offline HF flags) and `uvicorn` exec.
- `scripts/dev.sh` (lines 1–55): Dev mode backend (`:8000 --reload`) + Vite (`:5173`).
- `scripts/build-site.sh` (line 5): Copies `frontend/public/assets/theme.js` to `_site/assets/`.
- `scripts/export_openapi.py` (lines 1–15): Regenerates `openapi.json` from `app.main:app`.
- `backend/app/main.py`:
  - `create_app()` (lines 47–93)
  - `CORSMiddleware` (lines 53–60)
  - `/assets` mount (lines 66–68)
  - `spa(full_path: str)` static/SPA handler (lines 70–88)
- `backend/app/routes/system.py`:
  - `health()` (lines 83–90)
  - `system_status()` (lines 93–144)
- `backend/app/routes/voices.py`:
  - `update_reference()` (`PATCH /api/references/{ref_id}`, lines 212–221)
- `backend/app/config.py`:
  - `FRONTEND_DIST` (line 13), `DATA_DIR` (line 21), `ALLOWED_AUDIO_EXTENSIONS` (line 139).
- `backend/app/db.py`:
  - `get_generation()` (line 436), `queue_counts()` (line 799).
- `backend/app/queue.py`:
  - `Scheduler.current_generation_id` (line 23).
- `backend/tests/test_api.py` (`test_health_and_options`, lines 30–47) & `backend/tests/test_openapi.py` (`test_public_docs_and_schema`, lines 5–16).

### Frontend
- `frontend/vite.config.ts` (lines 1–21): Vite plugins, dev proxy, `outDir: "dist"`.
- `frontend/tsconfig.json` (lines 1–20): `"strict": true`, `"include": ["src"]`.
- `frontend/index.html` (lines 1–14): `<head>` meta tags & `/assets/theme.js`.
- `frontend/public/assets/theme.js` (lines 1–38): `apply(value)` function setting theme attributes.
- `frontend/src/main.tsx` (lines 1–10): App mount & `StrictMode`.
- `frontend/src/App.tsx` (lines 1–26): `BrowserRouter` routes (`/`, `/voices`, `/dialogues`, `/dialogues/:id`, `/history`, `/system`).
- `frontend/src/types.ts` (lines 1–203): `Generation`, `Voice`, `VoiceReference`, `ProjectDetail`, `Line`, `Character`, `STAGE_LABELS`, `STATUS_LABELS`.
- `frontend/src/components/Layout.tsx` (lines 1–117): `NAV_ITEMS`, `Layout`, `/api/health` poll, `.sidebar`, `.topbar`, `.mobile-nav`.
- `frontend/src/components/Common.tsx` (lines 1–87): `AudioPlayer`, `ProgressBar`, `StatusPill`, `Notice`, `EmptyState`, `Spinner`, formatters.
- `frontend/src/components/ReferenceAudio.tsx` (lines 1–121): Mic `MediaRecorder` + file `<input>`.
- `frontend/src/pages/Studio.tsx` (lines 1–538): Single-line generation form, `activeJob` polling, `recent` list.
- `frontend/src/pages/Voices.tsx` (lines 1–419): Voice list, create form, `AddReferenceForm`, `patchRef`, `window.confirm` deletes.
- `frontend/src/pages/Dialogues.tsx` (lines 1–160): Project grid & creation form.
- `frontend/src/pages/DialogueEditor.tsx` (lines 1–713): Characters, `LineEditor`, combine/export, project settings.
- `frontend/src/pages/History.tsx` (lines 1–180): Filters, generation cards, regenerate/delete.
- `frontend/src/pages/System.tsx` (lines 1–224): Machine/Worker/Models/Worker log cards.
- `frontend/src/styles.css` (lines 1–491): CSS tokens and existing desktop/mobile styles.

---

## 7. Detailed Implementation Plan (Sequential Tasks)

Execute these tasks in order. Each step builds on the previous one.

### Phase A: Icons, Manifest, Service Worker & Vite Build Integration

1. **Create icon generator & static PWA icons**
   - **Create `scripts/generate_icons.py`** (pure Python stdlib using `math`, `struct`, `zlib`, `pathlib`) and run it to write:
     - `frontend/public/icons/icon.svg`
     - `frontend/public/icons/icon-192.png` (192×192)
     - `frontend/public/icons/icon-512.png` (512×512)
     - `frontend/public/icons/icon-maskable-512.png` (512×512 full-bleed background `#0b1020`/`#4858cc` with icon art confined inside center 65% safe circle)
     - `frontend/public/icons/apple-touch-icon-180.png` (180×180 opaque rounded/full background for iOS)
   - Design: Match the indigo/cyan/purple acoustic brand (`#4858cc` → `#22d3ee` or `#5541bb`) with crisp white equalizer bars (echoing `site/index.html` favicon and `brand-mark`).

2. **Create Web App Manifest (`frontend/public/manifest.webmanifest`)**
   - JSON manifest:
     - `"id": "/"`
     - `"name": "Qwen3-TTS Studio"`
     - `"short_name": "Qwen3-TTS"`
     - `"description": "Local voice cloning and expressive multi-character dialogue studio"`
     - `"start_url": "/"`
     - `"scope": "/"`
     - `"display": "standalone"`
     - `"orientation": "any"`
     - `"background_color": "#0b1020"`
     - `"theme_color": "#0b1020"`
     - `"icons"`: entries for `icon-192.png` (`any`), `icon-512.png` (`any`), `icon-maskable-512.png` (`maskable`), `icon.svg` (`any`).
     - `"shortcuts"`: `Studio` (`/`), `Voices` (`/voices`), `Dialogues` (`/dialogues`), `History` (`/history`).

3. **Update `frontend/index.html` & `frontend/public/assets/theme.js`**
   - In `frontend/index.html`:
     - Update viewport: `<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />`
     - Add `<meta name="theme-color" content="#0b1020" />`
     - Add `<meta name="mobile-web-app-capable" content="yes" />`
     - Add `<meta name="apple-mobile-web-app-capable" content="yes" />`
     - Add `<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />`
     - Add `<meta name="apple-mobile-web-app-title" content="Qwen3-TTS" />`
     - Add `<link rel="manifest" href="/manifest.webmanifest" />`
     - Add `<link rel="icon" type="image/svg+xml" href="/icons/icon.svg" />`
     - Add `<link rel="apple-touch-icon" sizes="180x180" href="/icons/apple-touch-icon-180.png" />`
   - In `frontend/public/assets/theme.js`:
     - Inside `apply(value)` (right after setting `root.dataset.theme`), update `meta[name="theme-color"]` if present:
       ```js
       const themeColor = document.querySelector('meta[name="theme-color"]');
       if (themeColor) themeColor.setAttribute("content", root.dataset.theme === "light" ? "#f4f6fb" : "#0b1020");
       ```
     - Note: Guarding with `if (themeColor)` keeps `scripts/build-site.sh` (`site/index.html`) 100% compatible.

4. **Create Service Worker (`frontend/public/sw.js`) & Vite Build Plugin (`frontend/vite.config.ts`)**
   - In `frontend/public/sw.js` (plain JS, NOT in `src/` so `tsconfig.json` doesn't try to compile SW globals):
     - Define default values that remain valid JavaScript during Vite dev mode (`./scripts/dev.sh`) and are cleanly replaced during `vite build`:
       ```js
       const RAW_CACHE_NAME = "__SW_CACHE_NAME__";
       const CACHE_NAME = RAW_CACHE_NAME.startsWith("__") ? "qwen3-tts-dev" : RAW_CACHE_NAME;
       const PRECACHE_URLS = /*__SW_PRECACHE_LIST__*/ ["/", "/index.html", "/manifest.webmanifest", "/assets/theme.js"];
       ```
     - In `frontend/vite.config.ts` (`writeBundle()` hook): scan `dist/` after Vite finishes writing files, collect all emitted files (excluding `sw.js` itself and `.map` files), normalize to `/...` (plus `"/"`), compute a short SHA-256 hash of those asset filenames/contents (`qwen3-tts-<hash>`), and replace `"__SW_CACHE_NAME__"` and `/*__SW_PRECACHE_LIST__*/ [...]` inside `dist/sw.js`.
     - `install` event: open `CACHE_NAME`, `cache.addAll(PRECACHE_URLS)` (ignoring individual failures in dev via `Promise.allSettled` or strict `addAll` in prod), do NOT force `skipWaiting()` unconditionally unless first install or receiving `SKIP_WAITING` message (or call `skipWaiting()` on `message` `{ type: "SKIP_WAITING" }`, while calling `skipWaiting()` if `!self.registration.active` so first install activates immediately!).
     - `activate` event: delete all caches whose name starts with `"qwen3-tts-"` and !== `CACHE_NAME`, then `self.clients.claim()`.
     - `fetch` event:
       - If `event.request.method !== "GET"` → `return;`
       - Parse `url = new URL(event.request.url)`.
       - If `url.origin !== self.location.origin` → `return;`
       - **CRITICAL:** If `url.pathname.startsWith("/api/") || url.pathname.startsWith("/docs") || url.pathname.startsWith("/redoc") || url.pathname === "/openapi.json"` → **`return;` (never call `respondWith` on API or audio Range endpoints)**.
       - If `event.request.mode === "navigate"`:
         - Network-first (`fetch(event.request)`); on success cache clone under `"/index.html"` (if `ok` and HTML) and return; on network failure return `caches.match("/index.html")` (so installed PWA still opens offline and displays the "Laptop unreachable" banner).
       - For precached/static assets (`/assets/`, `/icons/`, `/manifest.webmanifest`):
         - Cache-first (`caches.match(event.request)`), falling back to network and updating cache when `res.ok`.
     - `notificationclick` event: close notification, focus existing client window (and navigate to `notification.data?.url || "/"` if supported), or `clients.openWindow(...)`.

---

### Phase B: Backend Endpoints, Headers & Laptop Launcher

5. **Update `backend/app/main.py` (CORS & PWA Cache/MIME Headers)**
   - Replace static localhost-only `allow_origins` with both `allow_origins` AND `allow_origin_regex`:
     ```python
     allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[0-1])\.\d+\.\d+|[\w.-]+\.(local|ts\.net))(:\d+)?$"
     ```
     (Supports both HTTP and HTTPS on localhost, RFC1918 LAN IPs, `.local`, and Tailscale `.ts.net` on any port.)
   - Update `spa(full_path: str)` in `backend/app/main.py` so served files set appropriate headers:
     - If `full_path == "sw.js"`: `FileResponse(str(candidate), media_type="application/javascript", headers={"Cache-Control": "no-cache, no-store, must-revalidate", "Service-Worker-Allowed": "/"})`.
     - If `full_path == "manifest.webmanifest"`: `FileResponse(str(candidate), media_type="application/manifest+json", headers={"Cache-Control": "no-cache"})`.
     - For `index.html` fallback (or `full_path == "index.html"`): `FileResponse(str(index), headers={"Cache-Control": "no-cache"})`.
     - Ensure `candidate.relative_to(FRONTEND_DIST.resolve())` path-traversal guard remains intact!

6. **Update `backend/app/routes/system.py` (`/api/health`) & Regenerate `openapi.json`**
   - Extend `GET /api/health` in `backend/app/routes/system.py` while keeping all existing keys (`status`, `worker_alive`, `worker_model`, `scheduler_active`):
     - Query `queue = db.queue_counts()`, `active_id = runtime.scheduler.current_generation_id if runtime.scheduler else None`, `active_gen = db.get_generation(active_id) if active_id else None`.
     - Return additional keys:
       - `queued_count`: `queue.get("queued", 0)`
       - `generating_count`: `queue.get("generating", 0)`
       - `active_generation_id`: `active_id`
       - `active_progress`: `active_gen.get("progress") if active_gen else None`
       - `active_stage`: `active_gen.get("stage") if active_gen else None`
   - Run `.venv/bin/python scripts/export_openapi.py` and confirm `openapi.json` stays synced so `backend/tests/test_openapi.py` passes.

7. **Create `scripts/show_qr.py` & Enhance `start.sh` / `scripts/dev.sh` / `README.md`**
   - **`scripts/show_qr.py`:**
     - Arguments: `--url <URL>` (or `--port <PORT> --scheme http|https`) and `--all` to list detected LAN + Tailscale URLs.
     - Detects primary LAN IPv4 (UDP socket connect trick to `10.255.255.255:1` / `192.0.2.1:80`, zero packets sent, fallback `ip -4 -o addr` / `hostname -I`), and checks `tailscale status --json` (short timeout, ignores errors if Tailscale isn't logged in) to report MagicDNS hostname / `100.x` IP and whether `tailscale serve` is active.
     - Renders QR code using `qrencode -t UTF8 -m 2` when installed; otherwise uses an embedded compact pure-Python QR byte-mode encoder rendering UTF-8 half-blocks (`▀▄█ `).
   - **`start.sh`:**
     - Parse CLI flags `--lan`, `--https`, `--qr`, `-h|--help` cleanly before exporting env vars:
       - `--lan`: sets `HOST="0.0.0.0"` (if not overridden) and enables QR display.
       - `--https`: enables TLS (`USE_HTTPS=1`).
         - If `TLS_CERT` and `TLS_KEY` are set and readable, use them.
         - Otherwise generate/reuse certs in `${QWEN_TTS_DATA_DIR:-$ROOT/data}/certs/`:
           - Prefer `mkcert` if available on PATH (generating SAN cert for `localhost 127.0.0.1 ::1` + detected LAN IP + Tailscale IP/DNS).
           - Fallback to `openssl req -x509 -newkey rsa:2048 -nodes -days 365 ...` with SubjectAltName config covering `localhost`, `127.0.0.1`, detected LAN IP, and Tailscale IP/DNS (and regenerate if the detected LAN IP changed!).
         - Pass `--ssl-certfile` and `--ssl-keyfile` to `uvicorn`.
       - When `HOST=0.0.0.0` or `--qr` is active, call `.venv/bin/python "$ROOT/scripts/show_qr.py"` (or `python3`) printing the primary phone URL, QR code, and a 2-line reminder about Tailscale Serve (`tailscale serve --bg ${PORT}`) for zero-warning trusted HTTPS on iOS/Android.
       - Also make sure `exec uvicorn ...` still replaces the shell cleanly for Ctrl+C signal handling.
   - **`scripts/dev.sh`:**
     - Support `--lan` flag so Vite runs with `--host 0.0.0.0` and backend binds `0.0.0.0`, printing the QR code for `:5173`.
   - **`README.md`:**
     - Add a concise **"Use from your phone (PWA)"** section documenting `./start.sh --lan`, `./start.sh --https`, and `tailscale serve --bg 8000` (recommended for iOS & Android microphone recording + 1-tap PWA installation).

---

### Phase C: PWA Context, First-Visit Install Prompt, Shared Job/Audio State & Toasts

8. **Create `frontend/src/pwa.tsx` (Early Listener + React Provider)**
   - Declare TypeScript interface `BeforeInstallPromptEvent extends Event` (`prompt(): Promise<void>; userChoice: Promise<{ outcome: "accepted" | "dismissed" }>`).
   - Capture `window.addEventListener("beforeinstallprompt", ...)` and `window.addEventListener("appinstalled", ...)` at module load time (or before `createRoot` renders in `main.tsx`) so the event is **never lost** while React initializes!
   - Register `/sw.js` cleanly when `'serviceWorker' in navigator` and `window.isSecureContext`:
     - Detect waiting SW updates (`registration.waiting` and `updatefound`) and expose `swUpdateAvailable` + `applySwUpdate()`.
     - Listen for `controllerchange` to reload once after user accepts update.
   - Detect environment:
     - `isStandalone`: `window.matchMedia("(display-mode: standalone)").matches || (navigator as any).standalone === true`.
     - `isIos`: `/iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1)`.
     - `isSafari`: `/Safari/.test(navigator.userAgent) && !/CriOS|FxiOS|EdgiOS|Chrome|Android/.test(navigator.userAgent)`.
     - `isSecureContext`: `window.isSecureContext`.
   - Manage `localStorage` dismissal key `"qwen3-tts-install-dismissed"` (store JSON `{ at: number }` or `"1"` so dismissal persists across reloads, while allowing `openInstallPrompt()` from **System** anytime).

9. **Create `frontend/src/components/InstallPrompt.tsx`**
   - Renders only when `(!isStandalone && !dismissed && delayElapsed) || forceOpen`.
   - Responsive sheet UI: fixed bottom sheet just above `.mobile-nav` on mobile (`<= 820px`), compact floating card on desktop (`> 820px`).
   - Three clear modes:
     1. **`canNativeInstall` (Chromium HTTPS / localhost):**
        - Title: *"Install Qwen3-TTS Studio"*
        - Copy: *"Add to your home screen for full-screen controls and fast launch."*
        - Primary button: **Install app** (`triggerInstall()`) + **Not now** (`dismiss()`).
     2. **`isIos` (iPhone / iPad Safari):**
        - Title: *"Install on iPhone / iPad"*
        - Ordered 2-step visual instructions: *"1. Tap **Share** (`⎋`) in Safari's bar · 2. Choose **Add to Home Screen**"*.
        - If `!isSecureContext`: subtle amber hint noting microphone recording in Voices requires HTTPS (e.g., `tailscale serve` or `./start.sh --https`).
        - Button: **Got it** (`dismiss()`).
     3. **`!isSecureContext && !isIos` (Android / desktop over plain HTTP LAN):**
        - Title: *"Use as an app on your phone"*
        - Honest explanation: *"Browser 1-tap install and microphone recording require HTTPS over LAN. You can still pin a shortcut now, or switch your laptop server to HTTPS / Tailscale."*
        - Steps: *"Tap your browser menu (`⋮`) → **Add to Home screen**"* + link button **"Setup guide (System)"** navigating to `/system` + **Dismiss**.

10. **Create `frontend/src/context/StudioStateContext.tsx`**
    - Provides global reactive state across all routes:
      - **Health & Online status**: Polls `/api/health` every 3s when a job is active or queued (`active_generation_id || queued_count > 0`) and every 4–5s otherwise (replacing the isolated poll inside `Layout.tsx`). Tracks `health` and `online`.
      - **Active Job Tracking (`activeGeneration`)**:
        - When `health.active_generation_id` changes or `trackGeneration(gen)` is called (on submit in `Studio.tsx`, `DialogueEditor.tsx`, `History.tsx`), fetches `GET /api/generations/${id}` (and polls at 1s while active).
        - When a tracked or polled generation ID transitions from `queued`/`generating` → `done`/`error`:
          - Emits an **in-app Toast** (`"Speech ready · 4.2s"` with **"Play"** and **"Open"** buttons, or `"Generation failed"` error toast).
          - If user enabled notifications (`notifyEnabled` in `localStorage` key `"qwen3-tts-notify"` and `Notification.permission === "granted"`), triggers a notification (via `navigator.serviceWorker?.ready` → `reg.showNotification(...)` when available, falling back to `new Notification(...)`).
          - Loads the finished clip into `miniPlayer` automatically (paused, ready to tap Play!).
      - **Shared Audio Coordinator (`currentAudio`, `isPlaying`, `playAudio(item)`, `togglePlay()`, `seekAudio()`, etc.)**:
        - Holds a single shared `<audio>` element (or coordinates active URL + ref callbacks) so pressing Play on any `AudioPlayer` or in `MobileMiniBar` pauses any previously playing clip, and `MobileMiniBar` can control play/pause/seek seamlessly even if the user navigates to another tab!
        - *Design note:* Holding a single hidden `<audio>` engine inside `StudioStateContext` (or syncing custom `AudioPlayer` instances via context events) guarantees **uninterrupted playback even when switching between Studio, History, and Dialogues on mobile!** Make sure `StudioStateContext` owns the active `<audio>` element for the mini-player (or all `AudioPlayer` components delegate playback state to `StudioStateContext`'s audio controller when triggered!). Let's specify: `StudioStateContext` owns one master `HTMLAudioElement` (`masterAudioRef`) storing `{ src, title, subtitle, linkTo, currentTime, duration, playing }`. Any `<AudioPlayer src title />` checks if `activeSrc === src` to render live time/progress & Play/Pause! Switching tabs keeps audio playing cleanly in `MobileMiniBar`!
      - **Confirm Dialog State (`confirm(options) => Promise<boolean>`)**:
        - Global async promise-based confirmation sheet rendered cleanly in `Layout`, replacing all `window.confirm(...)` calls.
      - **Notifications Helper**:
        - Exposes `notifyEnabled`, `notificationSupported`, `notificationPermission`, `setNotifyEnabled(bool)` (calls `Notification.requestPermission()` only inside explicit click handler!).

11. **Create `frontend/src/components/MobileMiniBar.tsx`, `frontend/src/components/ToastRack.tsx`, and `ConfirmDialog` in `Common.tsx`**
    - **`MobileMiniBar.tsx`:**
      - Positioned fixed above `.mobile-nav` on mobile (`<= 820px`), and unobtrusive floating bottom-right pill on desktop when active/playing.
      - **Active state:** Shows pulsing cyan/accent dot, progress bar, stage label (`Generating speech · 48%`), queued badge (`+2 queued` if `queued_count > 0`), and line text snippet. Tap opens `/` (or `/dialogues/:id` if `project_id` exists).
      - **Audio ready / playing state:** Shows Play/Pause button (40×40px touch target), title/snippet, `0:03 / 0:08` time, thin progress scrubber line, and Close (`✕`) button.
    - **`ToastRack.tsx`:**
      - Displays dismissible transient toasts (`info`, `success`, `error`) with optional action button (e.g., `Play`, `View`), auto-dismissing after ~5s (longer on error or interactive actions).
    - **`ConfirmDialog` in `Common.tsx`:**
      - Accessible `role="dialog" aria-modal="true"` sheet/modal with title, body message, **Cancel** button, and **Confirm / Delete** button (`btn-danger` or `btn-primary`), supporting Escape key and backdrop click.

---

### Phase D: Mobile-First UI Overhaul Across Shell & Pages

12. **Update `frontend/src/main.tsx` & `frontend/src/components/Layout.tsx`**
    - Wrap `<App />` in `<PwaProvider>` and `<StudioStateProvider>`.
    - Update `Layout.tsx`:
      - `.mobile-nav`: keep **exactly 5 primary NavLinks** (`Studio`, `Voices`, `Dialogues`, `History`, `System`). Remove the 6th `Docs` link from `.mobile-nav` (keep `API docs` in desktop `.sidebar` and add it inside `System.tsx`).
      - `.topbar`: add `padding-top: max(8px, env(safe-area-inset-top))` on mobile standalone mode; display concise worker status (`Ready · 0.6B`, `Generating 42%`, `Offline`), quick **Install** icon button when `canNativeInstall && !isStandalone`, and theme picker.
      - Offline Banner: When `!online`, render a prominent `.notice.notice-warn` right above `<Outlet />`: *"Laptop server unreachable — make sure `./start.sh --lan` is running on your laptop and your phone is on the same Wi-Fi or Tailscale."*
      - Mount `<ToastRack />`, `<MobileMiniBar />`, `<InstallPrompt />`, and `<ConfirmDialog />`.
      - Adjust `.content` bottom padding on mobile dynamically (e.g., class `has-minibar` on `.app-shell` when `MobileMiniBar` is visible) so page content never gets obscured behind both `.mobile-minibar` and `.mobile-nav`!

13. **Upgrade `AudioPlayer` in `frontend/src/components/Common.tsx`**
    - Replace native `<audio controls>` with a custom touch-friendly player powered by `StudioStateContext`'s master audio controller:
      - 42×42px Play/Pause circular/rounded button.
      - Interactive `<input type="range">` scrubber (`0` to `duration`, `step=0.05`) styled cleanly with `--accent`.
      - Tabular time readout (`0:00 / 0:06` or `"Tap play"` before metadata loads).
      - Compact `WAV` download link (`download=1`).
    - Retain `AudioPlayer({ src, title, linkTo })` backwards compatibility for all call sites (`title` optional).

14. **Improve `frontend/src/pages/Studio.tsx`**
    - Compact mobile mode tabs (`Cloned` / `Preset 1.7B` labels or responsive subtitle tags).
    - Wrap the verbose Base/CustomVoice direction explanation `<Notice>` on mobile behind a compact 1-line summary + `"Details"` toggle button (expanded by default on desktop `> 820px`, collapsed by default on mobile `<= 820px` unless there's an error/warning the user needs to see—even warnings stay compact 1-2 lines with expand!).
    - Add a quick **Clear** button inside/beside the text field header when `text.length > 0`.
    - Make **Generate speech** CTA full-width on mobile (`width: 100%`), remove/shorten verbose desktop CPU hint on narrow screens.
    - On `submit()` / `regenerate()`: call `trackGeneration(gen)` from `StudioStateContext`, and on mobile (`window.innerWidth <= 820`), smoothly scroll `#studio-current-job` into view so progress & playback are immediately visible.

15. **Improve `frontend/src/components/ReferenceAudio.tsx` & `frontend/src/pages/Voices.tsx`**
    - **`ReferenceAudio.tsx`:**
      - Check `window.isSecureContext` on render: if `false`, show an inline `Notice` (`kind="info"`): *"Microphone recording requires HTTPS on mobile. Upload a clip or Voice Memo below, or connect over HTTPS / Tailscale."* and disable/deprioritize the Record button rather than letting the user fail after tapping.
      - When `active` (recording): display pulsing indicator, live progress bar (`seconds / 60`), large **Stop & preview** button, and **Cancel**.
      - Expand MIME extension inference (`aac`, `mp4` → `m4a`, `ogg` → `ogg`, `wav` → `wav`, `mpeg` → `mp3`, fallback `webm`).
      - Replace raw unstyled file input appearance with a clean styled file-picker button label (`Choose audio file`) + hidden `<input type="file">` (still `aria-label` accessible!) alongside `Record voice`.
    - **`Voices.tsx`:**
      - Add explicit **Save transcript** button (or Save/Saved indicator) for each reference transcript input alongside `onBlur` auto-save.
      - Add inline **Emotion tag** and **Delivery tag** `<select>` controls on existing references wired to `patchRef(ref, { emotion_tag, delivery_tag })` so users don't have to delete and re-upload a clip to fix tags.
      - Replace both `window.confirm(...)` calls (`deleteVoice`, `deleteRef`) with `useConfirm()`.

16. **Improve `frontend/src/pages/Dialogues.tsx` & `frontend/src/pages/DialogueEditor.tsx`**
    - **`Dialogues.tsx`:** Replace `window.confirm(...)` with `useConfirm()`.
    - **`DialogueEditor.tsx`:**
      - Add responsive mobile sub-navigation state `mobileTab: "lines" | "cast" | "export"` (shown ONLY below `820px` via CSS `.mobile-subtabs`; desktop `> 820px` renders all sections in the existing 2-column `.editor-grid`).
        - Tab labels with live counts: `Lines (${project.lines.length})`, `Cast (${project.characters.length})`, `Export`.
      - Collapse the lengthy `"How direction works here:"` notice on mobile behind a toggle or single-line summary.
      - Inside **`LineEditor`**:
        - Add `showControls` toggle (collapsed by default on mobile `<= 820px`, always expanded on desktop `> 820px`) displaying a compact summary pill (`Spanish · neutral` or `English · anger · shout`) that expands Language / Emotion / Delivery / Seed inputs on tap!
        - Call `trackGeneration(...)` when triggering `generateLine` or `generateProject` so `MobileMiniBar` & toasts immediately activate!
      - Replace all 4 `window.confirm(...)` calls (`deleteCharacter`, `deleteLine`, `generateProject(false)`, `deleteProject`) with `useConfirm()`.

17. **Improve `frontend/src/pages/History.tsx` & `frontend/src/pages/System.tsx`**
    - **`History.tsx`:** Replace `window.confirm(...)` with `useConfirm()`; call `trackGeneration(gen)` on `regenerate` so `MobileMiniBar` tracks replayed takes.
    - **`System.tsx`:** Add a **"Mobile app & connection"** card near the top of the page:
      - Connection security status (`Secure context (HTTPS / localhost)` vs `Non-secure HTTP (LAN)` with concise Tailscale / `--https` tip).
      - Install state (`Installed standalone app` vs `Running in browser tab`) + **"Install app / View instructions"** button calling `openInstallPrompt()`.
      - **Completion alerts** toggle (`Notify when speech is ready`) + `"Test notification"` button when permitted.
      - **Developer API docs** button/link opening `/docs` (relocated from the crowded mobile bottom nav).

18. **Polish `frontend/src/styles.css`**
    - Add styles for:
      - Safe-area insets (`env(safe-area-inset-top)`, `env(safe-area-inset-bottom)`).
      - 5-item `.mobile-nav` + `.mobile-minibar` + `.has-minibar` `.content` bottom clearance (`calc(148px + env(safe-area-inset-bottom))`).
      - `.toast-rack` & `.toast`.
      - `.install-sheet` & `.install-steps`.
      - `.modal-backdrop` & `.confirm-sheet`.
      - `.audio-player` (42px play button, custom range track, tabular time).
      - `.mobile-subtabs` & `.line-summary-btn` (hidden on desktop `> 820px`, shown on mobile `<= 820px`).
      - `.file-picker-btn` (touch-friendly upload label), `.rec-meter` (60s visual bar).
      - `touch-action: manipulation` on buttons/links/selects to eliminate 300ms tap delay / accidental double-tap zoom.

---

## 8. Edge Cases, Security & Performance Considerations

1. **iOS Safari `<audio>` Byte-Range & Service Worker Pitfall:**
   - iOS Safari sends `Range: bytes=0-1` before playing WAV audio. Starlette `FileResponse` handles `206 Partial Content`. **Never intercept `/api/*` in `sw.js`** — even passing through `event.respondWith(fetch(event.request))` can strip or alter headers on some Safari versions; simply `return` synchronously without calling `event.respondWith()`.
2. **Audio Playback Continuity Across Routes:**
   - Because `StudioStateContext` owns the master `HTMLAudioElement`, navigating from `Studio` to `History` or `Voices` will **not** cut off audio playback, and playing a new clip automatically pauses the previous one. Clean up `audio.pause()` / event listeners on unmount.
3. **Stale Service Worker Cache After Rebuilding Frontend:**
   - `main.py` MUST serve `/sw.js` with `Cache-Control: no-cache, no-store, must-revalidate` and `index.html` with `Cache-Control: no-cache`. `vite.config.ts` MUST inject a fresh hash into `CACHE_NAME` on every build so old caches are evicted on activate.
4. **Insecure Origin (`http://192.168.x.x:8000`) Behavior:**
   - Over non-HTTPS LAN IP, `window.isSecureContext === false`, `navigator.serviceWorker` is `undefined`, `beforeinstallprompt` never fires, `Notification` API is unavailable, and `navigator.mediaDevices` is `undefined`.
   - Every browser feature check (`pwa.tsx`, `StudioStateContext.tsx`, `ReferenceAudio.tsx`, `System.tsx`) MUST guard against missing `navigator.serviceWorker`, `window.Notification`, and `navigator.mediaDevices` without throwing runtime exceptions!
5. **`start.sh --https` Self-Signed Cert Regeneration:**
   - Laptops change Wi-Fi IPs frequently. If using `openssl` fallback in `data/certs/`, compare stored SAN metadata (e.g., `data/certs/san.txt`) against current detected IPs and regenerate automatically if the LAN IP changed.
6. **Memory / Polling Efficiency on Mobile:**
   - Keep `/api/health` lightweight (`db.queue_counts()` is a tiny indexed `GROUP BY` on SQLite, plus `db.get_generation(active_id)` single primary-key lookup). Do NOT poll `/api/system/status` globally because `psutil` + `rglob` disk scanning runs on every call.
   - Pause or slow background polling when `document.visibilityState === "hidden"` (except optionally polling once on `visibilitychange` back to `"visible"` so mobile battery isn't drained when backgrounded!).
7. **Security Posture on LAN:**
   - Qwen3-TTS Studio has **no authentication** (`backend/app/api_docs.py`). Never expose port 8000 to untrusted public networks. Document this clearly in `--lan` startup output and `README.md`.
8. **Shared `theme.js` with `site/`:**
   - `scripts/build-site.sh` copies `frontend/public/assets/theme.js` to `_site/assets/`. Keep all DOM queries in `theme.js` null-checked (`if (themeColor) ...`).

---

## 9. Testing & Validation Strategy

### Automated Verification Commands
Run after implementation completes:

1. **Generate icons & check OpenAPI contract:**
   ```bash
   .venv/bin/python scripts/generate_icons.py
   .venv/bin/python scripts/export_openapi.py
   git diff --exit-code openapi.json || true   # commit updated openapi.json if health schema changed
   ```
2. **Backend test suite (must pass 100%, including new tests):**
   ```bash
   cd backend && ../.venv/bin/python -m pytest tests -v
   ```
   - Add tests in `backend/tests/test_api.py` covering:
     - `GET /api/health` includes `queued_count`, `generating_count`, `active_generation_id`, `active_progress`, `active_stage`.
     - Serving built/mocked `sw.js` and `manifest.webmanifest` (using `monkeypatch.setattr(app_main, "FRONTEND_DIST", tmp_path)` with temporary files so tests do not require `frontend/dist/` to be prebuilt) returns `Cache-Control: no-cache, no-store, must-revalidate` + `application/javascript` for `/sw.js`, `application/manifest+json` for `/manifest.webmanifest`, and `Cache-Control: no-cache` for `index.html`.
     - CORS allows private LAN/Tailscale origins (e.g., `https://laptop.tailnet.ts.net` and `http://192.168.1.50:5173`) and rejects arbitrary public origins (e.g., `https://evil.example`).
3. **Frontend TypeScript typecheck & Vite build:**
   ```bash
   cd frontend && npm run build
   ```
   - Verify generated output contains:
     - `frontend/dist/manifest.webmanifest`
     - `frontend/dist/sw.js` with non-placeholder `CACHE_NAME` and hashed `/assets/*.js` + `/assets/*.css` precache URLs
     - `frontend/dist/icons/icon-192.png`, `icon-512.png`, `icon-maskable-512.png`, `apple-touch-icon-180.png`, `icon.svg`
4. **Shell & Script Validation:**
   ```bash
   bash -n start.sh scripts/dev.sh scripts/build-site.sh
   .venv/bin/python scripts/show_qr.py --url http://192.168.1.50:8000
   ```
5. **Static Site Build Smoke Check:**
   ```bash
   ./scripts/build-site.sh
   ```
   Confirm `theme.js` changes do not error in `_site/`.

### Manual & Viewport Verification Scenarios
1. **Desktop + Mobile Viewport Emulation (Playwright or DevTools at `390×844` and `360×800`):**
   - Check zero horizontal page overflow (`document.documentElement.scrollWidth <= window.innerWidth`) on all routes (`/`, `/voices`, `/dialogues`, `/dialogues/:id`, `/history`, `/system`) in both Dark and Light themes.
   - Verify 5-tab `.mobile-nav` spacing and touch target sizes (`>= 40px`).
   - Verify first-visit `InstallPrompt` renders automatically when `localStorage` is clean, dismisses cleanly, and re-opens via `System → Install app`.
   - Start a fake-engine generation (`QWEN_TTS_FAKE_ENGINE=1`), switch tabs, verify `MobileMiniBar` displays progress, toast fires on completion, and `AudioPlayer` + `MobileMiniBar` play/pause/seek smoothly.
   - Verify `ConfirmDialog` replaces `window.confirm` across delete/regenerate actions.
   - Verify `DialogueEditor` mobile 3-tab switcher (`Lines` / `Cast` / `Export`) and collapsible line controls.
   - Verify offline/unreachable banner appears if backend stops while PWA shell stays loaded from Service Worker cache.
2. **Real Phone End-to-End Check:**
   - Start `./start.sh --lan` (and test via `tailscale serve --bg 8000` or `./start.sh --https`), scan terminal QR code with Android & iOS phones.
   - Verify Android native install prompt (`beforeinstallprompt` over HTTPS) and iOS Safari Share → Add to Home Screen flow + icon + standalone status bar.
   - Verify microphone recording in `Voices` over HTTPS and proactive fallback hint over plain HTTP LAN.

---

## 10. Acceptance Criteria

Implementation is complete when **all** of the following hold:
1. `./start.sh` without flags still binds `127.0.0.1:8000` cleanly; `./start.sh --lan` binds `0.0.0.0`, displays reachable URL(s), and renders a valid UTF-8 QR code in the terminal; `./start.sh --https` starts Uvicorn over TLS.
2. `frontend/dist/` includes a valid `manifest.webmanifest`, all 5 icons (`icon.svg`, `icon-192.png`, `icon-512.png`, `icon-maskable-512.png`, `apple-touch-icon-180.png`), and a built `sw.js` containing the hashed JS/CSS bundle filenames.
3. FastAPI serves `/sw.js` with `no-cache, no-store, must-revalidate` and `/manifest.webmanifest` with `application/manifest+json`, allows LAN/Tailscale CORS origins, and never intercepts `/api/*` in `sw.js`.
4. First-visit `InstallPrompt` appears automatically when not running standalone and adapts cleanly across Chromium `beforeinstallprompt`, iOS Safari, and insecure HTTP LAN contexts, without breaking if dismissed or re-opened from `System`.
5. Mobile UI (`<= 820px`) renders 5 bottom tabs, zero horizontal overflow across all 6 routes, custom `AudioPlayer` + persistent `MobileMiniBar` audio/progress across tab switches, completion toasts (+ optional Web Notifications), `DialogueEditor` 3-tab mobile view, inline tag/transcript Save in `Voices`, HTTPS check in `ReferenceAudio`, and custom `ConfirmDialog` sheets (zero `window.confirm` remaining in `frontend/src/`).
6. `cd frontend && npm run build` exits 0 with zero TypeScript errors.
7. `cd backend && ../.venv/bin/python -m pytest tests -v` passes all tests (existing 14 + new PWA/health/header/CORS tests).

---

## 11. Risks & Open Questions

### Known Risks
- **Self-Signed Cert Friction on Phones:** Android Chrome will **not** trigger `beforeinstallprompt` on an untrusted self-signed `--https` certificate, and iOS Safari requires manually installing + trusting the certificate in iOS Settings. **Mitigation:** Document `tailscale serve --bg 8000` prominently in startup output, `README.md`, and `System.tsx` as the zero-friction trusted-HTTPS solution, while keeping `--https` (`mkcert`/`openssl`) available for purely offline LANs.
- **iOS Web Push / Background Notifications Limitation:** On iOS, standard in-page `new Notification(...)` does not work when Safari is backgrounded unless triggered inside an installed Home Screen PWA (iOS 16.4+) with active page/SW context. **Mitigation:** Treat Web Notifications as progressive enhancement and always show reliable in-app toasts + `MobileMiniBar` status on return.
- **`frontend/tsconfig.tsbuildinfo` Churn:** Running `npm run build` updates the tracked `frontend/tsconfig.tsbuildinfo` file; commit or inspect git diff cleanly.

### Assumptions Made (Confirm Only If Changing Scope)
- **Assumption 1:** Users on the same Wi-Fi/Tailscale are trusted (no authentication layer added).
- **Assumption 2:** `scripts/install.sh` continues to run `npm ci && npm run build`, which will automatically generate `dist/sw.js` cleanly because `generate_icons.py` pre-commits the static PNG/SVG icons into `frontend/public/icons/`.

---

## 12. Implementation Checklist

### Phase A — PWA Assets & Build
- [ ] Create `scripts/generate_icons.py` and generate `frontend/public/icons/{icon.svg,icon-192.png,icon-512.png,icon-maskable-512.png,apple-touch-icon-180.png}`
- [ ] Create `frontend/public/manifest.webmanifest` with icons, standalone mode, and shortcuts
- [ ] Update `frontend/index.html` with viewport-fit, `theme-color`, Apple/Android meta tags, manifest, and icon links
- [ ] Update `frontend/public/assets/theme.js` to sync `<meta name="theme-color">` safely (preserving `site/` compatibility)
- [ ] Create `frontend/public/sw.js` (app-shell cache, offline navigation fallback, strict `/api/*` bypass, notification click)
- [ ] Add build-time precache injection plugin in `frontend/vite.config.ts`

### Phase B — Backend & Server Launcher
- [ ] Create `scripts/show_qr.py` (`qrencode` + pure-Python UTF-8 fallback + LAN/Tailscale IP detection)
- [ ] Update `start.sh` (`--lan`, `--https`, `--qr`, cert helper, QR printout, Tailscale hint)
- [ ] Update `scripts/dev.sh` (`--lan` support + QR printout)
- [ ] Update `backend/app/main.py` (LAN/Tailscale CORS regex, `/sw.js` + `/manifest.webmanifest` + `index.html` cache/MIME headers)
- [ ] Extend `GET /api/health` in `backend/app/routes/system.py` and run `scripts/export_openapi.py`
- [ ] Document mobile/PWA connection workflow in `README.md`

### Phase C — Frontend PWA, State & Mini-Bar
- [ ] Create `frontend/src/pwa.tsx` (`beforeinstallprompt` early capture, SW update detection, iOS/Android/secure-context state)
- [ ] Create `frontend/src/components/InstallPrompt.tsx` (Chromium native, iOS Safari guide, HTTP LAN fallback)
- [ ] Create `frontend/src/context/StudioStateContext.tsx` (health/active job polling, shared `<audio>` controller, toast queue, Web Notifications, `useConfirm`)
- [ ] Create `frontend/src/components/MobileMiniBar.tsx` and `frontend/src/components/ToastRack.tsx`
- [ ] Add `ConfirmDialog` and upgraded touch `AudioPlayer` to `frontend/src/components/Common.tsx`

### Phase D — Mobile UI Polish Across Shell & Pages
- [ ] Update `frontend/src/main.tsx` and `frontend/src/components/Layout.tsx` (5-tab mobile nav, compact topbar, offline banner, mount prompt/mini-bar/toasts/confirm)
- [ ] Update `frontend/src/pages/Studio.tsx` (compact mobile hints, clear button, full-width CTA, auto-scroll to job, `trackGeneration`)
- [ ] Update `frontend/src/components/ReferenceAudio.tsx` (proactive HTTPS check, 60s meter, styled picker, broader MIME extensions)
- [ ] Update `frontend/src/pages/Voices.tsx` (explicit transcript Save, editable emotion/delivery tags, `useConfirm`)
- [ ] Update `frontend/src/pages/Dialogues.tsx` and `frontend/src/pages/DialogueEditor.tsx` (3-tab mobile layout, collapsible line direction controls, `trackGeneration`, `useConfirm`)
- [ ] Update `frontend/src/pages/History.tsx` (`trackGeneration`, `useConfirm`) and `frontend/src/pages/System.tsx` (Mobile app & connection card, Notifications toggle, API docs link)
- [ ] Update `frontend/src/styles.css` (safe areas, mini-bar, toasts, install sheet, confirm modal, custom audio player, mobile sub-tabs, touch polish)

### Phase E — Verification
- [ ] Add backend tests in `backend/tests/test_api.py` (health fields, SW/manifest headers, CORS regex)
- [ ] Run `cd backend && ../.venv/bin/python -m pytest tests -v`
- [ ] Run `cd frontend && npm run build` and verify `dist/sw.js`, `dist/manifest.webmanifest`, and `dist/icons/*`
- [ ] Run `bash -n start.sh scripts/dev.sh scripts/build-site.sh`, `.venv/bin/python scripts/show_qr.py --url http://192.168.1.50:8000`, and `./scripts/build-site.sh`
- [ ] Verify mobile viewports (`390×844` / `360×800`) and real device PWA install + audio + mic behavior
