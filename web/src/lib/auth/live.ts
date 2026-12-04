import { createApiClient } from "@/lib/api/client";

import { AuthError, type AuthBackend, type Session } from "./types";

type Fetch = typeof globalThis.fetch;

/**
 * Logs in against the backend (`/api/auth/*`). Tokens stay in memory only (ADR-0011): a reload means logging in
 * again. Phase 8c moves the refresh token into an httpOnly cookie.
 */
export function createLiveAuth(
  baseUrl: string,
  fetchFn?: Fetch,
  now: () => number = () => Date.now(),
): AuthBackend {
  const client = createApiClient(fetchFn === undefined ? { baseUrl } : { baseUrl, fetch: fetchFn });
  const fail = (status: number | undefined): never => {
    if (status === 429)
      throw new AuthError("Too many attempts. Wait a minute and try again.", "rate_limited");
    if (status === 401 || status === 403 || status === 422)
      throw new AuthError("Wrong e-mail or password.", "invalid");
    throw new AuthError("The server could not be reached.", "network");
  };
  const toSession = (t: {
    access_token: string;
    expires_in: number;
    refresh_token: string;
    user: { id: string; email: string; role: "admin" | "analyst" };
  }): Session => ({
    user: { id: t.user.id, email: t.user.email, role: t.user.role },
    accessToken: t.access_token,
    accessExpiresAt: now() + t.expires_in * 1000,
    refreshToken: t.refresh_token,
  });
  return {
    kind: "live",
    async login(email, password) {
      try {
        const { data, response } = await client.POST("/api/auth/login", {
          body: { email, password },
        });
        if (!data) return fail(response.status);
        return toSession(data);
      } catch (e) {
        if (e instanceof AuthError) throw e;
        return fail(undefined);
      }
    },
    async refresh(session) {
      const { data, response } = await client.POST("/api/auth/refresh", {
        body: { refresh_token: session.refreshToken },
      });
      if (!data) return fail(response.status);
      return toSession(data);
    },
    async logout(session) {
      await client
        .POST("/api/auth/logout", { headers: { Authorization: `Bearer ${session.accessToken}` } })
        .catch(() => undefined);
    },
  };
}
