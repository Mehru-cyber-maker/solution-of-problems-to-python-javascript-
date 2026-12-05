import { expect, test } from "@playwright/test";

import headline from "../src/content/headline.json" with { type: "json" };

test("landing explains the system and cites the e2e run behind its numbers", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Every MAVLink packet");
  await expect(page.getByText(headline.run_id)).toBeVisible();
  await page.getByRole("link", { name: "Open the dashboard" }).click();
  await expect(page).toHaveURL(/\/login/);
});

test("scrolling through the stage highlights each layer in turn", async ({ page }) => {
  await page.goto("/");
  const list = page.getByRole("list", { name: "The five services, top to bottom" });
  await expect(list.locator('[aria-current="step"]')).toHaveCount(0);
  const stage = page.getByTestId("drone-stage");
  const box = await stage.evaluate((el) => {
    const section = el.closest("section");
    const r = section?.getBoundingClientRect();
    return { top: (r?.top ?? 0) + window.scrollY, height: r?.height ?? 0 };
  });
  await page.evaluate((y) => window.scrollTo(0, y), box.top + box.height * 0.6);
  await expect(list.locator('[aria-current="step"]')).toHaveCount(1);
});

test("the drone model stays inside the 1 MB budget", async ({ request }) => {
  const res = await request.get("/models/drone.glb");
  expect(res.ok()).toBe(true);
  expect((await res.body()).byteLength).toBeLessThan(1_000_000);
});
