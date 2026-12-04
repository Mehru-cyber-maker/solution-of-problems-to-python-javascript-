import type { AgentStep, Alert, MavMessage, WsFrame } from "@/lib/contracts/types";

export type { AgentStep, Alert, MavMessage, WsFrame };
export type MessageEnvelope = WsFrame["messages"][number];

export type ConnectionState =
  "idle" | "connecting" | "open" | "reconnecting" | "closed" | "unauthorized";

/** A source of `/ws/live` batch frames: the real WebSocket or the mock replay (FR-52). */
export interface DataSource {
  readonly kind: "mock" | "live";
  /** Starts delivering frames; returns a function that stops the source. */
  start(handlers: {
    onFrame: (frame: WsFrame) => void;
    onState: (state: ConnectionState) => void;
  }): () => void;
}

/** `public/mock/flight.json`, written by scripts/build-mock-data.mjs. */
export interface FlightFile {
  source: string;
  note: string;
  period_ms: number;
  messages: { dt_ms: number; msg: Omit<MavMessage, "ts" | "raw_hex"> }[];
}
