import type { DataSource, FlightFile, WsFrame } from "../types";
import { MockTimeline } from "./timeline";

/** Same cadence as the backend's `/ws/live` batches (FR-30). */
export const FRAME_INTERVAL_MS = 100;

export interface MockSourceOptions {
  loadFlight: () => Promise<FlightFile>;
  now?: () => number;
  setInterval?: (fn: () => void, ms: number) => () => void;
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
          const timeline = new MockTimeline(flight, now());
          let last = timeline.startMs;
          let seq = 0;
          onState("open");
          stopTimer = every(() => {
            const t = now();
            const slice = timeline.between(last, t);
            last = t;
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
