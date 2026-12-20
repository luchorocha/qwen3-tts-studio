import { createHash } from "node:crypto";
import { readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

/**
 * Stamp dist/sw.js with the exact precache list of this build plus a content
 * hash of those filenames, so every rebuild produces a fresh CACHE_NAME and
 * the previous build's caches are evicted on activate.
 *
 * Zero npm dependencies: plain node:fs / node:crypto inside a writeBundle hook.
 */
function serviceWorkerPrecache(): Plugin {
  return {
    name: "qwen3-sw-precache",
    apply: "build",
    writeBundle(options) {
      const outDir = options.dir;
      if (!outDir) return;
      const swPath = join(outDir, "sw.js");
      let sw: string;
      try {
        sw = readFileSync(swPath, "utf8");
      } catch {
        return; // public/sw.js was not emitted; nothing to stamp.
      }

      const urls: string[] = [];
      const hash = createHash("sha256");
      const walk = (dir: string) => {
        for (const entry of readdirSync(dir)) {
          const full = join(dir, entry);
          if (statSync(full).isDirectory()) {
            walk(full);
            continue;
          }
          const rel = relative(outDir, full);
          if (rel === "sw.js" || rel.endsWith(".map")) continue;
          const url = "/" + rel.split(sep).join("/");
          urls.push(url);
          hash.update(url);
          hash.update(readFileSync(full));
        }
      };
      walk(outDir);
      urls.sort();
      if (!urls.includes("/")) urls.unshift("/");

      const short = hash.digest("hex").slice(0, 12);
      const cacheName = `qwen3-tts-${short}`;
      const list = JSON.stringify(urls, null, 2);

      let next = sw.replace(
        /\/\*__SW_PRECACHE_LIST__\*\/\s*\[[\s\S]*?\]/,
        `/*__SW_PRECACHE_LIST__*/ ${list}`,
      );
      next = next.replace(/__SW_CACHE_NAME__/g, cacheName);
      if (next !== sw) writeFileSync(swPath, next);
    },
  };
}

export default defineConfig({
  plugins: [react(), serviceWorkerPrecache()],
  server: {
    port: 5173,
    proxy: {
      "/docs": "http://127.0.0.1:8000",
      "/openapi.json": "http://127.0.0.1:8000",
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
  },
});
