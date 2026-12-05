import { describe, expect, it } from "vitest";

import type { AgentStep, Alert } from "@/lib/data/types";

import { liveRunsFor, mergeAlerts, mergeSteps, toAlert } from "./view";

const alert = (id: string, ts: number, status: Alert["status"] = "open"): Alert => ({
  schema_version: 1,
  alert_id: id,
  ts,
  drone_id: 1,
  attack_type: "replay",
  score: 0.9,
  evidence_msg_ids: ["1-0"],
  shap_top_features: [["f", 0.5]],
  model_version: "m",
  affected_components: [],
  status,
});

const step = (run: string, seq: number, data: Record<string, unknown> = {}): AgentStep => ({
  schema_version: 1,
  step_id: `${run}-${seq}`,
  run_id: run,
  seq,
  ts: seq,
  mode: "investigation",
  node: "n",
  kind: "thought",
  summary: "s",
  data,
});

describe("alert view merging", () => {
  it("the feed's copy wins, feed-only alerts join, and the filter applies after merging", () => {
    const loaded = [alert("a", 1), alert("b", 2, "awaiting_approval")];
    const live = { b: alert("b", 2, "resolved"), c: alert("c", 3) };
    expect(mergeAlerts(loaded, live, {}).map((a) => [a.alert_id, a.status])).toEqual([
      ["c", "open"],
      ["b", "resolved"],
      ["a", "open"],
    ]);
    expect(mergeAlerts(loaded, live, { status: "open" }).map((a) => a.alert_id)).toEqual([
      "c",
      "a",
    ]);
  });

  it("normalises the REST shape back to the contract", () => {
    const out = {
      ...alert("a", 1),
      shap_top_features: [["msg_rate", 0.7]],
      received_at: 1,
      updated_at: 1,
      updates: 1,
    };
    expect(toAlert(out).shap_top_features).toEqual([["msg_rate", 0.7]]);
  });

  it("merges steps by id in seq order and finds the feed's runs about an alert", () => {
    const merged = mergeSteps([step("r", 2), step("r", 0)], [step("r", 1), step("r", 2)]);
    expect(merged.map((s) => s.seq)).toEqual([0, 1, 2]);
    const runs = { r: [step("r", 0, { alert_id: "a" })], s: [step("s", 0, { alert_id: "b" })] };
    expect(liveRunsFor("a", runs)).toEqual(["r"]);
  });
});
