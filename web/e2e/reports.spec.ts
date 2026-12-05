import { readFile } from "node:fs/promises";

import { expect, test } from "@playwright/test";

import { ANALYST, signIn, watchErrors } from "./helpers";

/** FR-51, FR-44: reports render as Markdown without raw HTML, cite messages, and download as a PDF. */

test("renders a report with citations and downloads it as a PDF", async ({ page }) => {
  const errors = watchErrors(page);
  await signIn(page, ANALYST, "/reports");
  const first = page.getByTestId("reports-list").locator("[data-report-id]").first();
  const id = await first.getAttribute("data-report-id");
  await first.click();
  await expect(page).toHaveURL(new RegExp(`id=${id}`));
  const body = page.getByTestId("report-body");
  await expect(body.getByRole("heading", { name: "Alert", exact: true })).toBeVisible();
  await expect(body.locator("table").first()).toBeVisible();
  // Rendered as text nodes only: no element the Markdown could have smuggled in.
  expect(await body.locator("script, img, iframe, style, a[href^='javascript']").count()).toBe(0);

  await body.locator("[data-citation]").first().click();
  await expect(page.getByTestId("packet-inspector")).toBeVisible();
  await page.keyboard.press("Escape");

  const [download] = await Promise.all([
    page.waitForEvent("download", { timeout: 30_000 }),
    page.getByTestId("download-pdf").click(),
  ]);
  expect(download.suggestedFilename()).toBe(`sentinel-report-${(id ?? "").slice(0, 8)}.pdf`);
  const path = await download.path();
  const bytes = await readFile(path);
  expect(bytes.subarray(0, 5).toString("latin1")).toBe("%PDF-");
  expect(bytes.length).toBeGreaterThan(2_000);
  expect(errors).toEqual([]);
});
