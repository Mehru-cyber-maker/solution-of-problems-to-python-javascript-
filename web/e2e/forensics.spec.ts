import { expect, test } from "@playwright/test";

import { ADMIN, signIn, watchErrors } from "./helpers";

/** FR-55: replay a window around an alert (messages, alerts and agent steps), with speed control and markers. */

const hms = (s: string) => {
  const [h, m, sec] = s.split(":").map(Number);
  return (h ?? 0) * 3600 + (m ?? 0) * 60 + (sec ?? 0);
};

test("plays, changes speed and seeks to an alert marker", async ({ page }) => {
  const errors = watchErrors(page);
  await signIn(page, ADMIN, "/forensics");
  const play = page.getByTestId("replay-play");
  await expect(play).toBeVisible({ timeout: 15_000 });
  await expect(page.getByTestId("pcap-note")).toBeVisible();
  const markers = page.getByTestId("alert-marker");
  await expect(markers.first()).toBeVisible();

  const time = page.getByTestId("replay-time");
  const before = await time.innerText();
  await page
    .getByRole("group", { name: "Replay speed" })
    .getByRole("button", { name: "8×" })
    .click();
  await expect(
    page.getByRole("group", { name: "Replay speed" }).getByRole("button", { name: "8×" }),
  ).toHaveAttribute("aria-pressed", "true");
  await play.click();
  await expect(play).toHaveText("Pause");
  await expect(time).not.toHaveText(before);
  await expect(page.getByTestId("feed-count")).not.toContainText("of the last 0 ", {
    timeout: 10_000,
  });
  await play.click();
  await expect(play).toHaveText("Play");

  // A marker jumps to 3 s before its alert.
  const label = (await markers.first().getAttribute("aria-label")) ?? "";
  const at = /at (\d\d:\d\d:\d\d)/.exec(label)?.[1];
  expect(at).toBeTruthy();
  await markers.first().click();
  await expect
    .poll(async () => hms(at ?? "") - hms((await time.innerText()).slice(0, 8)))
    .toBeGreaterThanOrEqual(2);

  // Playing past the alert brings in the agent's investigation steps as they were taken.
  await expect(page.getByTestId("replay-steps")).toContainText("No investigation step yet");
  await page.getByTestId("replay-play").click();
  await expect(page.getByTestId("replay-steps").getByTestId("agent-timeline").first()).toBeVisible({
    timeout: 10_000,
  });
  expect(errors).toEqual([]);
});

test("a report's replay link opens the window around its alert", async ({ page }) => {
  await signIn(page, ADMIN, "/reports");
  await page.getByTestId("reports-list").locator("[data-report-id]").first().click();
  await page.getByRole("link", { name: "Replay the attack" }).click();
  await expect(page).toHaveURL(/\/forensics\?alert=[0-9a-f-]{36}/);
  await expect(page.getByTestId("replay-play")).toBeVisible({ timeout: 15_000 });
});
