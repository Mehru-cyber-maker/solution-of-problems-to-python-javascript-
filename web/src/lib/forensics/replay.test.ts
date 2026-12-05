import { describe, expect, it } from "vitest";

import type { AgentStep, Alert, MessageEnvelope, WsFrame } from "@/lib/data/types";

import { ReplayClock, createReplaySource, density } from "./replay";

const msg = (ms: number): MessageEnvelope => ({
  id: `${ms}-0`,
  msg: {
    schema_version: 1,
    ts: ms / 1000,
    drone_id: 1,
    src_ip: "127.0.0.1",
    src_port: 14580,
    dst_port: 14550,
    sys_id: 1,
    comp_id: 1,
    seq: 0,
    msg_id: 0,
    msg_type: "HEARTBEAT",
    length: 9,
    signed: false,
    payload: {},
    direction: "drone_to_gcs",
  },
});

describe("replay clock", () => {
  it("plays at the chosen speed, pauses, seeks and stops at the end", () => {
    let real = 0;
    const c = new ReplayClock(1_000, 11_000, () => real);
    expect(c.position()).toBe(1_000);
    c.play();
    real = 1_000;
    expect(c.position()).toBe(2_000);
    c.setSpeed(4);
    real = 2_000;
    expect(c.position()).toBe(6_000);
    c.pause();
    real = 9_000;
    expect(c.position()).toBe(6_000);
    c.seek(0);
    expect(c.position()).toBe(1_000);
    c.play();
    real = 20_000;
    expect(c.position()).toBe(11_000);
    expect(c.playing).toBe(false);
    c.play(); // at the end, play starts over
    expect(c.position()).toBe(1_000);
  });
});

describe("replay source", () => {
  it("emits each message, alert and agent step once, in order, and replays alerts as raised", () => {
    let real = 0;
    const clock = new ReplayClock(0, 10_000, () => real);
    const messages = [100, 200, 1_500, 3_000, 9_999].map(msg);
    const alert = { ts: 1.6, status: "resolved", alert_id: "a" } as Alert;
    const steps = [1.7, 2.4].map((ts, seq) => ({ ts, seq, step_id: `s${seq}` }) as AgentStep);
    let tick = () => undefined as void;
    const frames: WsFrame[] = [];
    const stop = createReplaySource(messages, [alert], steps, clock, {
      every: (fn) => {
        tick = fn;
        return () => undefined;
      },
    }).start({ onFrame: (f) => frames.push(f), onState: () => undefined });
    clock.play();
    clock.setSpeed(2);
    for (const t of [500, 1_000, 1_000, 5_000]) {
      real = t;
      tick();
    }
    stop();
    expect(frames.flatMap((f) => f.messages.map((m) => m.id))).toEqual(messages.map((m) => m.id));
    expect(frames.flatMap((f) => f.alerts)).toEqual([{ ...alert, status: "open" }]);
    expect(frames.flatMap((f) => f.agent_steps.map((st) => st.step_id))).toEqual(["s0", "s1"]);
  });

  it("counts messages per bin", () => {
    expect(density([100, 200, 900].map(msg), 0, 1_000, 2)).toEqual([2, 1]);
  });
});
