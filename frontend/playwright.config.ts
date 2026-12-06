import { defineConfig } from "@playwright/test";

// The smoke test drives the composed app: the API serves the built SPA on one origin, so the
// base URL is that origin. CI installs Chromium with `npx playwright install --with-deps
// chromium` and uses its own browser. Locally, PLAYWRIGHT_CHROMIUM_PATH can name an installed
// Chromium binary to launch instead.
const executablePath = process.env.PLAYWRIGHT_CHROMIUM_PATH;

export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  reporter: [["list"]],
  use: {
    baseURL: process.env.SMOKE_BASE_URL ?? "http://localhost:8000",
    trace: process.env.CI ? "retain-on-failure" : "off",
    launchOptions: executablePath ? { executablePath } : {},
  },
});
