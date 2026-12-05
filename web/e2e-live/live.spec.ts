import {
  expect,
  test,
  type APIRequestContext,
  type BrowserContext,
  type Page,
} from "@playwright/test";

/**
 * Phase 8c-2 against the real stack (playwright.live.config.ts): the live-mode build talks to the FastAPI backend
 * started by `python -m e2e.webstack`, which seeded one command-injection attack (127.0.0.1:14999, sys_id 42)
 * and let the Sentinel agent ask for an approval to block it. The tests share that state and run in order.
 */

interface Account {
  email: string;
  password: string;
}
interface StackState {
  backend_url: string;
  admin: Account;
  analyst: Account;
  alert_id: string;
  approval_id: string;
  attacker: { ip: string; port: number; sys_id: number };
}

const STATE_URL = `http://127.0.0.1:${process.env.E2E_LIVE_STATE_PORT ?? 18081}/state`;
const COOKIE = "sentinel_refresh";
let state: StackState;

test.beforeAll(async ({ request }) => {
  state = (await (await request.get(STATE_URL)).json()) as StackState;
});

async function signIn(page: Page, who: Account, next = "/overview"): Promise<void> {
  await page.goto(`/login?next=${encodeURIComponent(next)}`);
  await page.getByLabel("E-mail").fill(who.email);
  await page.getByLabel("Password").fill(who.password);
  const login = page.waitForResponse((r) => r.url().endsWith("/api/auth/login"));
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  const res = await login;
  expect(res.status()).toBe(200);
  // The refresh token is in the httpOnly cookie only, never in a body page scripts can read (ADR-0014).
  expect(((await res.json()) as { refresh_token: string | null }).refresh_token).toBeNull();
  await expect(page).toHaveURL(next);
}

async function adminToken(request: APIRequestContext): Promise<string> {
  const res = await request.post(`${state.backend_url}/api/auth/login`, { data: state.admin });
  return ((await res.json()) as { access_token: string }).access_token;
}

/**
 * The refresh cookie, read from the whole context: `context.cookies(url)` leaves out Secure cookies for an http://
 * URL, although Chromium sends them to 127.0.0.1 (a secure context).
 */
async function refreshCookie(context: BrowserContext) {
  const host = new URL(state.backend_url).hostname;
  return (await context.cookies()).find((c) => c.name === COOKIE && c.domain === host);
}

const attacker = () => `${state.attacker.ip}:${state.attacker.port}`;

test("signs in with the refresh cookie and stays signed in across a reload", async ({
  page,
  context,
}) => {
  await signIn(page, state.analyst);
  const cookie = await refreshCookie(context);
  expect(cookie).toMatchObject({
    httpOnly: true,
    sameSite: "Strict",
    path: "/api/auth",
    secure: true,
  });

  const refreshed = page.waitForResponse((r) => r.url().endsWith("/api/auth/refresh"));
  await page.reload();
  expect((await refreshed).status()).toBe(200);
  await expect(page).toHaveURL("/overview");
  await expect(page.getByRole("banner")).toContainText(state.analyst.email);
  // The cookie was rotated on that refresh.
  const rotated = await refreshCookie(context);
  expect(rotated?.value).toBeTruthy();
  expect(rotated?.value).not.toBe(cookie?.value);
});

test("an analyst sees the agent's pending block but cannot approve it", async ({ page }) => {
  await signIn(page, state.analyst, "/alerts");
  await page.goto(`/alerts?id=${state.alert_id}`);
  const detail = page.getByTestId("alert-detail");
  const approval = detail.locator('[data-testid=approval][data-status="pending"]');
  await expect(approval).toContainText(attacker());
  await expect(detail.getByText("Only an admin can approve or reject.")).toBeVisible();
  await expect(detail.getByRole("button", { name: "Approve block" })).toHaveCount(0);
});

test("an admin approves: the alert resolves, the block is active and block_sender is on mav:control", async ({
  page,
  request,
}) => {
  await signIn(page, state.admin, "/alerts");
  await page.goto(`/alerts?id=${state.alert_id}`);
  const detail = page.getByTestId("alert-detail");
  const approval = detail.locator('[data-testid=approval][data-status="pending"]');
  await expect(approval).toContainText(attacker());

  await approval.getByRole("button", { name: "Approve block" }).click();
  const form = page.getByTestId("approve-form");
  await form
    .getByRole("textbox")
    .fill("Unknown sys_id 42 sending commands; confirmed by the evidence.");
  await form.getByRole("button", { name: "Approve and block" }).click();

  await expect(page.getByTestId("action-notice")).toContainText("Approved");
  await expect(detail.locator('[data-testid=block][data-status="active"]')).toContainText(
    attacker(),
  );
  await expect(page.getByTestId("alert-status")).toHaveText("Resolved");

  // The backend wrote the decision to mav:control (the outbox fills in stream_id once it is on the stream).
  const token = await adminToken(request);
  await expect
    .poll(async () => {
      const res = await request.get(`${state.backend_url}/api/controls`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      const page_ = (await res.json()) as {
        items: { approval_id: string; action: string; stream_id: string | null; match: object }[];
      };
      return page_.items.find((c) => c.approval_id === state.approval_id);
    })
    .toMatchObject({
      action: "block_sender",
      stream_id: expect.stringMatching(/^\d+-\d+$/),
      match: {
        src_ip: state.attacker.ip,
        src_port: state.attacker.port,
        sys_id: state.attacker.sys_id,
      },
    });
});

test("forensics lists PCAPs from the backend; a storage error is not shown as offline", async ({
  page,
}) => {
  await signIn(page, state.analyst);
  // The local stack has no MinIO, so the backend answers the listing with an error of its own.
  const listing = page.waitForResponse((r) => new URL(r.url()).pathname === "/api/pcaps");
  await page.goto("/forensics");
  const res = await listing;
  expect(res.status()).toBeGreaterThanOrEqual(500);
  await expect(page.getByTestId("pcap-error")).toContainText("Captures could not be listed");
  await expect(page.getByTestId("offline-banner")).toHaveCount(0);
});

test("shows the offline banner while the backend is unreachable, and clears it when it is back", async ({
  page,
}) => {
  await signIn(page, state.analyst);
  await expect(page.getByTestId("offline-banner")).toHaveCount(0);

  // Every REST call fails at the network level (the /ws/live socket is not routed and stays up).
  await page.route(`${state.backend_url}/api/**`, (route) => route.abort("connectionrefused"));
  await page.getByRole("link", { name: "Alerts", exact: true }).first().click();
  const banner = page.getByTestId("offline-banner");
  await expect(banner).toHaveAttribute("data-reason", "api");
  await expect(banner).toContainText("The backend cannot be reached");

  await page.unroute(`${state.backend_url}/api/**`);
  // The shell probes every 5 s while offline.
  await expect(banner).toHaveCount(0, { timeout: 12_000 });
});

test("signing out clears the cookie: a reload goes back to the login page", async ({
  page,
  context,
}) => {
  await signIn(page, state.analyst);
  // Clearing the session redirects to /login at once; the cookie goes when the logout answer arrives.
  const loggedOut = page.waitForResponse((r) => r.url().endsWith("/api/auth/logout"));
  await page.getByRole("button", { name: "Sign out" }).click();
  expect((await loggedOut).status()).toBe(204);
  await expect(page).toHaveURL(/\/login/);
  const cookie = await refreshCookie(context);
  expect(cookie).toBeUndefined();
  await page.goto("/overview");
  await expect(page).toHaveURL(/\/login/);
});
