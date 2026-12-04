import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import type { ConnectionState, FlightFile, WsFrame } from "../types";
import { createMockSource, FRAME_INTERVAL_MS } from "./source";

const flight = JSON.parse(
  readFileSync(join(__dirname, "..", "..", "..", "..", "public", "mock", "flight.json"), "utf8"),
) as FlightFile;

function harness() {
  let now = 1_796_400_000_000;
  let tick: (() => void) | null = null;
  let intervalMs = 0;
  const source = createMockSource({
    loadFlight: () => Promise.resolve(flight),
    now: () => now,
    setInterval: (fn, ms) => {
      tick = fn;
      intervalMs = ms;
      return () => {
        tick = null;
      };
    },
  });
  const frames: WsFrame[] = [];
  const states: ConnectionState[] = [];
  const stop = source.start({ onFrame: (f) => frames.push(f), onState: (s) => states.push(s) });
  const advance = (ms: number) => {
    for (let t = 0; t < ms; t += FRAME_INTERVAL_MS) {
      now += FRAME_INTERVAL_MS;
      tick?.();
    }
  };
  return {
    frames,
    states,
    stop,
    advance,
    interval: () => intervalMs,
    ticking: () => tick !== null,
  };
}

describe("mock data source", () => {
  it("emits a batch frame every 100 ms with increasing seq and no drops", async () => {
    const h = harness();
    await Promise.resolve();
    await Promise.resolve();
    expect(h.states).toEqual(["connecting", "open"]);
    expect(h.interval()).toBe(100);
    h.advance(10_000);
    expect(h.frames).toHaveLength(100);
    expect(h.frames.map((f) => f.seq)).toEqual(h.frames.map((_, i) => i));
    expect(h.frames.every((f) => f.dropped === 0)).toBe(true);
    const total = h.frames.reduce((n, f) => n + f.messages.length, 0);
    expect(total).toBeGreaterThan(800);
    expect(h.frames.some((f) => f.alerts.length > 0)).toBe(true);
  });

  it("stops ticking and reports closed", async () => {
    const h = harness();
    await Promise.resolve();
    await Promise.resolve();
    h.stop();
    expect(h.ticking()).toBe(false);
    expect(h.states.at(-1)).toBe("closed");
  });

  it("reports closed when the flight data cannot be loaded", async () => {
    const states: ConnectionState[] = [];
    createMockSource({ loadFlight: () => Promise.reject(new Error("404")) }).start({
      onFrame: () => undefined,
      onState: (s) => states.push(s),
    });
    await new Promise((r) => setTimeout(r, 0));
    expect(states).toEqual(["connecting", "closed"]);
  });
});
