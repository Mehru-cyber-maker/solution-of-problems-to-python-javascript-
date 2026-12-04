import { describe, expect, it } from "vitest";

import { frameSummary, readRendererStats, registerRendererStats } from "./perf";

describe("perf helpers", () => {
  it("summarises frame times", () => {
    const steady = Array.from({ length: 60 }, () => 1000 / 60);
    expect(frameSummary(steady).fps).toBeCloseTo(60, 5);
    const spiky = [...Array.from({ length: 95 }, () => 10), ...Array.from({ length: 5 }, () => 50)];
    expect(frameSummary(spiky).p95Ms).toBe(10);
    expect(frameSummary([...spiky, 50]).p95Ms).toBe(50);
    expect(frameSummary([])).toEqual({ fps: 0, p95Ms: 0 });
  });

  it("only the registered canvas can unregister itself", () => {
    const a = () => ({ calls: 1, triangles: 2, geometries: 3, textures: 4 });
    const b = () => ({ calls: 9, triangles: 9, geometries: 9, textures: 9 });
    const offA = registerRendererStats(a);
    registerRendererStats(b);
    offA();
    expect(readRendererStats()?.calls).toBe(9);
  });
});
