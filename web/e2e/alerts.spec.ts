import { expect, test, type Page } from "@playwright/test";

import { ADMIN, ANALYST, signIn, watchErrors } from "./helpers";

/** FR-54 on mock data: the in-browser mock backend (ADR-0013) already holds five minutes of history at sign-in. */

const list = (page: Page) => page.getByTestId("alerts-list");

async function openFirst(page: Page, query: string, status?: string) {
  await page.goto(`/alerts?${query}`);
  const item = list(page)
    .locator(status ? `button[data-status="${status}"]` : "button[data-alert-id]")
    .first();
  await item.click();
  const detail = page.getByTestId("alert-detail");
  await expect(detail).toBeVisible();
  return detail;
}

test("lists the history, filters through the URL and shows an alert's evidence and investigation", async ({
  page,
}) => {
  const errors = watchErrors(page);
  await signIn(page, ANALYST, "/alerts");
  await expect(list(page).locator("button[data-alert-id]").first()).toBeVisible();

  await page.getByLabel("Attack").selectOption("flooding");
  await expect(page).toHaveURL(/type=flooding/);
  const items = list(page).locator("button[data-alert-id]");
  await expect(items.first()).toBeVisible();
  for (const text of await items.allInnerTexts()) expect(text).toContain("Flooding");

  await items.first().click();
  const detail = page.getByTestId("alert-detail");
  await expect(detail).toBeVisible();
  await expect(page).toHaveURL(/id=[0-9a-f-]{36}/);
  await expect(page.getByTestId("shap-bars")).toBeAttached();
  await expect(
    page.getByTestId("agent-timeline").first().locator("[data-kind=final]"),
  ).toBeVisible();

  // A cited message opens the packet inspector.
  await page.getByTestId("evidence").locator("[data-citation]").first().click();
  await expect(page.getByTestId("packet-inspector")).toBeVisible();
  await expect(page.getByTestId("packet-inspector")).toContainText("PARAM_REQUEST_LIST");
  expect(errors).toEqual([]);
});

test("the chat copilot answers with citations", async ({ page }) => {
  await signIn(page, ANALYST, "/alerts");
  const detail = await openFirst(page, "type=command_injection");
  const box = detail.getByLabel("Question for Sentinel");
  await box.fill("Who sent this, and what should we do?");
  await box.press("Enter");
  const answer = page.getByTestId("chat").locator("[data-kind=answer]");
  await expect(answer).toBeVisible({ timeout: 10_000 });
  await expect(answer.locator("[data-citation]").first()).toBeVisible();
});

test("an admin approves the agent's block: the alert resolves and the block is active", async ({
  page,
}) => {
  await signIn(page, ADMIN, "/alerts");
  const detail = await openFirst(page, "status=awaiting_approval&type=command_injection");
  const approval = detail.locator('[data-testid=approval][data-status="pending"]');
  await expect(approval).toContainText("127.0.0.1:14999");

  await approval.getByRole("button", { name: "Approve block" }).click();
  const form = page.getByTestId("approve-form");
  // A reason is required (audit log).
  await form.getByRole("button", { name: "Approve and block" }).click();
  await expect(form.getByRole("alert")).toBeVisible();
  await form
    .getByRole("textbox")
    .fill("Unknown sys_id 42 sending commands; confirmed by the evidence.");
  await form.getByRole("button", { name: "Approve and block" }).click();

  await expect(page.getByTestId("action-notice")).toContainText("Approved");
  await expect(detail.locator("[data-testid=approval]").first()).toHaveAttribute(
    "data-status",
    "approved",
  );
  await expect(detail.locator('[data-testid=block][data-status="active"]')).toContainText(
    "127.0.0.1:14999",
  );
  await expect(page.getByTestId("alert-status")).toHaveText("Resolved");
});

test("four-eyes: an admin cannot approve a block they requested", async ({ page }) => {
  await signIn(page, ADMIN, "/alerts");
  // The agent only monitors floods, so these alerts are open with no block requested.
  const detail = await openFirst(page, "type=flooding", "open");
  await detail.getByTestId("request-block").click();
  await page.getByTestId("request-form").getByRole("textbox").fill("Flood is ongoing; block it.");
  await page.getByTestId("request-form").getByRole("button", { name: "Request approval" }).click();
  await expect(page.getByTestId("action-notice")).toContainText("Requested");

  await detail.getByRole("button", { name: "Approve block" }).click();
  const form = page.getByTestId("approve-form");
  await form.getByRole("textbox").fill("Approving my own request.");
  await form.getByRole("button", { name: "Approve and block" }).click();
  await expect(form.getByRole("alert")).toContainText("four-eyes");
  await expect(form.getByRole("alert")).toContainText("HTTP 403");
  await expect(detail.locator("[data-testid=approval]").first()).toHaveAttribute(
    "data-status",
    "pending",
  );
});

test("an analyst can request a block but not approve one", async ({ page }) => {
  await signIn(page, ANALYST, "/alerts");
  const pending = await openFirst(page, "status=awaiting_approval");
  await expect(pending.getByText("Only an admin can approve or reject.")).toBeVisible();
  await expect(pending.getByRole("button", { name: "Approve block" })).toHaveCount(0);

  const open = await openFirst(page, "type=flooding", "open");
  await open.getByTestId("request-block").click();
  await page.getByTestId("request-form").getByRole("textbox").fill("Please block this flood.");
  await page.getByTestId("request-form").getByRole("button", { name: "Request approval" }).click();
  await expect(page.getByTestId("action-notice")).toContainText("An admin must approve");
  await expect(open.locator('[data-testid=approval][data-status="pending"]')).toBeVisible();
});
