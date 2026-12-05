import { describe, expect, it, vi } from "vitest";

import { withSyntheticLoad, parseLoad, MAX_SYNTHETIC_LOAD } from "@/lib/data/mock/load";
import type { DataSource, MessageEnvelope, WsFrame } from "@/lib/data/types";

import { createPipelineFeed, FLUSH_MS, type FeedBatch } from "./feed";
import { SceneDriver } from "./scene";
import { createWorkerFeed, type WorkerLike } from "./workerFeed";
import type { FromWorker, ToWorker } from "./protocol";

const env = (id: string, over: Partial<MessageEnvelope["msg"]> = {}): MessageEnvelope =>
  ({
    id,
    msg: {
      schema_version: 1,
      ts: 1,
      drone_id: 1,
      src_ip: "127.0.0.1",
      src_port: 14580,
      dst_port: 14550,
      sys_id: 1,
      comp_id: 1,
      seq: 0,
      msg_id: 30,
      msg_type: "ATTITUDE",
      length: 28,
      signed: false,
      payload: {},
      direction: "drone_to_gcs",
      ...over,
    },
  }) as MessageEnvelope;

const frame = (seq: number, messages: MessageEnvelope[]): WsFrame => ({
  type: "batch",
  seq,
  messages,
  alerts: [],
  agent_steps: [],
  dropped: 0,
});

/** A source whose frames the test pushes by hand. */
function manualSource() {
  let push: ((f: WsFrame) => void) | null = null;
  const source: DataSource = {
    kind: "mock",
    start({ onFrame, onState }) {
      push = onFrame;
      onState("open");
      return () => undefined;
    },
  };
  return { source, push: (f: WsFrame) => push?.(f) };
}

describe("feed pipeline", () => {
  it("delivers at most one batch per flush interval, with routes aligned to the messages", () => {
    const { source, push } = manualSource();
    let tick: () => void = () => undefined;
    const intervals: number[] = [];
    const feed = createPipelineFeed(source, {
      now: () => 1_000,
      every: (fn, ms) => {
        tick = fn;
        intervals.push(ms);
        return () => undefined;
      },
    });
    const batches: FeedBatch[] = [];
    feed.start({ onBatch: (b) => batches.push(b), onState: () => undefined });
    push(frame(0, [env("1-0"), env("1-1")]));
    push(frame(1, [env("1-2")]));
    tick();
    expect(intervals).toEqual([FLUSH_MS]);
    expect(batches).toHaveLength(1);
    expect(batches[0]?.frames).toHaveLength(2);
    expect(batches[0]?.route.link.length).toBe(3);
    expect(batches[0]?.model?.nodes.map((n) => n.key)).toEqual(["gcs", "drone:1"]);
    tick(); // nothing new, layout unchanged
    expect(batches).toHaveLength(1);
  });
});

describe("worker feed", () => {
  function fakeWorker() {
    const sent: ToWorker[] = [];
    const w: WorkerLike = {
      postMessage: (m) => sent.push(m),
      onmessage: null,
      onerror: null,
      terminate: vi.fn(),
    };
    const emit = (data: FromWorker) => w.onmessage?.({ data } as MessageEvent<FromWorker>);
    return { w, sent, emit };
  }

  it("starts the worker with the token and relays batches, states and token refreshes", async () => {
    const { w, sent, emit } = fakeWorker();
    let token = "t1";
    const refresh = vi.fn(async () => {
      token = "t2";
      return true;
    });
    const feed = createWorkerFeed({
      dataSource: "live",
      wsUrl: "ws://x/ws/live",
      flightUrl: "http://x/mock/flight.json",
      load: 500,
      getAccessToken: () => token,
      refresh,
      createWorker: () => w,
    });
    const batches: FeedBatch[] = [];
    const states: string[] = [];
    const stop = feed.start({ onBatch: (b) => batches.push(b), onState: (s) => states.push(s) });
    expect(sent[0]).toMatchObject({ type: "start", dataSource: "live", token: "t1", load: 0 });

    emit({ type: "state", state: "open" });
    emit({
      type: "batch",
      batch: {
        frames: [],
        route: { link: new Int32Array(0), bits: new Uint8Array(0) },
        model: null,
      },
    });
    emit({ type: "refresh" });
    await Promise.resolve();
    await Promise.resolve();
    expect(refresh).toHaveBeenCalledOnce();
    expect(sent.at(-1)).toEqual({ type: "refreshed", ok: true, token: "t2" });
    expect(states).toEqual(["open"]);
    expect(batches).toHaveLength(1);

    stop();
    expect(sent.at(-1)).toEqual({ type: "stop" });
    expect(w.terminate).toHaveBeenCalled();
  });

  it("falls back when the worker script fails", () => {
    const { w } = fakeWorker();
    const onWorkerError = vi.fn();
    createWorkerFeed({
      dataSource: "mock",
      wsUrl: "",
      flightUrl: "",
      load: 0,
      getAccessToken: () => null,
      refresh: async () => false,
      onWorkerError,
      createWorker: () => w,
    }).start({ onBatch: () => undefined, onState: () => undefined });
    w.onerror?.({} as ErrorEvent);
    expect(onWorkerError).toHaveBeenCalledOnce();
    expect(w.terminate).toHaveBeenCalled();
  });
});

describe("synthetic load (?load=, mock only)", () => {
  it("parses and bounds the parameter", () => {
    expect(parseLoad("?load=3000")).toBe(3000);
    expect(parseLoad("?load=-4")).toBe(0);
    expect(parseLoad("?load=abc")).toBe(0);
    expect(parseLoad("?load=999999")).toBe(MAX_SYNTHETIC_LOAD);
  });

  it("adds about rate × interval copies of drone telemetry with unique IDs", () => {
    const { source, push } = manualSource();
    let t = 0;
    const out: WsFrame[] = [];
    withSyntheticLoad(source, 2_000, () => t).start({
      onFrame: (f) => out.push(f),
      onState: () => undefined,
    });
    for (let i = 0; i < 10; i++) {
      t += 100;
      push(frame(i, [env(`${t}-0`)]));
    }
    const all = out.flatMap((f) => f.messages);
    expect(all.length).toBeGreaterThanOrEqual(10 + 1_900);
    expect(new Set(all.map((m) => m.id)).size).toBe(all.length);
  });
});

describe("scene driver", () => {
  it("draws each link from its first node to its second, bowed upwards", () => {
    const d = new SceneDriver();
    d.setModel({
      nodes: [
        { key: "gcs", pos: [0, 0, 0] },
        { key: "drone:1", pos: [4, 1, 0] },
      ] as never,
      links: [{ key: "gcs~drone:1", from: "gcs", to: "drone:1" }] as never,
    });
    const out = new Float32Array(3);
    d.curve(0, 0, out, 0);
    expect([...out]).toEqual([0, 0, 0]);
    d.curve(0, 1, out, 0);
    expect([...out]).toEqual([4, 1, 0]);
    d.curve(0, 0.5, out, 0);
    expect(out[1]).toBeGreaterThan(0.5); // above the straight line
  });
});
