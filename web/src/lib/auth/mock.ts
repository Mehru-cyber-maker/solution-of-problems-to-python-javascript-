import { AuthError, type AuthBackend, type Session, type SessionUser } from "./types";

/**
 * Demo accounts for mock mode only (NEXT_PUBLIC_DATA_SOURCE=mock). They exist in this bundle and nowhere else:
 * the backend has no such users, and these "tokens" open nothing.
 */
export const DEMO_ACCOUNTS: readonly { email: string; password: string; user: SessionUser }[] = [
  {
    email: "admin@demo.sentinel",
    password: "demo-admin",
    user: {
      id: "00000000-0000-4000-8000-00000000a001",
      email: "admin@demo.sentinel",
      role: "admin",
    },
  },
  {
    email: "analyst@demo.sentinel",
    password: "demo-analyst",
    user: {
      id: "00000000-0000-4000-8000-00000000a002",
      email: "analyst@demo.sentinel",
      role: "analyst",
    },
  },
];

const ACCESS_TTL_MS = 15 * 60_000;

export function createMockAuth(now: () => number = () => Date.now()): AuthBackend {
  const session = (user: SessionUser): Session => ({
    user,
    accessToken: `mock.${user.role}.${now()}`,
    accessExpiresAt: now() + ACCESS_TTL_MS,
  });
  return {
    kind: "mock",
    async login(email, password) {
      const acct = DEMO_ACCOUNTS.find(
        (a) => a.email === email.trim().toLowerCase() && a.password === password,
      );
      if (!acct) throw new AuthError("Wrong e-mail or password.", "invalid");
      return session(acct.user);
    },
    async refresh(s) {
      return session(s.user);
    },
    // Mock sessions are kept in sessionStorage by the provider (they open nothing).
    async resume() {
      return null;
    },
    async logout() {},
  };
}
