export type Role = "admin" | "analyst";

export interface SessionUser {
  id: string;
  email: string;
  role: Role;
}

export interface Session {
  user: SessionUser;
  accessToken: string;
  /** Epoch ms when the access token expires. */
  accessExpiresAt: number;
}

export class AuthError extends Error {
  constructor(
    message: string,
    readonly kind: "invalid" | "rate_limited" | "network",
  ) {
    super(message);
  }
}

/** How the UI logs in: the backend (live) or the built-in demo accounts (mock). */
export interface AuthBackend {
  readonly kind: "mock" | "live";
  login(email: string, password: string): Promise<Session>;
  /** A new access token. Live: from the httpOnly refresh cookie (ADR-0014), which also rotates. */
  refresh(session: Session): Promise<Session>;
  /** The session a reload left behind (live: the refresh cookie), or null. Never throws. */
  resume(): Promise<Session | null>;
  logout(session: Session): Promise<void>;
}
