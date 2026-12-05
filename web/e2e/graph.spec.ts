import { expect, test } from "@playwright/test";

import { ADMIN, signIn, watchErrors } from "./helpers";

/** FR-55: the network graph flags the attacker in both views; the node list carries the same information. */

test("2D: the injection attacker is flagged with a shape and a label, and its detail links to the alerts", async ({
  page,
}) => {
  const errors = watchErrors(page);
  await signIn(page, ADMIN, "/graph?render=2d");
  await expect(page.getByTestId("graph-scene")).toHaveAttribute("data-render-mode", "2d");
  const flagged = page.getByTestId("graph-nodes").locator('button[data-flagged="true"]');
  await expect(flagged).toContainText("127.0.0.1:14999/42", { timeout: 20_000 });
  await expect(page.getByTestId("graph-2d")).toContainText("⚠ Attacker 127.0.0.1:14999/42");

  await flagged.click();
  const detail = page.getByTestId("node-detail");
  await expect(detail).toContainText("Flagged for command injection");
  await expect(detail.getByRole("link", { name: "See the alerts" })).toBeVisible();
  expect(errors).toEqual([]);
});

test("3D: the force graph renders a canvas", async ({ page }) => {
  const errors = watchErrors(page);
  await signIn(page, ADMIN, "/graph?render=3d");
  await expect(page.getByTestId("graph-scene")).toHaveAttribute("data-render-mode", "3d");
  await expect(page.getByTestId("graph-3d").locator("canvas")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByTestId("graph-nodes").locator('button[data-role="drone"]')).toHaveCount(3);
  expect(errors).toEqual([]);
});
