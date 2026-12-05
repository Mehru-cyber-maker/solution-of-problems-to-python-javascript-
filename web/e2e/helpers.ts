import { expect, type Page } from "@playwright/test";

export const ADMIN = { email: "admin@demo.sentinel", password: "demo-admin" };
export const ANALYST = { email: "analyst@demo.sentinel", password: "demo-analyst" };

/** Every signed-in page (src/lib/auth/roles.ts NAV). */
export const PAGES = [
  { href: "/overview", label: "Overview" },
  { href: "/airspace", label: "Live airspace" },
  { href: "/graph", label: "Network graph" },
  { href: "/alerts", label: "Alerts" },
  { href: "/forensics", label: "Forensics" },
  { href: "/reports", label: "Reports" },
  { href: "/anatomy", label: "Drone anatomy" },
] as const;

export async function signIn(page: Page, who = ANALYST, next?: string): Promise<void> {
  await page.goto(next ? `/login?next=${encodeURIComponent(next)}` : "/login");
  await page.getByLabel("E-mail").fill(who.email);
  await page.getByLabel("Password").fill(who.password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page).toHaveURL(next ?? "/overview");
}

/** Collects console errors and uncaught exceptions so a test can assert there were none. */
export function watchErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
  page.on("pageerror", (e) => errors.push(String(e)));
  return errors;
}
