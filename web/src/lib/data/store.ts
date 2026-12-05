import { createStore } from "zustand/vanilla";

import type { ModelSnapshot } from "@/lib/airspace/model";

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
  /** The airspace layout and flags from the feed worker (ADR-0012); null until the first batch. */
  airspace: ModelSnapshot | null;
  setConnection: (state: ConnectionState) => void;
  ingest: (frame: WsFrame, receivedAt?: number) => void;
  /** Applies a whole feed batch with one store update (one render per batch). */
  ingestBatch: (
    frames: readonly WsFrame[],
    model: ModelSnapshot | null,
    receivedAt?: number,
  ) => void;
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
  airspace: null as ModelSnapshot | null,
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
    ingest: (frame, receivedAt = Date.now()) => get().ingestBatch([frame], null, receivedAt),
    ingestBatch: (frames, model, receivedAt = Date.now()) => {
      const s = get();
      const count = frames.reduce((n, f) => n + f.messages.length, 0);
      recent.push({ at: receivedAt, n: count });
      while (recent.length > 0 && (recent[0]?.at ?? 0) <= receivedAt - RATE_WINDOW_MS)
        recent.shift();
      const messageRate = recent.reduce((sum, r) => sum + r.n, 0) * (1000 / RATE_WINDOW_MS);

      let messages = s.messages;
      if (count > 0) {
        messages = s.messages.concat(...frames.map((f) => f.messages));
        if (messages.length > MESSAGE_BUFFER) messages = messages.slice(-MESSAGE_BUFFER);
      }
      let alerts = s.alerts;
      let runs = s.runs;
      let dropped = s.dropped;
      let lostFrames = s.lostFrames;
      let lastSeq = s.lastSeq;
      for (const frame of frames) {
        if (frame.alerts.length > 0) {
          if (alerts === s.alerts) alerts = { ...s.alerts };
          for (const a of frame.alerts) alerts[a.alert_id] = a;
        }
        if (frame.agent_steps.length > 0) {
          if (runs === s.runs) runs = { ...s.runs };
          for (const step of frame.agent_steps) {
            const run = runs[step.run_id] ?? [];
            if (run.some((x) => x.step_id === step.step_id)) continue;
            runs[step.run_id] = [...run, step].sort((a, b) => a.seq - b.seq);
          }
        }
        // A new connection restarts seq at 0; only count gaps within one connection.
        lostFrames += lastSeq !== null && frame.seq > lastSeq ? frame.seq - lastSeq - 1 : 0;
        lastSeq = frame.seq;
        dropped += frame.dropped;
      }
      set({
        messages,
        totalMessages: s.totalMessages + count,
        messageRate,
        alerts,
        runs,
        dropped,
        lostFrames,
        lastSeq,
        airspace: model ?? s.airspace,
      });
    },
  }));
}

export type LiveStore = ReturnType<typeof createLiveStore>;
