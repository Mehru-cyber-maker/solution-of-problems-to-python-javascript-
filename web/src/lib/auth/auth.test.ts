import { describe, expect, it } from "vitest";

import { createLiveAuth } from "./live";
import { createMockAuth, DEMO_ACCOUNTS } from "./mock";
import { canAccess, NAV, navFor, safeNext } from "./roles";
import { AuthError } from "./types";

describe("roles", () => {
  it("denies by default: unknown paths and missing roles", () => {
    expect(canAccess("/overview", null)).toBe(false);
    expect(canAccess("/settings", "admin")).toBe(false);
    expect(canAccess("/overviewx", "admin")).toBe(false);
  });

  it("allows every FR-51 page to both roles", () => {
    for (const n of NAV) {
      expect(canAccess(n.href, "analyst")).toBe(true);
      expect(canAccess(`${n.href}/detail`, "admin")).toBe(true);
    }
    expect(navFor("analyst")).toHaveLength(NAV.length);
  });

  it("follows only same-site paths after login", () => {
    expect(safeNext("/alerts")).toBe("/alerts");
    expect(safeNext("https://evil.test")).toBe("/overview");
    expect(safeNext("//evil.test")).toBe("/overview");
    expect(safeNext("/\\evil.test")).toBe("/overview");
    expect(safeNext(null)).toBe("/overview");
  });
});

describe("mock auth", () => {
  it("logs in the demo accounts with their roles", async () => {
    const auth = createMockAuth(() => 1000);
    for (const a of DEMO_ACCOUNTS) {
      const s = await auth.login(a.email.toUpperCase(), a.password);
      expect(s.user.role).toBe(a.user.role);
      expect(s.accessExpiresAt).toBe(1000 + 15 * 60_000);
    }
  });

  it("rejects a wrong password", async () => {
    await expect(createMockAuth().login("admin@demo.sentinel", "nope")).rejects.toBeInstanceOf(
      AuthError,
    );
  });
});

describe("live auth", () => {
  const token = {
    access_token: "a",
    token_type: "bearer",
    expires_in: 900,
    refresh_token: "r".repeat(32),
    refresh_expires_in: 86400,
    user: {
      id: "11111111-1111-4111-8111-111111111111",
      email: "analyst@example.com",
      role: "analyst",
      is_active: true,
      created_at: 1,
      last_login_at: null,
    },
  };
  const respond = (status: number, body: unknown) => {
    const calls: Request[] = [];
    const fetchFn = (async (input: Request | string | URL, init?: RequestInit) => {
      calls.push(input instanceof Request ? input : new Request(input, init));
      return new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json" },
      });
    }) as typeof fetch;
    return { calls, fetchFn };
  };

  it("posts the credentials and maps the token response", async () => {
    const { calls, fetchFn } = respond(200, token);
    const s = await createLiveAuth("http://api.test", fetchFn, () => 0).login(
      "analyst@example.com",
      "pw",
    );
    expect(calls[0]?.url).toBe("http://api.test/api/auth/login");
    expect(calls[0]?.credentials).toBe("include");
    expect(await calls[0]?.json()).toEqual({
      email: "analyst@example.com",
      password: "pw",
      refresh_in_cookie: true,
    });
    expect(s).toMatchObject({
      accessToken: "a",
      accessExpiresAt: 900_000,
      user: { role: "analyst" },
    });
  });

  it.each([
    [401, "invalid"],
    [429, "rate_limited"],
    [500, "network"],
  ])("maps HTTP %i to %s", async (status, kind) => {
    const { fetchFn } = respond(status, { detail: "x" });
    await expect(
      createLiveAuth("http://api.test", fetchFn).login("a@b.c", "pw"),
    ).rejects.toMatchObject({ kind });
  });

  it("refreshes from the cookie: no token in the body, credentials included", async () => {
    const { calls, fetchFn } = respond(200, { ...token, refresh_token: null, access_token: "b" });
    const auth = createLiveAuth("http://api.test", fetchFn, () => 0);
    const s = await auth.refresh({
      user: { id: "x", email: "e", role: "analyst" },
      accessToken: "a",
      accessExpiresAt: 0,
    });
    expect(calls[0]?.url).toBe("http://api.test/api/auth/refresh");
    expect(calls[0]?.credentials).toBe("include");
    expect(await calls[0]?.json()).toEqual({});
    expect(s.accessToken).toBe("b");
    expect(s).not.toHaveProperty("refreshToken");
  });

  it("resumes a session from the cookie, or null when there is none", async () => {
    const ok = respond(200, { ...token, refresh_token: null });
    expect((await createLiveAuth("http://api.test", ok.fetchFn).resume())?.user.role).toBe(
      "analyst",
    );
    const gone = respond(401, { detail: "invalid credentials" });
    expect(await createLiveAuth("http://api.test", gone.fetchFn).resume()).toBeNull();
    const down = (async () => {
      throw new TypeError("network");
    }) as typeof fetch;
    expect(await createLiveAuth("http://api.test", down).resume()).toBeNull();
  });
});
