import { defineConfig, devices } from "@playwright/test";

/**
 * The demo-day fallback video (Phase 10, plan B in docs/demo-fallback.md): one walkthrough on mock data, recorded
 * as a 1280x720 webm. `make demo-video` builds the mock production build and copies the recording to
 * `demo-video/sentinel-demo.webm` (not committed). Separate from `playwright.config.ts`, so the test suites never
 * pay for video recording.
 */
const PORT = Number(process.env.E2E_VIDEO_PORT ?? 3200);
const baseURL = `http://127.0.0.1:${PORT}`;
const SIZE = { width: 1280, height: 720 };

export default defineConfig({
  testDir: "e2e-video",
  timeout: 240_000,
  expect: { timeout: 15_000 },
  workers: 1,
  retries: 0,
  forbidOnly: !!process.env.CI,
  reporter: "list",
  outputDir: "test-results/video",
  use: {
    baseURL,
    trace: "off",
    video: { mode: "on", size: SIZE },
    viewport: SIZE,
    // Slow enough for a viewer to follow every click.
    launchOptions: { slowMo: Number(process.env.DEMO_VIDEO_SLOWMO ?? 120) },
  },
  projects: [{ name: "video", use: { ...devices["Desktop Chrome"], viewport: SIZE } }],
  webServer: {
    command: `node scripts/serve-standalone.mjs ${PORT}`,
    url: baseURL,
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
    env: { NEXT_PUBLIC_DATA_SOURCE: "mock", NEXT_TELEMETRY_DISABLED: "1" },
  },
});
