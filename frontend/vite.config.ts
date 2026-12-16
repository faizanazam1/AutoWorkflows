/// <reference types="vitest/config" />
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import { configDefaults } from "vitest/config";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    outDir: "dist",
  },
  server: {
    // Same origin in dev as in production (ADR-0006): the API runs on :8000 and is proxied.
    proxy: {
      "/api": "http://localhost:8000",
      "/hooks": "http://localhost:8000",
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    // The Playwright smoke test (e2e/) runs under `npm run e2e`, not under Vitest.
    exclude: [...configDefaults.exclude, "e2e/**"],
  },
});
