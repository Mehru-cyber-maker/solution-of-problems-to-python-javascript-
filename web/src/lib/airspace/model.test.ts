import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { CYCLE_MS, EPISODES } from "@/lib/data/mock/script";
import { MockTimeline } from "@/lib/data/mock/timeline";
import type { Alert, FlightFile, MessageEnvelope } from "@/lib/data/types";

import { FeedPipeline } from "./feed";
import { Flags, senderKey, snapshotClassifier } from "./flags";
import {
  AirspaceModel,
  enuMetres,
  GCS_KEY,
  ROUTE_MALICIOUS,
  ROUTE_REVERSE,
  SCENE_RADIUS,
  type ModelSnapshot,
} from "./model";

const flight = JSON.parse(
  readFileSync(join(__dirname, "..", "..", "..", "public", "mock", "flight.json"), "utf8"),
) as FlightFile;
const START = 1_796_400_000_000;

interface Routed {
  env: MessageEnvelope;
  link: number;
  bits: number;
}

/** One mock cycle through the pipeline, flushed every 100 ms like the worker. */
function runCycle() {
  const timeline = new MockTimeline(flight, START);
  const pipeline = new FeedPipeline();
  const routed: Routed[] = [];
  let model: ModelSnapshot | null = null;
  let seq = 0;
  for (let t = START; t < START + CYCLE_MS; t += 100) {
    pipeline.push(
      { type: "batch", seq: seq++, ...timeline.between(t, t + 100), dropped: 0 },
      t + 100,
    );
    const batch = pipeline.flush(t + 100);
    if (!batch) continue;
    const messages = batch.frames.flatMap((f) => f.messages);
    expect(batch.route.link.length).toBe(messages.length);
    messages.forEach((env, i) =>
      routed.push({ env, link: batch.route.link[i] ?? -1, bits: batch.route.bits[i] ?? 0 }),
    );
    model = batch.model ?? model;
  }
  if (!model) throw new Error("no model");
  return { routed, model };
}

const { routed, model } = runCycle();
const linkKey = (i: number) => model.links[i]?.key;

