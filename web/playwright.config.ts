import { defineConfig, devices } from "@playwright/test";

/**
 * Web e2e on mock data (FR-52): no backend, no network. `make e2e` builds once and serves the standalone production
 * build, because dev-mode overlays and unminified bundles would skew the accessibility and timing checks.
 * Run with --trace off unless a failure needs a trace (CLAUDE.md environment notes).
 */
const PORT = Number(process.env.E2E_PORT ?? 3100);
const baseURL = `http://127.0.0.1:${PORT}`;

export default defineConfig({
  testDir: "e2e",
  timeout: 30_000,
  expect: { timeout: 7_000 },
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL,
    trace: "off",
    screenshot: "only-on-failure",
  },
  projects: [
    {
      name: "desktop",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1360, height: 860 } },
    },
  ],
  webServer: {
    command: `node scripts/serve-standalone.mjs ${PORT}`,
    url: baseURL,
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
    env: { NEXT_PUBLIC_DATA_SOURCE: "mock", NEXT_TELEMETRY_DISABLED: "1" },
  },
});
