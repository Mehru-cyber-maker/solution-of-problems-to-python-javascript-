import { expect, test, type Page } from "@playwright/test";

import { ADMIN, ANALYST, signIn, watchErrors } from "./helpers";

/** FR-56, docs/drone-anatomy.md §7 and §9: the Drone Anatomy page on mock data. */

const scene = (page: Page) => page.getByTestId("anatomy-scene");
const part = (page: Page, id: string) =>
  page.getByTestId("component-list").locator(`button[data-component="${id}"]`);
const panel = (page: Page) => page.getByTestId("component-panel");

test("a deep link opens the GNSS receiver on its GPS threat, with command, metrics and alerts", async ({
  page,
}) => {
  const errors = watchErrors(page);
  await signIn(page, ANALYST, "/anatomy?component=cmp_gnss&threat=T-GNSS-01&render=2d");
  await expect(scene(page)).toHaveAttribute("data-render-mode", "2d");
  await expect(scene(page)).toHaveAttribute("data-level", "2");
  await expect(page.getByTestId("training-banner")).toHaveText(
    "UNCLASSIFIED // TRAINING SIMULATION",
  );
  await expect(panel(page)).toHaveAttribute("data-component", "cmp_gnss");

  // Attack demo: the catalogued command, no run button for an analyst.
  const demo = page.getByTestId("attack-demo");
  await expect(demo).toContainText("python -m attacks run scenarios/gps_tampering.yaml");
  await expect(demo.getByTestId("attack-timeline").locator("li")).toHaveCount(6);
  await expect(page.getByTestId("demo-unavailable")).toBeVisible();
  await expect(page.getByRole("button", { name: "Run demo" })).toHaveCount(0);

  // Detection: figures from docs/evaluation.md, SHAP for this part, and the alerts that hit it.
  await page.getByRole("tab", { name: "Detection" }).click();
  await expect(page.getByTestId("threat-metrics")).toContainText("Precision");
  await expect(page.getByTestId("detection")).toContainText("figures from docs/evaluation.md");
  await expect(page.getByTestId("component-shap")).toContainText("gps_max_speed");
  const alert = page.getByTestId("component-alerts").getByRole("link").first();
  await expect(alert).toContainText("GPS tampering", { timeout: 15_000 });

  // The ghost drone compares the reported path with the inertial estimate.
  await expect(page.getByTestId("ghost-summary")).toContainText(/injected fix/);

  // The alert links back to this page.
  await alert.click();
  await expect(page).toHaveURL(/\/alerts\?id=/);
  const back = page.getByTestId("component-links").getByRole("link", { name: /GNSS receiver/ });
  await expect(back).toHaveAttribute("href", "/anatomy?component=cmp_gnss&threat=T-GNSS-01");
  expect(errors).toEqual([]);
});

test("components under attack glow and carry a warning marker, not colour alone", async ({
  page,
}) => {
  await signIn(page, ANALYST, "/anatomy?render=2d");
  const hot = page.getByTestId("hot-components");
  await expect(hot).toContainText("GNSS receiver", { timeout: 20_000 });
  await expect(part(page, "cmp_gnss")).not.toHaveAttribute("data-risk", "none");
  await expect(part(page, "cmp_gnss")).toContainText("⚠");
  await expect(part(page, "cmp_battery")).toHaveAttribute("data-risk", "none");
  await expect(part(page, "cmp_battery")).not.toContainText("⚠");
  await expect(page.getByTestId("anatomy-2d").locator('[data-component="cmp_gnss"]')).toContainText(
    "⚠",
  );
});

test("documented-only threats show background and references, never a command or a run button", async ({
  page,
}) => {
  await signIn(page, ADMIN, "/anatomy?component=cmp_gnss&threat=T-GNSS-02&render=2d");
  const doc = page.getByTestId("documented-only");
  await expect(doc).toContainText("Not simulated");
  await expect(doc).toContainText("Documentation only");
  await expect(page.getByTestId("component-panel")).not.toContainText("python -m attacks");
  await expect(page.getByRole("button", { name: "Run demo" })).toHaveCount(0);

  await page.getByRole("tab", { name: "Mitigation" }).click();
  await expect(page.getByTestId("mitigations")).toContainText("Prevent");
});

test("keyboard: Tab cycles components, Enter focuses one, Esc zooms out level by level", async ({
  page,
}) => {
  await signIn(page, ANALYST, "/anatomy?render=2d");
  await part(page, "cmp_fc").focus();
  await page.keyboard.press("Tab");
  await expect(part(page, "cmp_gnss")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(scene(page)).toHaveAttribute("data-level", "2");
  await expect(panel(page)).toHaveAttribute("data-component", "cmp_gnss");
  await expect(page).toHaveURL(/component=cmp_gnss/);

  await page.keyboard.press("Escape");
  await expect(scene(page)).toHaveAttribute("data-level", "1");
  await expect(panel(page)).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(scene(page)).toHaveAttribute("data-level", "0");

  // Tabs follow the ARIA tabs pattern: arrow keys move between them.
  await part(page, "cmp_imu").click();
  await page.getByRole("tab", { name: "Overview" }).focus();
  await page.keyboard.press("ArrowRight");
  await expect(page.getByRole("tab", { name: "Threats" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("threat-list").locator("li")).not.toHaveCount(0);
});

test("an admin runs a catalogued demo with a reason; a second run waits", async ({ page }) => {
  await signIn(page, ADMIN, "/anatomy?component=cmp_gnss&threat=T-GNSS-01&render=2d");
  await page.getByRole("button", { name: "Run demo" }).click();
  const form = page.getByTestId("demo-form");
  await form.getByRole("textbox").fill("Show the examiner the GPS attack");
  await form.getByRole("button", { name: "Run demo" }).click();
  await expect(page.getByTestId("demo-status")).toContainText("gps_tampering · running");
  await expect(page.getByRole("button", { name: "A demo is running…" })).toBeDisabled();
});

test("3D: the anatomy model renders and the X-ray button switches level", async ({ page }) => {
  const errors = watchErrors(page);
  await signIn(page, ANALYST, "/anatomy?render=3d");
  await expect(scene(page)).toHaveAttribute("data-render-mode", "3d");
  await expect(scene(page).locator("canvas")).toBeVisible({ timeout: 15_000 });
  await page.getByRole("button", { name: "X-ray" }).click();
  await expect(scene(page)).toHaveAttribute("data-level", "1");
  await part(page, "cmp_battery").click();
  await expect(scene(page)).toHaveAttribute("data-level", "2");
  await page.getByTestId("explode").fill("60");
  await page.getByRole("button", { name: "Overview" }).click();
  await expect(scene(page)).toHaveAttribute("data-level", "0");
  expect(errors).toEqual([]);
});
