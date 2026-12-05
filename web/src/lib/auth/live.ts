import { createApiClient } from "@/lib/api/client";

import { AuthError, type AuthBackend, type Session } from "./types";

type Fetch = typeof globalThis.fetch;

/**
 * Logs in against the backend (`/api/auth/*`). The access token stays in memory; the refresh token lives in an
 * httpOnly, SameSite=Strict cookie that page scripts cannot read (ADR-0014), so a reload resumes the session
 * with one refresh call instead of asking for the password again.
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
    user: { id: string; email: string; role: "admin" | "analyst" };
  }): Session => ({
    user: { id: t.user.id, email: t.user.email, role: t.user.role },
    accessToken: t.access_token,
    accessExpiresAt: now() + t.expires_in * 1000,
  });
  // The cookie is scoped to /api/auth; `include` lets the browser send and store it across ports.
  const refreshFromCookie = async (): Promise<Session> => {
    try {
      const { data, response } = await client.POST("/api/auth/refresh", {
        body: {},
        credentials: "include",
      });
      if (!data) return fail(response.status);
      return toSession(data);
    } catch (e) {
      if (e instanceof AuthError) throw e;
      return fail(undefined);
    }
  };
  return {
    kind: "live",
    async login(email, password) {
      try {
        const { data, response } = await client.POST("/api/auth/login", {
          body: { email, password, refresh_in_cookie: true },
          credentials: "include",
        });
        if (!data) return fail(response.status);
        return toSession(data);
      } catch (e) {
        if (e instanceof AuthError) throw e;
        return fail(undefined);
      }
    },
    refresh: refreshFromCookie,
    async resume() {
      try {
        return await refreshFromCookie();
      } catch {
        return null;
      }
    },
    async logout(session) {
      await client
        .POST("/api/auth/logout", {
          headers: { Authorization: `Bearer ${session.accessToken}` },
          credentials: "include",
        })
        .catch(() => undefined);
    },
  };
}
