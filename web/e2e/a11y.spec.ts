import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { ADMIN, PAGES, signIn } from "./helpers";

/** NFR-24: WCAG 2.2 AA on every page, keyboard reachable, reduced motion honoured, usable at 380 px. */
async function axe(page: Page) {
  const result = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
    .exclude("[data-testid=perf-overlay]")
    .analyze();
  return result.violations.map(
    (v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`,
  );
}

test("public pages have no WCAG AA violations", async ({ page }) => {
  for (const path of ["/", "/login"]) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    expect(await axe(page), path).toEqual([]);
  }
});

test("every signed-in page has no WCAG AA violations", async ({ page }) => {
  await signIn(page, ADMIN);
  for (const p of PAGES) {
    await page.goto(p.href);
    await expect(page.getByRole("heading", { level: 1 })).toContainText(p.label);
    expect(await axe(page), p.href).toEqual([]);
  }
});

test("the airspace with feed rows, a flagged attacker and the packet inspector open", async ({
  page,
}) => {
  await signIn(page, ADMIN, "/airspace");
  await expect(page.getByTestId("node-list").locator('li[data-flagged="true"]')).toBeVisible({
    timeout: 15_000,
  });
  await page.getByTestId("pause").click();
  await page.getByTestId("feed-list").locator("button[data-msg-ref]").first().click();
  await expect(page.getByTestId("packet-inspector")).toBeVisible();
  expect(await axe(page)).toEqual([]);
});

test("loaded 8c pages: an alert with the approve form, the 2D graph, a report and the replay", async ({
  page,
}) => {
  await signIn(page, ADMIN, "/alerts?status=awaiting_approval");
  await page.getByTestId("alerts-list").locator("button[data-alert-id]").first().click();
  await page.getByRole("button", { name: "Approve block" }).first().click();
  await expect(page.getByTestId("approve-form")).toBeVisible();
  expect(await axe(page), "alert detail").toEqual([]);

  await page.goto("/graph?render=2d");
  await expect(page.getByTestId("graph-2d")).toBeVisible();
  expect(await axe(page), "graph").toEqual([]);

  await page.goto("/reports");
  await page.getByTestId("reports-list").locator("[data-report-id]").first().click();
  await expect(page.getByTestId("report-body")).toBeVisible();
  expect(await axe(page), "report").toEqual([]);

  await page.goto("/forensics?render=2d");
  await expect(page.getByTestId("replay-play")).toBeVisible({ timeout: 15_000 });
  expect(await axe(page), "forensics").toEqual([]);
});

test("keyboard only: skip link, sign-in and navigation", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("E-mail").focus();
  await page.keyboard.type(ADMIN.email);
  await page.keyboard.press("Tab");
  await page.keyboard.type(ADMIN.password);
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL("/overview");

  await page.keyboard.press("Tab");
  const skip = page.getByRole("link", { name: "Skip to content" });
  await expect(skip).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/#content$/);

  const alerts = page
    .getByRole("navigation", { name: "Main" })
    .getByRole("link", { name: "Alerts" });
  await alerts.focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL("/alerts");
});

test.describe("phone width (380 px)", () => {
  test.use({ viewport: { width: 380, height: 800 } });

  test("no horizontal scroll and the drawer opens and closes with the keyboard", async ({
    page,
  }) => {
    for (const path of ["/", "/login"]) {
      await page.goto(path);
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth),
        path,
      ).toBeLessThanOrEqual(380);
    }
    await signIn(page, ADMIN);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      380,
    );
    await page.getByRole("button", { name: "Open navigation" }).click();
    const drawer = page.getByRole("dialog", { name: "Navigation" });
    await expect(drawer).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(drawer).toBeHidden();
    expect(await axe(page)).toEqual([]);
  });

  test("the 8c pages fit without horizontal scroll", async ({ page }) => {
    await signIn(page, ADMIN);
    for (const path of ["/alerts", "/graph", "/forensics", "/reports"]) {
      await page.goto(path);
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      await page.waitForTimeout(1_500);
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth),
        path,
      ).toBeLessThanOrEqual(380);
    }
    await page.goto("/reports");
    await page.getByTestId("reports-list").locator("[data-report-id]").first().click();
    await expect(page.getByTestId("report-body")).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      380,
    );
  });
});

test.describe("prefers-reduced-motion", () => {
  test.use({ reducedMotion: "reduce" });

  test("the landing page does not pin the scroll animation", async ({ page }) => {
    await page.goto("/?render=3d");
    const stage = page.getByTestId("drone-stage");
    await expect(stage).toHaveAttribute("data-ready", "true", { timeout: 15_000 });
    // No pinned scroll section: the page is not stretched to 320vh for the scroll animation.
    const pinned = await page.evaluate(() => !!document.querySelector(".h-\\[320vh\\]"));
    expect(pinned).toBe(false);
    expect(await axe(page)).toEqual([]);
  });
});

test("drone anatomy: the 2D schematic and every panel tab", async ({ page }) => {
  await signIn(page, ADMIN, "/anatomy?component=cmp_gnss&threat=T-GNSS-01&render=2d");
  await expect(page.getByTestId("component-panel")).toBeVisible();
  for (const tab of ["Overview", "Threats", "Attack demo", "Detection", "Mitigation"]) {
    await page.getByRole("tab", { name: tab }).click();
    if (tab === "Detection") {
      await expect(page.getByTestId("ghost-summary")).toBeVisible({ timeout: 15_000 });
    }
    expect(await axe(page), `anatomy ${tab}`).toEqual([]);
  }
  await page.goto("/anatomy?component=cmp_imu&threat=T-IMU-02&render=2d");
  await page.getByRole("tab", { name: "Attack demo" }).click();
  expect(await axe(page), "documented-only threat").toEqual([]);
});
