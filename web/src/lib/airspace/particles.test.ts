import { describe, expect, it } from "vitest";

import type { MessageEnvelope } from "@/lib/data/types";

import { ROUTE_MALICIOUS, ROUTE_REVERSE } from "./model";
import {
  MALICIOUS_SHARE,
  PARTICLE_SHAPE,
  ParticleField,
  samplingLabel,
  type CurveFn,
} from "./particles";

const env = (id: string): MessageEnvelope =>
  ({ id, msg: { src_ip: "127.0.0.1", src_port: 14580, sys_id: 1 } }) as unknown as MessageEnvelope;

/** Link l runs along x from l*10 to l*10+1; y and z are 0. */
const line: CurveFn = (link, t, out, o) => {
  out[o] = link * 10 + t;
  out[o + 1] = 0;
  out[o + 2] = 0;
};

/** Offers `rate` packets per second for `ms`, retuning every 100 ms like the page does. */
function feed(field: ParticleField, rate: number, ms: number, start = 1_000_000, bits = 0) {
  let kept = 0;
  let offered = 0;
  for (let t = start; t < start + ms; t += 100) {
    field.retune(t);
    const n = (rate * 100) / 1000;
    for (let i = 0; i < n; i++) {
      offered++;
      if (field.spawn(env(`${t}-${i}`), 0, bits, t + (i * 100) / n)) kept++;
    }
  }
  return { kept, offered, end: start + ms };
}

describe("particle field (FR-53)", () => {
  it("never holds more live particles than its capacity", () => {
    const field = new ParticleField(1_000);
    // Without retuning, every packet is kept: the ring overwrites the oldest instead of growing.
    for (let i = 0; i < 5_000; i++) field.spawn(env(String(i)), 0, 0, 1_000);
    field.step(1_001, line);
    expect(field.normalCount).toBe(1_000);
    expect(field.normalCount + field.badCount).toBeLessThanOrEqual(field.capacity);
  });

  it("samples above the budget and reports the rate it draws at", () => {
    const field = new ParticleField(1_000);
    const { kept, offered, end } = feed(field, 10_000, 3_000);
    field.retune(end);
    const info = field.sampling(end);
    const budget = (1_000 * 0.9 * 1000) / field.lifeMs; // packets/s the pool can show
    expect(info.normal).toBeCloseTo(budget / 10_000, 2);
    // After the first second (when the rate is known) the kept share matches the reported p.
    expect(kept / offered).toBeLessThan(0.2);
    expect(samplingLabel(info.normal)).toBe("1 in 18");
    field.step(end, line);
    expect(field.normalCount).toBeLessThanOrEqual(1_000);
  });

  it("draws everything when traffic fits the budget", () => {
    const field = new ParticleField(5_000);
    const { kept, offered, end } = feed(field, 85, 2_000);
    expect(kept).toBe(offered);
    expect(field.sampling(end).normal).toBe(1);
    expect(samplingLabel(1)).toBe("all packets");
  });

  it("keeps a share of the budget for malicious packets during a normal flood", () => {
    const field = new ParticleField(1_000);
    const budget = (1_000 * 0.9 * 1000) / field.lifeMs;
    let t = 1_000_000;
    for (; t < 1_003_000; t += 100) {
      field.retune(t);
      for (let i = 0; i < 1_000; i++) field.spawn(env(`n${t}-${i}`), 0, 0, t);
      for (let i = 0; i < 5; i++) field.spawn(env(`b${t}-${i}`), 1, ROUTE_MALICIOUS, t);
    }
    field.retune(t);
    const info = field.sampling(t);
    expect(budget * MALICIOUS_SHARE).toBeGreaterThan(50); // 50/s malicious fits its share
    expect(info.malicious).toBe(1);
    expect(info.normal).toBeLessThan(0.06);
  });

  it("gives each class its own shape and buffer", () => {
    expect(PARTICLE_SHAPE.normal.mesh).not.toBe(PARTICLE_SHAPE.malicious.mesh);
    expect(PARTICLE_SHAPE.normal.glyph).not.toBe(PARTICLE_SHAPE.malicious.glyph);
    const field = new ParticleField(10);
    field.spawn(env("a"), 0, 0, 0);
    field.spawn(env("b"), 1, ROUTE_MALICIOUS, 0);
    field.step(800, line);
    expect(field.normalCount).toBe(1);
    expect(field.badCount).toBe(1);
    expect(field.messageAt("normal", 0)?.id).toBe("a");
    expect(field.messageAt("malicious", 0)?.id).toBe("b");
    expect(field.badPos[0]).toBeCloseTo(10.5); // link 1, halfway
  });

  it("runs reverse packets from the far end", () => {
    const field = new ParticleField(4);
    field.spawn(env("up"), 0, 0, 0);
    field.spawn(env("down"), 0, ROUTE_REVERSE, 0);
    field.step(field.lifeMs / 4, line);
    expect(field.normalPos[0]).toBeCloseTo(0.25);
    expect(field.normalPos[3]).toBeCloseTo(0.75);
  });

  it("recolours packets in flight when an alert flags their sender", () => {
    const field = new ParticleField(4);
    field.spawn(env("x"), 0, 0, 0);
    field.spawn(env("y"), 0, 0, 0);
    expect(field.recolor((e) => e.id === "y")).toBe(1);
    field.step(100, line);
    expect(field.messageAt("malicious", 0)?.id).toBe("y");
    expect(field.messageAt("normal", 0)?.id).toBe("x");
  });

  it("releases particles when they reach the end and hides ones scheduled later", () => {
    const field = new ParticleField(4);
    field.spawn(env("now"), 0, 0, 0);
    field.spawn(env("later"), 0, 0, 50);
    field.step(10, line);
    expect(field.normalCount).toBe(1);
    field.step(field.lifeMs + 1, line);
    expect(field.normalCount).toBe(1); // "now" expired, "later" still flying
    field.step(field.lifeMs + 60, line);
    expect(field.normalCount).toBe(0);
    expect(field.messageAt("normal", 0)).toBeNull();
  });
});
