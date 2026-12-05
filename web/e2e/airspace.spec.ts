import { expect, test, type Page } from "@playwright/test";

import { ADMIN, signIn, watchErrors } from "./helpers";

/** In mock mode the injection attack starts 6 s after sign-in; its alert follows within a second. */
const ATTACK_WAIT_MS = 15_000;

async function openAirspace(page: Page, query = "") {
  await signIn(page, ADMIN, `/airspace${query}`);
  await expect(page.getByTestId("airspace-scene")).toHaveAttribute("data-ready", "true");
}

const feedRows = (page: Page) => page.getByTestId("feed-list").locator("button[data-msg-ref]");

test("shows the ground station, three drones and a live feed parsed in a worker", async ({
  page,
}) => {
  const errors = watchErrors(page);
  await openAirspace(page);
  await expect(page.getByTestId("airspace-scene")).toHaveAttribute("data-render-mode", "2d");
  const nodes = page.getByTestId("node-list");
  for (const name of ["Ground station", "Drone 1", "Drone 2", "Drone 3"]) {
    await expect(nodes.getByText(name, { exact: true })).toBeVisible();
  }
  await expect(feedRows(page).first()).toBeVisible();
  expect(page.workers().length).toBeGreaterThanOrEqual(1);
  await expect(page.getByText("parsed in a Web Worker")).toBeVisible();
  await expect
    .poll(async () => Number(await page.getByTestId("particle-stats").getAttribute("data-live")))
    .toBeGreaterThan(20);
  // The virtual list keeps the DOM small however long the feed gets.
  expect(await feedRows(page).count()).toBeLessThan(60);
  expect(errors).toEqual([]);
});

test("flags the attacker and the malicious-only filter shows only its packets", async ({
  page,
}) => {
  await openAirspace(page);
  const attacker = page.getByTestId("node-list").locator('li[data-flagged="true"]');
  await expect(attacker).toContainText("command injection", { timeout: ATTACK_WAIT_MS });
  await expect(attacker).toContainText("127.0.0.1:14999/42");

  await page.getByLabel("Malicious only").check();
  await expect(feedRows(page).first()).toBeVisible();
  const flags = await feedRows(page).evaluateAll((rows) =>
    rows.map((r) => r.getAttribute("data-malicious")),
  );
  expect(flags.length).toBeGreaterThan(0);
  expect(new Set(flags)).toEqual(new Set(["true"]));
});

test("a feed row opens the packet inspector; Escape closes it and returns focus", async ({
  page,
}) => {
  await openAirspace(page);
  await expect(feedRows(page).first()).toBeVisible();
  await page.getByTestId("pause").click();
  const row = feedRows(page).first();
  const ref = await row.getAttribute("data-msg-ref");
  await row.focus();
  await page.keyboard.press("Enter");
  const inspector = page.getByRole("dialog", { name: /.+/ });
  await expect(inspector).toBeVisible();
  await expect(inspector.locator('[data-field="msg_ref"]')).toHaveText(ref ?? "");
  await expect(inspector.getByText("Payload")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("packet-inspector")).toHaveCount(0);
  await expect(row).toBeFocused();
});

test("clicking a particle opens the inspector for that packet", async ({ page }) => {
  await openAirspace(page);
  await expect
    .poll(async () => Number(await page.getByTestId("particle-stats").getAttribute("data-live")))
    .toBeGreaterThan(20);
  await page.getByTestId("pause").click(); // the scene stops, so the particle stays where it was drawn
  const points = await page.evaluate(() => window.__airspace?.points(200) ?? []);
  expect(points.length).toBeGreaterThan(0);
  const p = points[Math.floor(points.length / 2)];
  if (!p) throw new Error("no particle");
  await page.mouse.click(p.x, p.y);
  // Packets on one link sit close together: the picker takes the nearest within 16 px of the click.
  const near = points.filter((q) => Math.hypot(q.x - p.x, q.y - p.y) <= 16).map((q) => q.id);
  const ref = page.getByTestId("packet-inspector").locator('[data-field="msg_ref"]');
  await expect(ref).toBeVisible();
  expect(near).toContain(await ref.textContent());
});

test("pause freezes the feed and resume continues it", async ({ page }) => {
  await openAirspace(page);
  await expect(feedRows(page).first()).toBeVisible();
  const pause = page.getByTestId("pause");
  await pause.click();
  await expect(pause).toHaveAttribute("aria-pressed", "true");
  const first = await feedRows(page).first().getAttribute("data-msg-ref");
  await page.waitForTimeout(800);
  expect(await feedRows(page).first().getAttribute("data-msg-ref")).toBe(first);
  await pause.click();
  await expect.poll(() => feedRows(page).first().getAttribute("data-msg-ref")).not.toBe(first);
});

test("filters by drone and message type", async ({ page }) => {
  await openAirspace(page);
  await page.getByLabel("Drone", { exact: true }).selectOption("2");
  await page.getByLabel("Message type").selectOption("ATTITUDE");
  await expect(feedRows(page).first()).toBeVisible();
  await page.getByTestId("pause").click();
  const texts = await feedRows(page).evaluateAll((rows) => rows.map((r) => r.textContent ?? ""));
  expect(texts.length).toBeGreaterThan(0);
  for (const t of texts) {
    expect(t).toContain("D2");
    expect(t).toContain("ATTITUDE");
  }
});

test("?render=3d draws the WebGL scene with particles", async ({ page }) => {
  const errors = watchErrors(page);
  await openAirspace(page, "?render=3d");
  await expect(page.getByTestId("airspace-scene")).toHaveAttribute("data-render-mode", "3d");
  await expect(page.getByTestId("airspace-scene").locator("canvas")).toBeVisible();
  await expect(page.getByRole("button", { name: "Reset view" })).toBeVisible();
  await expect
    .poll(async () => Number(await page.getByTestId("particle-stats").getAttribute("data-live")))
    .toBeGreaterThan(20);
  expect(errors).toEqual([]);
});

test.describe("reduced motion", () => {
  test.use({ reducedMotion: "reduce" });
  test("shows link rates instead of moving particles", async ({ page }) => {
    await openAirspace(page);
    await expect(page.getByTestId("particle-stats")).toHaveText(/Reduced motion/);
    await page.waitForTimeout(500);
    expect(await page.evaluate(() => window.__airspace?.points(5).length ?? -1)).toBe(0);
  });
});

test.describe("phone width", () => {
  test.use({ viewport: { width: 380, height: 800 } });
  test("stacks the scene above the feed without horizontal scrolling", async ({ page }) => {
    await openAirspace(page);
    await expect(feedRows(page).first()).toBeVisible();
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);
  });
});