describe("airspace model over one mock cycle", () => {
  it("finds the ground station, three placed drones and one node per attacker", () => {
    const roles = model.nodes.map((n) => [n.role, n.key]);
    expect(roles).toContainEqual(["gcs", GCS_KEY]);
    for (const id of [1, 2, 3]) {
      const drone = model.nodes.find((n) => n.key === `drone:${id}`);
      expect(drone?.hasFix).toBe(true);
      expect(Math.hypot(drone?.pos[0] ?? 99, drone?.pos[2] ?? 99)).toBeLessThanOrEqual(
        SCENE_RADIUS,
      );
    }
    const senders = model.nodes.filter((n) => n.role === "sender").map((n) => n.endpoint);
    expect(senders.sort()).toEqual(
      EPISODES.map((e) => `${e.attacker.ip}:${e.attacker.port}/${e.attacker.sysId}`).sort(),
    );
  });

  it("routes telemetry drone→GCS and GCS heartbeats GCS→drone on the same link", () => {
    const tele = routed.find((r) => r.env.msg.msg_type === "ATTITUDE" && r.env.msg.drone_id === 2);
    const hb = routed.find(
      (r) =>
        r.env.msg.direction === "gcs_to_drone" &&
        r.env.msg.sys_id === 255 &&
        r.env.msg.drone_id === 2 &&
        r.env.msg.src_port === 14550,
    );
    expect(linkKey(tele?.link ?? -1)).toBe("gcs~drone:2");
    expect(linkKey(hb?.link ?? -1)).toBe("gcs~drone:2");
    expect((tele?.bits ?? 0) & ROUTE_REVERSE).toBe(ROUTE_REVERSE);
    expect((hb?.bits ?? 0) & ROUTE_REVERSE).toBe(0);
  });

  it("sends injected commands from the attacker's node to the drone, and spoofed telemetry to the GCS", () => {
    const inj = routed.find((r) => r.env.msg.src_port === 14999);
    expect(linkKey(inj?.link ?? -1)).toBe("sender:127.0.0.1:14999/42~drone:1");
    // The GPS spoofer uses drone 3's own sys ID from another port: not mistaken for the drone.
    const gps = routed.find((r) => r.env.msg.src_port === 15002);
    expect(linkKey(gps?.link ?? -1)).toBe("sender:127.0.0.1:15002/3~gcs");
  });

  it("paints every attack packet after its alert red, and never a legitimate one", () => {
    for (const ep of EPISODES) {
      const sender = `${ep.attacker.ip}:${ep.attacker.port}/${ep.attacker.sysId}`;
      const alertAt = START + ep.startMs + ep.alertAfterMs;
      const after = routed.filter(
        (r) => senderKey(r.env.msg) === sender && r.env.msg.ts * 1000 > alertAt + 100,
      );
      expect(after.length).toBeGreaterThan(0);
      for (const r of after) expect(r.bits & ROUTE_MALICIOUS).toBe(ROUTE_MALICIOUS);
    }
    const legit = new Set([
      "127.0.0.1:14580/1",
      "127.0.0.1:14581/2",
      "127.0.0.1:14582/3",
      "127.0.0.1:14550/255",
    ]);
    const falseRed = routed.filter(
      (r) => legit.has(senderKey(r.env.msg)) && r.bits & ROUTE_MALICIOUS,
    );
    expect(falseRed).toEqual([]);
  });

  it("flags the attacker nodes and their links with the attack type", () => {
    const inj = model.nodes.find((n) => n.endpoint === "127.0.0.1:14999/42");
    expect(inj?.flagged).toBe(true);
    expect(inj?.attackTypes).toEqual(["command_injection"]);
    expect(model.links.find((l) => l.from === inj?.key)?.flagged).toBe(true);
    expect(model.links.find((l) => l.key === "gcs~drone:1")?.flagged).toBe(false);
    const classify = snapshotClassifier(model.flags);
    const evidence = model.flags.evidence[0] ?? "";
    expect(classify(evidence, { src_ip: "x", src_port: 1, sys_id: 1 })).toBe(true);
  });

  it("reports link rates", () => {
    const rate = model.links.find((l) => l.key === "gcs~drone:1")?.rate ?? 0;
    expect(rate).toBeGreaterThan(20);
    expect(rate).toBeLessThan(60);
  });

  it("sends no layout when nothing changed", () => {
    const m = new AirspaceModel();
    expect(m.snapshot(0, true)).not.toBeNull();
    expect(m.snapshot(10)).toBeNull();
  });
});

describe("flags", () => {
  const alert = (id: string, status: Alert["status"], evidence: string[]): Alert =>
    ({
      alert_id: id,
      status,
      evidence_msg_ids: evidence,
      attack_type: "replay",
      drone_id: 1,
    }) as unknown as Alert;

  it("flags a sender while its alert is active and clears it when resolved", () => {
    const f = new Flags();
    f.note("1-0", "127.0.0.1:15003/255");
    expect(f.apply(alert("a", "open", ["1-0"]))).toBe(true);
    expect(f.isMalicious("9-9", "127.0.0.1:15003/255")).toBe(true);
    expect(f.apply(alert("a", "open", ["1-0"]))).toBe(false);
    expect(f.apply(alert("a", "resolved", ["1-0"]))).toBe(true);
    expect(f.isFlaggedSender("127.0.0.1:15003/255")).toBe(false);
    // Evidence stays evidence: the cited packet is still shown as malicious.
    expect(f.isMalicious("1-0", "127.0.0.1:15003/255")).toBe(true);
  });

  it("flags only the evidence when the cited packets were never seen", () => {
    const f = new Flags();
    f.apply(alert("b", "open", ["5-0"]));
    expect(f.snapshot().senders).toEqual([]);
    expect(f.isMalicious("5-0", "anyone")).toBe(true);
  });
});

describe("geometry", () => {
  it("converts degrees to metres", () => {
    const { east, north } = enuMetres({ lat: 47.3977, lon: 8.5456 }, { lat: 47.3987, lon: 8.5466 });
    expect(north).toBeCloseTo(110.5, 0);
    expect(east).toBeCloseTo(75.4, 0);
  });
});
