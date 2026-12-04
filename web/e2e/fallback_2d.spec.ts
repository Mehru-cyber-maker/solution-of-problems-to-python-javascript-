import { expect, test } from "@playwright/test";

import { watchErrors } from "./helpers";

/** NFR-25: weak or software-only WebGL gets the 2D fallback; ?render= overrides the heuristic. */
test("software WebGL (headless SwiftShader) selects the 2D poster", async ({ page }) => {
  const errors = watchErrors(page);
  await page.goto("/");
  const stage = page.getByTestId("drone-stage");
  await expect(stage).toHaveAttribute("data-render", "2d");
  await expect(stage.getByRole("img", { name: /drone taken apart/ })).toBeVisible();
  await expect(stage.locator("canvas")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("no WebGL at all selects 2D", async ({ page }) => {
  await page.addInitScript(() => {
    const orig = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (
      this: HTMLCanvasElement,
      id: string,
      ...rest: unknown[]
    ) {
      if (id.startsWith("webgl") || id === "experimental-webgl") return null;
      return (orig as (...a: unknown[]) => RenderingContext | null).call(this, id, ...rest);
    } as typeof HTMLCanvasElement.prototype.getContext;
  });
  await page.goto("/?render=3d");
  // An explicit override still cannot conjure WebGL: the stage stays 2D.
  await expect(page.getByTestId("drone-stage")).toHaveAttribute("data-render", "2d");
});

test("?render=3d forces the 3D canvas and it loads lazily", async ({ page }) => {
  const errors = watchErrors(page);
  await page.goto("/?render=3d");
  const stage = page.getByTestId("drone-stage");
  await expect(stage).toHaveAttribute("data-render", "3d");
  await expect(stage).toHaveAttribute("data-ready", "true", { timeout: 15_000 });
  await expect(stage.locator("canvas")).toHaveCount(1);
  expect(errors).toEqual([]);
});
