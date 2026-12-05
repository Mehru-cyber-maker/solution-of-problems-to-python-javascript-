import { writeFileSync, mkdirSync } from "node:fs";
import { join } from "node:path";

import { expect, test } from "@playwright/test";

import { ADMIN, signIn } from "./helpers";

/**
 * NFR-26 / M-13: the 3D airspace with the particle cap reached. `?load=` (mock only) adds synthetic traffic,
 * so the pool fills to its cap and sampling turns on.
 *
 * What CI can and cannot check (ADR-0012): the runners have no GPU (Chromium renders WebGL with SwiftShader
 * on the CPU), so the frame rate measured here says nothing about a laptop GPU and is only recorded. The gate
 * is what does not depend on the GPU: the cap holds, sampling is reported, and data handling never blocks
 * the main thread (no long task caused by a burst of feed batches). M-13 itself (median ≥ 55 fps, p5 ≥ 45 fps)
 * is measured on the demo laptop with the same page and recorded in docs/progress.md.
 */
const LOAD = 4_000;
const MEASURE_MS = 5_000;
/**
 * Budgets for the airspace's own main-thread work (CPU only, so they hold without a GPU). A frame at 60 fps
 * is 16.7 ms; the particle step and the instance upload must leave most of it to the renderer, and one feed
 * batch (store update + spawning up to ~500 particles) must fit inside a frame.
 */
const BUDGET_MS = { "particle-step": 4, "particle-upload": 3, "feed-batch": 8 } as const;

test("5,000-particle airspace: cap, sampling and a responsive main thread", async ({
  page,
}, info) => {
  test.slow();
  await page.addInitScript(() => {
    const w = window as unknown as { __longTasks: number[] };
    w.__longTasks = [];
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) w.__longTasks.push(e.duration);
    }).observe({ type: "longtask", buffered: true });
  });
  await signIn(page, ADMIN, `/airspace?render=3d&load=${LOAD}`);
  const stats = page.getByTestId("particle-stats");
  await expect(page.getByTestId("airspace-scene")).toHaveAttribute("data-ready", "true");
  await expect
    .poll(async () => Number(await stats.getAttribute("data-live")), { timeout: 20_000 })
    .toBeGreaterThan(4_000);
  await expect(stats).toHaveAttribute("data-sampled", "true");
  await expect(stats).toHaveText(/drawing 1 in/);

  // Discard start-up work (bundle parse, shader compile), then measure.
  await page.evaluate(() => {
    (window as unknown as { __longTasks: number[] }).__longTasks = [];
    window.__airspace?.resetTimings();
  });
  const result = await page.evaluate(async (ms) => {
    const frames: number[] = [];
    const live: number[] = [];
    let last = performance.now();
    await new Promise<void>((done) => {
      const end = last + ms;
      const tick = (t: number) => {
        frames.push(t - last);
        last = t;
        const el = document.querySelector('[data-testid="particle-stats"]');
        live.push(Number(el?.getAttribute("data-live") ?? 0));
        if (t < end) requestAnimationFrame(tick);
        else done();
      };
      requestAnimationFrame(tick);
    });
    const fps = frames
      .slice(1)
      .map((d) => 1000 / d)
      .sort((a, b) => a - b);
    const q = (p: number) => fps[Math.min(fps.length - 1, Math.floor(p * fps.length))] ?? 0;
    return {
      frames: fps.length,
      fpsMedian: q(0.5),
      fpsP5: q(0.05),
      maxLive: Math.max(...live),
      longTasks: (window as unknown as { __longTasks: number[] }).__longTasks.length,
      timings: window.__airspace?.timings() ?? {},
      gpu: document.querySelector('[data-testid="airspace-scene"] p')?.textContent ?? "",
    };
  }, MEASURE_MS);

  const report = {
    load: LOAD,
    ...result,
    note: "software WebGL without a GPU: fps and long tasks are recorded, not gated",
  };
  info.annotations.push({ type: "fps", description: JSON.stringify(report) });
  mkdirSync("test-results", { recursive: true });
  writeFileSync(join("test-results", "airspace-perf.json"), JSON.stringify(report, null, 2));
  console.log("airspace perf", JSON.stringify(report));

  expect(result.maxLive).toBeLessThanOrEqual(5_000);
  for (const [name, budget] of Object.entries(BUDGET_MS)) {
    const t = result.timings[name];
    expect(t, `${name} was measured`).toBeTruthy();
    expect(t?.p95 ?? Infinity, `${name} p95 (ms)`).toBeLessThan(budget);
  }
});
