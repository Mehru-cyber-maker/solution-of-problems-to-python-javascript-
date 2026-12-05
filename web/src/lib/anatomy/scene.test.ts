import { describe, expect, it } from "vitest";

import type { WsMessage } from "@/lib/api/sentinel";

import { evidenceEndpoints, ghostTrack } from "./ghost";
import { COMPONENT_IDS, getComponent } from "./model";
import {
  CENTRE,
  ENTER_XRAY,
  EXPLODE_DISTANCE,
  LEAVE_XRAY,
  OVERVIEW,
  XRAY,
  distance,
  explodedPosition,
  flowPoints,
  focusPreset,
  schematicCallouts,
  zoomLevelFor,
  type Vec3,
} from "./scene";

describe("zoom levels", () => {
  it("enters X-ray when zooming in and leaves it with hysteresis", () => {
    expect(distance(OVERVIEW.position, OVERVIEW.target)).toBeGreaterThan(LEAVE_XRAY);
    expect(distance(XRAY.position, XRAY.target)).toBeLessThan(ENTER_XRAY);
    expect(zoomLevelFor(0, ENTER_XRAY + 0.01)).toBe(0);
    expect(zoomLevelFor(0, ENTER_XRAY - 0.01)).toBe(1);
    expect(zoomLevelFor(1, (ENTER_XRAY + LEAVE_XRAY) / 2)).toBe(1);
    expect(zoomLevelFor(1, LEAVE_XRAY + 0.01)).toBe(0);
    expect(zoomLevelFor(2, 10)).toBe(2);
  });
});

describe("exploded view", () => {
  it("moves each part outward from the centre by up to EXPLODE_DISTANCE", () => {
    for (const id of COMPONENT_IDS) {
      const base = getComponent(id)?.camera.target as unknown as Vec3;
      expect(explodedPosition(base, 0)).toEqual(base);
      const out = explodedPosition(base, 1);
      expect(distance(out, base)).toBeCloseTo(EXPLODE_DISTANCE, 6);
      expect(distance(out, CENTRE)).toBeGreaterThan(distance(base, CENTRE));
    }
  });

  it("keeps the camera's view of a part when the part moves", () => {
    const at0 = focusPreset("cmp_gnss", 0);
    const at1 = focusPreset("cmp_gnss", 1);
    expect(at0?.target).toEqual(getComponent("cmp_gnss")?.camera.target);
    const offset = (p: typeof at0) => p!.position.map((v, i) => v - p!.target[i]!);
    expect(offset(at1).map((v) => v.toFixed(6))).toEqual(offset(at0).map((v) => v.toFixed(6)));
    expect(focusPreset("cmp_nope", 0)).toBeUndefined();
  });

  it("draws the data flow GNSS → flight controller → telemetry radio → ground station", () => {
    expect(flowPoints(0)).toHaveLength(4);
  });
});

describe("2D schematic", () => {
  it("has one callout per component and none overlap", () => {
    const callouts = schematicCallouts();
    expect(callouts.map((c) => c.id).sort()).toEqual([...COMPONENT_IDS].sort());
    for (const a of callouts) {
      for (const b of callouts) {
        if (a === b || a.side !== b.side) continue;
        expect(Math.abs(a.label.y - b.label.y)).toBeGreaterThanOrEqual(30);
      }
    }
  });
});

describe("ghost drone", () => {
  const fix = (
    id: string,
    ts: number,
    port: number,
    lat: number,
    lon: number,
    vx = 0,
    vy = 0,
  ): WsMessage =>
    ({
      id,
      msg: {
        ts,
        src_ip: "127.0.0.1",
        src_port: port,
        msg_type: "GLOBAL_POSITION_INT",
        payload: { lat, lon, vx, vy },
      },
    }) as unknown as WsMessage;

  it("compares injected fixes with dead reckoning from the drone's own fixes", () => {
    // The drone flies north at 5 m/s; the attacker reports it ~100 m east a second later.
    const lat0 = 473_965_000;
    const lon0 = 85_440_000;
    const msgs = [
      fix("1-0", 100, 14580, lat0, lon0, 500, 0),
      fix("2-0", 101, 15002, lat0 + 450, lon0 + 13_220),
      fix("3-0", 100.5, 14580, lat0 + 225, lon0, 500, 0),
    ];
    const g = ghostTrack(msgs, new Set(["127.0.0.1:15002"]));
    expect(g.reported.map((p) => p.injected)).toEqual([false, false, true]);
    expect(g.injectedCount).toBe(1);
    // Dead reckoning from the 100.5 s fix: 2.5 m further north, same longitude.
    const est = g.estimate.at(-1)!;
    expect(est.x).toBeCloseTo(0, 6);
    expect(est.y).toBeCloseTo(225e-7 * 111_320 + 2.5, 3);
    expect(g.maxGapM).toBeGreaterThan(95);
    expect(g.maxGapM).toBeLessThan(105);
  });

  it("is empty without fixes and has no gap without an injection", () => {
    expect(ghostTrack([], new Set()).maxGapM).toBeNull();
    const g = ghostTrack([fix("1-0", 1, 14580, 1, 1)], new Set());
    expect(g.maxGapM).toBeNull();
    expect(g.estimate).toHaveLength(1);
    expect(evidenceEndpoints([fix("1-0", 1, 15002, 1, 1)])).toEqual(new Set(["127.0.0.1:15002"]));
  });
});
