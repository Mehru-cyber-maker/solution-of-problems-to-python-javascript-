import { describe, expect, it } from "vitest";

import { createLiveSource, defaultBackoff, parseFrame, type SocketLike } from "./live";
import type { ConnectionState, WsFrame } from "./types";

class FakeSocket implements SocketLike {
  onopen: SocketLike["onopen"] = null;
  onmessage: SocketLike["onmessage"] = null;
  onclose: SocketLike["onclose"] = null;
  onerror: SocketLike["onerror"] = null;
  closedWith: number | null = null;
  constructor(
    readonly url: string,
    readonly protocols: string[],
  ) {}
  close(code?: number) {
    this.closedWith = code ?? 1000;
  }
}

const frame: WsFrame = {
  type: "batch",
  seq: 3,
  messages: [],
  alerts: [],
  agent_steps: [],
  dropped: 2,
};

function harness(opts: { token?: string | null; refresh?: boolean } = {}) {
  const sockets: FakeSocket[] = [];
  const timers: { fn: () => void; ms: number }[] = [];
  let token = opts.token === undefined ? "tok-1" : opts.token;
  const source = createLiveSource({
    url: "ws://api.test/ws/live",
    getAccessToken: () => token,
    refresh: async () => {
      if (opts.refresh === false) return false;
      token = "tok-2";
      return true;
    },
    openSocket: (url, protocols) => {
      const s = new FakeSocket(url, protocols);
      sockets.push(s);
      return s;
    },
    backoffMs: (n) => n * 1000,
    setTimeout: (fn, ms) => {
      timers.push({ fn, ms });
      return () => undefined;
    },
  });
  const frames: WsFrame[] = [];
  const states: ConnectionState[] = [];
  const stop = source.start({ onFrame: (f) => frames.push(f), onState: (s) => states.push(s) });
  return { sockets, timers, frames, states, stop };
}

describe("live data source", () => {
  it("sends the token as a subprotocol, never in the URL (ADR-0006)", () => {
    const h = harness();
    expect(h.sockets[0]?.url).toBe("ws://api.test/ws/live");
    expect(h.sockets[0]?.protocols).toEqual(["dronenet.v1", "bearer.tok-1"]);
  });

  it("delivers valid frames and ignores anything else", () => {
    const h = harness();
    h.sockets[0]?.onopen?.({});
    h.sockets[0]?.onmessage?.({ data: JSON.stringify(frame) });
    h.sockets[0]?.onmessage?.({ data: "not json" });
    h.sockets[0]?.onmessage?.({ data: JSON.stringify({ type: "other" }) });
    expect(h.frames).toEqual([frame]);
    expect(h.states).toEqual(["connecting", "open"]);
  });

  it("reconnects with backoff after an unexpected close", () => {
    const h = harness();
    h.sockets[0]?.onclose?.({ code: 1006 });
    expect(h.states.at(-1)).toBe("reconnecting");
    expect(h.timers[0]?.ms).toBe(1000);
    h.timers[0]?.fn();
    h.sockets[1]?.onclose?.({ code: 1006 });
    expect(h.timers[1]?.ms).toBe(2000);
    h.timers[1]?.fn();
    h.sockets[2]?.onopen?.({});
    h.sockets[2]?.onclose?.({ code: 1011 });
    expect(h.timers[2]?.ms).toBe(1000);
  });

  it("refreshes the token on 4401 and reconnects with the new one", async () => {
    const h = harness();
    h.sockets[0]?.onclose?.({ code: 4401 });
    await Promise.resolve();
    await Promise.resolve();
    expect(h.sockets[1]?.protocols).toEqual(["dronenet.v1", "bearer.tok-2"]);
  });

  it("reports unauthorized when the refresh fails or there is no token", async () => {
    const h = harness({ refresh: false });
    h.sockets[0]?.onclose?.({ code: 4401 });
    await Promise.resolve();
    await Promise.resolve();
    expect(h.states.at(-1)).toBe("unauthorized");
    expect(harness({ token: null }).states).toEqual(["unauthorized"]);
  });

  it("closes the socket cleanly when stopped and does not reconnect", () => {
    const h = harness();
    h.stop();
    expect(h.sockets[0]?.closedWith).toBe(1000);
    h.sockets[0]?.onclose?.({ code: 1000 });
    expect(h.timers).toHaveLength(0);
    expect(h.states.at(-1)).toBe("closed");
  });

  it("parseFrame needs every batch field", () => {
    expect(parseFrame(JSON.stringify({ ...frame, dropped: undefined }))).toBeNull();
    expect(parseFrame(42)).toBeNull();
  });

  it("backoff grows exponentially with jitter and caps at about 10 s", () => {
    expect(defaultBackoff(1, () => 0.5)).toBe(500);
    expect(defaultBackoff(3, () => 0.5)).toBe(2000);
    expect(defaultBackoff(20, () => 1)).toBe(12_500);
    expect(defaultBackoff(20, () => 0)).toBe(7_500);
  });
});
