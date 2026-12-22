/// <reference types="vitest/config" />
// The web client (ADR-0067): a static app, served by the API process at `/`.
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

import { thirdPartyLicenses } from "./scripts/licenses.mjs";
import { serviceWorker } from "./scripts/serviceWorker.mjs";

export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
    // The licenses of what the app is built from, served with it (REPO-015, ADR-0171).
    thirdPartyLicenses(),
    // Installable on phones and computers (UX-001); the service worker caches
    // only the app's own files and never the API, and shows notifications (UX-004, ADR-0101, ADR-0166).
    serviceWorker(),
  ],
  build: { outDir: "dist", sourcemap: false },
  // `pnpm vite` serves the app against an API on the default published port.
  // The unit tests live in tests/web, outside the app (ADR-0067).
  server: { proxy: { "/v1": "http://127.0.0.1:8080" }, fs: { allow: [".", "../../tests/web"] } },
  test: { dir: "../../tests/web/unit", environment: "jsdom" },
});
