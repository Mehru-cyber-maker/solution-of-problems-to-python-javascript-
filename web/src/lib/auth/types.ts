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
  refreshToken: string;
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
  refresh(session: Session): Promise<Session>;
  logout(session: Session): Promise<void>;
}
