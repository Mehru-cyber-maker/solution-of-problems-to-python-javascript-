import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { contractErrors } from "@/test/contracts";

import type { FlightFile, WsFrame } from "../types";
import { CYCLE_MS, EPISODES } from "./script";
import { overlayPolicy } from "./overlay";
import { MockTimeline } from "./timeline";

const flight = JSON.parse(
  readFileSync(join(__dirname, "..", "..", "..", "..", "public", "mock", "flight.json"), "utf8"),
) as FlightFile;
const START = 1_796_400_000_000;

function frames(timeline: MockTimeline, fromMs: number, toMs: number, stepMs = 100): WsFrame[] {
  const out: WsFrame[] = [];
  let seq = 0;
  for (let t = fromMs; t < toMs; t += stepMs) {
    out.push({ type: "batch", seq: seq++, ...timeline.between(t, t + stepMs), dropped: 0 });
  }
  return out;
}

const streamMs = (id: string) => Number(id.split("-")[0]);

describe("mock timeline", () => {
  const timeline = new MockTimeline(flight, START);
  const twoCycles = frames(timeline, START, START + 2 * CYCLE_MS);

  it("every frame over two cycles matches the ws_frame contract", () => {
    for (const f of twoCycles) expect(contractErrors("ws_frame", f)).toEqual([]);
  });

  it("is deterministic for a given start time", () => {
    const again = frames(new MockTimeline(flight, START), START, START + 2 * CYCLE_MS);
    expect(again).toEqual(twoCycles);
  });

  it("message IDs are unique, increase, and match each message's ts", () => {
    const msgs = twoCycles.flatMap((f) => f.messages);
    expect(new Set(msgs.map((m) => m.id)).size).toBe(msgs.length);
    for (let i = 1; i < msgs.length; i++) {
      const [a, b] = [msgs[i - 1], msgs[i]];
      expect(streamMs(b!.id)).toBeGreaterThanOrEqual(streamMs(a!.id));
    }
    for (const m of msgs) expect(Math.round(m.msg.ts * 1000)).toBe(streamMs(m.id));
  });

  it("replays the normal flight at its recorded rate (about 84 msg/s plus the attacks)", () => {
    const normal = twoCycles
      .flatMap((f) => f.messages)
      .filter((m) => [14550, 14580, 14581, 14582].includes(m.msg.src_port));
    const perSecond = normal.length / ((2 * CYCLE_MS) / 1000);
    expect(perSecond).toBeGreaterThan(80);
    expect(perSecond).toBeLessThan(90);
  });

  it("raises one alert per episode per cycle, citing frames from the attacker's endpoint", () => {
    const msgs = new Map(twoCycles.flatMap((f) => f.messages).map((m) => [m.id, m.msg]));
    const alerts = twoCycles.flatMap((f) => f.alerts);
    const ids = new Set(alerts.map((a) => a.alert_id));
    expect(ids.size).toBe(2 * EPISODES.length);
    for (const a of alerts) {
      const ep = EPISODES.find((e) => e.attackType === a.attack_type && e.droneId === a.drone_id);
      expect(ep).toBeDefined();
      expect(a.evidence_msg_ids.length).toBeGreaterThan(0);
      for (const id of a.evidence_msg_ids) {
        const m = msgs.get(id);
        expect(m?.src_port).toBe(ep?.attacker.port);
        expect(m?.src_ip).toBe("127.0.0.1");
        expect(streamMs(id)).toBeLessThanOrEqual(Math.round(a.ts * 1000));
      }
    }
  });

  it("keeps an alert's evidence fixed while its status moves on", () => {
    const byId = new Map<string, string[][]>();
    const statuses = new Map<string, string[]>();
    for (const a of twoCycles.flatMap((f) => f.alerts)) {
      byId.set(a.alert_id, [...(byId.get(a.alert_id) ?? []), a.evidence_msg_ids]);
      statuses.set(a.alert_id, [...(statuses.get(a.alert_id) ?? []), a.status]);
    }
    for (const evidence of byId.values()) for (const e of evidence) expect(e).toEqual(evidence[0]);
    const seen = new Set([...statuses.values()].map((s) => s.join(">")));
    expect(seen).toEqual(
      new Set(["open>investigating>awaiting_approval", "open>investigating>open"]),
    );
  });

  it("streams each investigation as ordered steps that cite the alert's evidence", () => {
    const steps = twoCycles.flatMap((f) => f.agent_steps);
    const runs = new Map<string, typeof steps>();
    for (const s of steps) runs.set(s.run_id, [...(runs.get(s.run_id) ?? []), s]);
    expect(runs.size).toBe(2 * EPISODES.length);
    for (const run of runs.values()) {
      expect(run.map((s) => s.seq)).toEqual(run.map((_, i) => i));
      expect(run[0]?.kind).toBe("thought");
      expect(run.at(-1)?.kind).toBe("final");
      const decision = run.find((s) => s.kind === "decision");
      const approval = run.some((s) => s.kind === "approval_request");
      expect(approval).toBe(decision?.data.decision === "block_sender");
      for (const s of run) expect(s.data.mock).toBe(true);
    }
  });

  it("between() is half-open, so consecutive windows never repeat or skip an event", () => {
    const whole = timeline.between(START, START + 5_000);
    const parts = [
      timeline.between(START, START + 2_500),
      timeline.between(START + 2_500, START + 5_000),
    ];
    expect(parts.flatMap((p) => p.messages)).toEqual(whole.messages);
    expect(timeline.between(START + 10, START + 10).messages).toEqual([]);
  });

  it("an approved block drops the attacker's frames and silences its next episode (ADR-0013)", () => {
    const inj = EPISODES.findIndex((e) => e.attackType === "command_injection");
    const ep = EPISODES[inj];
    if (!ep) throw new Error("no injection episode");
    const { ip, port, sysId } = ep.attacker;
    const from = START + CYCLE_MS; // approved at the start of cycle 1
    const policy = overlayPolicy({
      blocks: [{ ip, port, sysId, from, to: from + 3_600_000 }],
      overrides: {},
    });
    const fromAttacker = (evs: ReturnType<MockTimeline["events"]>) =>
      evs.filter(
        (e) =>
          (e.kind === "message" &&
            e.message.msg.src_port === port &&
            e.message.msg.sys_id === sysId) ||
          (e.kind !== "message" && e.episode?.index === inj),
      );
    // Cycle 0 (before the block) is untouched; cycle 1 has no frames, alert or agent steps from the attacker.
    expect(fromAttacker(timeline.events(START, from, policy)).length).toBeGreaterThan(0);
    expect(fromAttacker(timeline.events(from, from + CYCLE_MS, policy))).toEqual([]);
    // Without the block, cycle 1 has them.
    expect(fromAttacker(timeline.events(from, from + CYCLE_MS)).length).toBeGreaterThan(0);
    // Other episodes still run (an alert event repeats as its status moves on: count alert IDs).
    const ids = new Set(
      timeline
        .events(from, from + CYCLE_MS, policy)
        .flatMap((e) => (e.kind === "alert" ? [e.alert.alert_id] : [])),
    );
    expect(ids.size).toBe(EPISODES.length - 1);
  });
});
