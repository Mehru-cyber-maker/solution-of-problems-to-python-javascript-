import type { DataSource, FlightFile, WsFrame } from "../types";
import type { MockControl } from "./overlay";
import { MockTimeline } from "./timeline";

/** Same cadence as the backend's `/ws/live` batches (FR-30). */
export const FRAME_INTERVAL_MS = 100;

export interface MockSourceOptions {
  loadFlight: () => Promise<FlightFile>;
  now?: () => number;
  setInterval?: (fn: () => void, ms: number) => () => void;
  /**
   * Start of the shared mock timeline (epoch ms). The mock backend builds the same timeline, so the past it
   * serves and the live feed agree on every ID (ADR-0013). Defaults to the moment the flight has loaded.
   */
  epochMs?: number;
  /** Where the live feed starts reading (defaults to the epoch). */
  fromMs?: number;
  /** Blocks, status overrides and injected records from the mock backend. */
  control?: MockControl;
}

const browserInterval = (fn: () => void, ms: number) => {
  const handle = globalThis.setInterval(fn, ms);
  return () => globalThis.clearInterval(handle);
};

/**
 * Replays the mock timeline as `/ws/live` batch frames every 100 ms, with no network beyond loading the
 * static flight file from this web server.
 */
export function createMockSource(options: MockSourceOptions): DataSource {
  const now = options.now ?? (() => Date.now());
  const every = options.setInterval ?? browserInterval;
  return {
    kind: "mock",
    start({ onFrame, onState }) {
      let stopped = false;
      let stopTimer: (() => void) | undefined;
      onState("connecting");
      options
        .loadFlight()
        .then((flight) => {
          if (stopped) return;
          const timeline = new MockTimeline(flight, options.epochMs ?? now());
          let last = options.fromMs ?? timeline.startMs;
          let seq = 0;
          onState("open");
          stopTimer = every(() => {
            const t = now();
            const control = options.control;
            const slice = timeline.between(last, t, control?.policy());
            last = t;
            if (control) {
              const extra = control.drain();
              slice.alerts.push(...extra.alerts);
              slice.agent_steps.push(...extra.agent_steps);
            }
            const frame: WsFrame = { type: "batch", seq: seq++, ...slice, dropped: 0 };
            onFrame(frame);
          }, FRAME_INTERVAL_MS);
        })
        .catch(() => {
          if (!stopped) onState("closed");
        });
      return () => {
        stopped = true;
        stopTimer?.();
        onState("closed");
      };
    },
  };
}

export async function fetchFlight(url = "/mock/flight.json"): Promise<FlightFile> {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`mock flight data: HTTP ${res.status}`);
  return (await res.json()) as FlightFile;
}
