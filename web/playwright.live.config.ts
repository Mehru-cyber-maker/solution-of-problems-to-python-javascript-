import { defineConfig, devices } from "@playwright/test";

/**
 * Web e2e against the real stack (Phase 8c-2, ADR-0014): Redis and the backend run as local processes
 * (`python -m e2e.webstack`, which reuses the Phase 7 harness and seeds one command-injection attack), and the
 * web UI is a live-mode production build in `.next-live` (`make e2e-live` builds it). Needs PostgreSQL:
 * `E2E_DATABASE_URL` or `TEST_DATABASE_URL`, as for the Phase 7 e2e. Run with --trace off.
 */
const WEB_PORT = Number(process.env.E2E_LIVE_PORT ?? 3300);
const API_PORT = Number(process.env.E2E_LIVE_API_PORT ?? 18080);
const STATE_PORT = Number(process.env.E2E_LIVE_STATE_PORT ?? 18081);
const PYTHON = process.env.PYTHON ?? "python";
const baseURL = `http://127.0.0.1:${WEB_PORT}`;
// The spec reads the same port (E2E_LIVE_STATE_PORT) to fetch the accounts and the seeded IDs.
const STATE_URL = `http://127.0.0.1:${STATE_PORT}/state`;

export default defineConfig({
  testDir: "e2e-live",
  timeout: 45_000,
  expect: { timeout: 10_000 },
  // One backend, one seeded attack: the tests share its state, so they run in order.
  fullyParallel: false,
  workers: 1,
  forbidOnly: !!process.env.CI,
  retries: 0,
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
  webServer: [
    {
      command: `${PYTHON} -m e2e.webstack --backend-port ${API_PORT} --ready-port ${STATE_PORT} --web-origin ${baseURL}`,
      cwd: "../e2e",
      url: STATE_URL,
      reuseExistingServer: false,
      timeout: 180_000,
      stdout: "pipe",
      stderr: "pipe",
      gracefulShutdown: { signal: "SIGTERM", timeout: 20_000 },
    },
    {
      command: `node scripts/serve-standalone.mjs ${WEB_PORT}`,
      url: baseURL,
      reuseExistingServer: false,
      timeout: 60_000,
      env: { NEXT_DIST_DIR: ".next-live", NEXT_TELEMETRY_DISABLED: "1" },
    },
  ],
});
