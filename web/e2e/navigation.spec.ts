import { expect, test } from "@playwright/test";

import { ADMIN, ANALYST, PAGES, signIn, watchErrors } from "./helpers";

test("signed-out visitors are sent to login and come back afterwards", async ({ page }) => {
  await page.goto("/alerts");
  await expect(page).toHaveURL(/\/login\?next=%2Falerts/);
  await page.getByLabel("E-mail").fill(ANALYST.email);
  await page.getByLabel("Password").fill(ANALYST.password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page).toHaveURL("/alerts");
});

test("wrong password shows an error and stays on login", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("E-mail").fill(ADMIN.email);
  await page.getByLabel("Password").fill("not-the-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByText("Wrong e-mail or password.")).toBeVisible();
  await expect(page).toHaveURL(/\/login/);
});

test("an open redirect in ?next is ignored", async ({ page }) => {
  await page.goto("/login?next=//evil.example");
  await page.getByLabel("E-mail").fill(ANALYST.email);
  await page.getByLabel("Password").fill(ANALYST.password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page).toHaveURL("/overview");
});

for (const who of [ADMIN, ANALYST]) {
  test(`${who.email} can open every page from the sidebar`, async ({ page }) => {
    const errors = watchErrors(page);
    await signIn(page, who);
    const nav = page.getByRole("navigation", { name: "Main" });
    for (const p of PAGES) {
      await nav.getByRole("link", { name: p.label }).click();
      await expect(page).toHaveURL(p.href);
      await expect(page.getByRole("heading", { level: 1 })).toContainText(p.label);
    }
    expect(errors).toEqual([]);
  });
}

test("sign out ends the session", async ({ page }) => {
  await signIn(page, ADMIN);
  await page.getByRole("button", { name: "Sign out" }).click();
  await page.goto("/overview");
  await expect(page).toHaveURL(/\/login/);
});

test("unknown pages show a 404", async ({ page }) => {
  const res = await page.goto("/no-such-page");
  expect(res?.status()).toBe(404);
  await expect(page.getByRole("heading", { name: "Page not found" })).toBeVisible();
});
