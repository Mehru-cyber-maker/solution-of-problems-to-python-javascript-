import { LIVE_CLOSE_UNAUTHORIZED, liveProtocols } from "@/lib/api/client";

import type { DataSource, WsFrame } from "./types";

/** The subset of the browser WebSocket the live source uses (injectable for tests). */
export interface SocketLike {
  onopen: ((ev: unknown) => void) | null;
  onmessage: ((ev: { data: unknown }) => void) | null;
  onclose: ((ev: { code: number }) => void) | null;
  onerror: ((ev: unknown) => void) | null;
  close(code?: number): void;
}

export interface LiveSourceOptions {
  url: string;
  /** Current access token; null when logged out. */
  getAccessToken: () => string | null;
  /** Refreshes the access token after a 4401 close; resolves false when the session is gone. */
  refresh: () => Promise<boolean>;
  openSocket?: (url: string, protocols: string[]) => SocketLike;
  /** Reconnect delay for attempt n (from 1): exponential with jitter, capped at 10 s. */
  backoffMs?: (attempt: number) => number;
  setTimeout?: (fn: () => void, ms: number) => () => void;
}

export function defaultBackoff(attempt: number, random: () => number = Math.random): number {
  const base = Math.min(10_000, 500 * 2 ** (attempt - 1));
  return Math.round(base * (0.75 + random() * 0.5));
}

/** Rejects anything that is not a batch frame with the expected arrays (the socket is not trusted blindly). */
export function parseFrame(data: unknown): WsFrame | null {
  if (typeof data !== "string") return null;
  try {
    const v = JSON.parse(data) as Partial<WsFrame>;
    if (
      v.type === "batch" &&
      typeof v.seq === "number" &&
      Array.isArray(v.messages) &&
      Array.isArray(v.alerts) &&
      Array.isArray(v.agent_steps) &&
      typeof v.dropped === "number"
    ) {
      return v as WsFrame;
    }
  } catch {
    // fall through
  }
  return null;
}

/** `/ws/live` with the ADR-0006 subprotocol token, refresh on 4401 and reconnect with backoff. */
export function createLiveSource(options: LiveSourceOptions): DataSource {
  const open =
    options.openSocket ??
    ((url, protocols) => new WebSocket(url, protocols) as unknown as SocketLike);
  const backoff = options.backoffMs ?? ((n: number) => defaultBackoff(n));
  const later =
    options.setTimeout ??
    ((fn: () => void, ms: number) => {
      const h = globalThis.setTimeout(fn, ms);
      return () => globalThis.clearTimeout(h);
    });

  return {
    kind: "live",
    start({ onFrame, onState }) {
      let stopped = false;
      let socket: SocketLike | null = null;
      let cancelTimer: (() => void) | undefined;
      let attempt = 0;

      const connect = () => {
        if (stopped) return;
        const token = options.getAccessToken();
        if (!token) {
          onState("unauthorized");
          return;
        }
        onState(attempt === 0 ? "connecting" : "reconnecting");
        const ws = open(options.url, liveProtocols(token));
        socket = ws;
        ws.onopen = () => {
          attempt = 0;
          onState("open");
        };
        ws.onmessage = (ev) => {
          const frame = parseFrame(ev.data);
          if (frame) onFrame(frame);
        };
        ws.onerror = () => undefined;
        ws.onclose = (ev) => {
          socket = null;
          if (stopped) return;
          if (ev.code === LIVE_CLOSE_UNAUTHORIZED) {
            void options.refresh().then((ok) => {
              if (stopped) return;
              if (ok) connect();
              else onState("unauthorized");
            });
            return;
          }
          attempt += 1;
          onState("reconnecting");
          cancelTimer = later(connect, backoff(attempt));
        };
      };

      connect();
      return () => {
        stopped = true;
        cancelTimer?.();
        socket?.close(1000);
        onState("closed");
      };
    },
  };
}
