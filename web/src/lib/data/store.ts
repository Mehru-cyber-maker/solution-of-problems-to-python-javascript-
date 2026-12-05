import { createStore } from "zustand/vanilla";

import type { AgentStep, Alert, ConnectionState, MessageEnvelope, WsFrame } from "./types";

/** Messages kept for the feed; the 3D scene samples from its own particle buffer (Phase 8b). */
export const MESSAGE_BUFFER = 2_000;
const RATE_WINDOW_MS = 1_000;

export interface LiveState {
  connection: ConnectionState;
  /** Newest last; at most MESSAGE_BUFFER. */
  messages: MessageEnvelope[];
  totalMessages: number;
  /** Messages per second over the last second of frames. */
  messageRate: number;
  /** Alerts by ID, latest status wins (at-least-once delivery: updates are idempotent). */
  alerts: Record<string, Alert>;
  /** Agent steps by run ID, ordered by seq, de-duplicated by step_id. */
  runs: Record<string, AgentStep[]>;
  /** Messages the server dropped for this client (slow client, FR-30). */
  dropped: number;
  /** Frames missing from the seq sequence. */
  lostFrames: number;
  lastSeq: number | null;
  setConnection: (state: ConnectionState) => void;
  ingest: (frame: WsFrame, receivedAt?: number) => void;
  reset: () => void;
}

const initial = {
  connection: "idle" as ConnectionState,
  messages: [] as MessageEnvelope[],
  totalMessages: 0,
  messageRate: 0,
  alerts: {} as Record<string, Alert>,
  runs: {} as Record<string, AgentStep[]>,
  dropped: 0,
  lostFrames: 0,
  lastSeq: null as number | null,
};

export function createLiveStore() {
  const recent: { at: number; n: number }[] = [];
  return createStore<LiveState>()((set, get) => ({
    ...initial,
    setConnection: (connection) => set({ connection }),
    reset: () => {
      recent.length = 0;
      set({ ...initial });
    },
    ingest: (frame, receivedAt = Date.now()) => {
      const s = get();
      recent.push({ at: receivedAt, n: frame.messages.length });
      while (recent.length > 0 && (recent[0]?.at ?? 0) <= receivedAt - RATE_WINDOW_MS)
        recent.shift();
      const messageRate = recent.reduce((sum, r) => sum + r.n, 0) * (1000 / RATE_WINDOW_MS);

      let messages = s.messages;
      if (frame.messages.length > 0) {
        messages = s.messages.concat(frame.messages);
        if (messages.length > MESSAGE_BUFFER) messages = messages.slice(-MESSAGE_BUFFER);
      }
      let alerts = s.alerts;
      if (frame.alerts.length > 0) {
        alerts = { ...s.alerts };
        for (const a of frame.alerts) alerts[a.alert_id] = a;
      }
      let runs = s.runs;
      if (frame.agent_steps.length > 0) {
        runs = { ...s.runs };
        for (const step of frame.agent_steps) {
          const run = runs[step.run_id] ?? [];
          if (run.some((x) => x.step_id === step.step_id)) continue;
          runs[step.run_id] = [...run, step].sort((a, b) => a.seq - b.seq);
        }
      }
      // A new connection restarts seq at 0; only count gaps within one connection.
      const gap = s.lastSeq !== null && frame.seq > s.lastSeq ? frame.seq - s.lastSeq - 1 : 0;
      set({
        messages,
        totalMessages: s.totalMessages + frame.messages.length,
        messageRate,
        alerts,
        runs,
        dropped: s.dropped + frame.dropped,
        lostFrames: s.lostFrames + gap,
        lastSeq: frame.seq,
      });
    },
  }));
}

export type LiveStore = ReturnType<typeof createLiveStore>;
