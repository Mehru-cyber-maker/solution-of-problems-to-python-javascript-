"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { useHydrated } from "@/lib/hooks/useClient";
import { publicConfig } from "@/lib/publicConfig";

import { createLiveAuth } from "./live";
import { createMockAuth } from "./mock";
import type { AuthBackend, Session } from "./types";

/**
 * Mock sessions survive a reload through sessionStorage (they open nothing). Live tokens never touch storage: the
 * access token is in memory and a reload resumes the session from the httpOnly refresh cookie (ADR-0014).
 */
const MOCK_SESSION_KEY = "dronenet.mock-session";
const REFRESH_LEAD_MS = 60_000;

interface AuthContextValue {
  backend: AuthBackend["kind"];
  session: Session | null;
  /**
   * False until the session a reload left behind has been read (mock: sessionStorage; live: one refresh from the
   * cookie), so guards do not redirect to the login page too early.
   */
  ready: boolean;
  login: (email: string, password: string) => Promise<Session>;
  logout: () => Promise<void>;
  /** For the live data source after a 4401 close; resolves false when the session is gone. */
  refresh: () => Promise<boolean>;
  getAccessToken: () => string | null;
}

const AuthContext = createContext<AuthContextValue | null>(null);

function readStored(): Session | null {
  try {
    const raw = window.sessionStorage.getItem(MOCK_SESSION_KEY);
    return raw ? (JSON.parse(raw) as Session) : null;
  } catch {
    return null;
  }
}

function writeStored(session: Session | null) {
  try {
    if (session) window.sessionStorage.setItem(MOCK_SESSION_KEY, JSON.stringify(session));
    else window.sessionStorage.removeItem(MOCK_SESSION_KEY);
  } catch {
    // storage blocked: the session simply lasts until reload
  }
}

export function AuthProvider({
  children,
  backend: injected,
}: {
  children: ReactNode;
  backend?: AuthBackend;
}) {
  const backend = useMemo<AuthBackend>(
    () =>
      injected ??
      (publicConfig.dataSource === "live" ? createLiveAuth(publicConfig.apiUrl) : createMockAuth()),
    [injected],
  );
  // Read once on the client; the server render has no session. Guards wait for `ready`, so the stored session
  // never changes the hydrated markup.
  const [session, setSession] = useState<Session | null>(() =>
    backend.kind === "mock" && typeof window !== "undefined" ? readStored() : null,
  );
  const hydrated = useHydrated();
  const [resumed, setResumed] = useState(backend.kind === "mock");
  const ready = hydrated && resumed;
  const sessionRef = useRef<Session | null>(session);

  const update = useCallback(
    (s: Session | null) => {
      sessionRef.current = s;
      setSession(s);
      if (backend.kind === "mock") writeStored(s);
    },
    [backend.kind],
  );

  // Live: one refresh from the cookie on load. A login that finishes first wins.
  useEffect(() => {
    if (backend.kind !== "live") return;
    let cancelled = false;
    void backend.resume().then((s) => {
      if (cancelled) return;
      if (s && !sessionRef.current) update(s);
      setResumed(true);
    });
    return () => {
      cancelled = true;
    };
  }, [backend, update]);

  const refresh = useCallback(async () => {
    const current = sessionRef.current;
    if (!current) return false;
    try {
      update(await backend.refresh(current));
      return true;
    } catch {
      update(null);
      return false;
    }
  }, [backend, update]);

  useEffect(() => {
    if (!session) return;
    const delay = Math.max(5_000, session.accessExpiresAt - Date.now() - REFRESH_LEAD_MS);
    const h = window.setTimeout(() => void refresh(), delay);
    return () => window.clearTimeout(h);
  }, [session, refresh]);

  const value = useMemo<AuthContextValue>(
    () => ({
      backend: backend.kind,
      session,
      ready,
      login: async (email, password) => {
        const s = await backend.login(email, password);
        update(s);
        return s;
      },
      logout: async () => {
        const current = sessionRef.current;
        update(null);
        if (current) await backend.logout(current);
      },
      refresh,
      getAccessToken: () => sessionRef.current?.accessToken ?? null,
    }),
    [backend, session, ready, refresh, update],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth outside <AuthProvider>");
  return ctx;
}
