import { describe, expect, it } from "vitest";

import { createLiveStore, MESSAGE_BUFFER } from "./store";
import type { AgentStep, Alert, MessageEnvelope, WsFrame } from "./types";

const msg = (n: number): MessageEnvelope => ({
  id: `${1000 + n}-0`,
  msg: {
    schema_version: 1,
    ts: 1 + n / 1000,
    drone_id: 1,
    src_ip: "127.0.0.1",
    src_port: 14580,
    dst_port: 14550,
    sys_id: 1,
    comp_id: 1,
    seq: n % 256,
    msg_id: 0,
    msg_type: "HEARTBEAT",
    length: 9,
    signed: false,
    payload: {},
    direction: "drone_to_gcs",
  },
});
const alert = (status: Alert["status"]): Alert => ({
  schema_version: 1,
  alert_id: "11111111-1111-4111-8111-111111111111",
  ts: 1,
  drone_id: 1,
  attack_type: "replay",
  score: 0.9,
  evidence_msg_ids: ["1000-0"],
  shap_top_features: [],
  model_version: "rule-x",
  affected_components: [],
  status,
});
const step = (seq: number, id: string): AgentStep => ({
  schema_version: 1,
  step_id: id,
  run_id: "22222222-2222-4222-8222-222222222222",
  seq,
  ts: 1,
  mode: "investigation",
  node: "n",
  kind: "thought",
  summary: "s",
  data: {},
});
const batch = (seq: number, parts: Partial<WsFrame>): WsFrame => ({
  type: "batch",
  seq,
  messages: [],
  alerts: [],
  agent_steps: [],
  dropped: 0,
  ...parts,
});

describe("live store", () => {
  it("keeps the newest messages up to the buffer size and counts all of them", () => {
    const store = createLiveStore();
    const all = Array.from({ length: MESSAGE_BUFFER + 50 }, (_, i) => msg(i));
    store.getState().ingest(batch(0, { messages: all }));
    const s = store.getState();
    expect(s.messages).toHaveLength(MESSAGE_BUFFER);
    expect(s.messages[0]?.id).toBe(all[50]?.id);
    expect(s.totalMessages).toBe(MESSAGE_BUFFER + 50);
  });

  it("upserts alerts by ID and de-duplicates agent steps (at-least-once delivery)", () => {
    const store = createLiveStore();
    store.getState().ingest(batch(0, { alerts: [alert("open")], agent_steps: [step(1, "b")] }));
    store.getState().ingest(
      batch(1, {
        alerts: [alert("awaiting_approval")],
        agent_steps: [step(0, "a"), step(1, "b")],
      }),
    );
    const s = store.getState();
    expect(Object.values(s.alerts).map((a) => a.status)).toEqual(["awaiting_approval"]);
    expect(Object.values(s.runs)[0]?.map((x) => x.step_id)).toEqual(["a", "b"]);
  });

  it("measures the message rate over the last second and counts drops and lost frames", () => {
    const store = createLiveStore();
    for (let i = 0; i < 10; i++)
      store.getState().ingest(batch(i, { messages: [msg(i)], dropped: 1 }), 1000 + i * 100);
    expect(store.getState().messageRate).toBe(10);
    store.getState().ingest(batch(13, {}), 2500);
    const s = store.getState();
    expect(s.lostFrames).toBe(3);
    expect(s.dropped).toBe(10);
    // Frames received at 1.6–1.9 s are still inside the one-second window ending at 2.5 s.
    expect(s.messageRate).toBe(4);
    store.getState().ingest(batch(14, {}), 4000);
    expect(store.getState().messageRate).toBe(0);
  });

  it("does not count a reconnect's seq restart as lost frames", () => {
    const store = createLiveStore();
    store.getState().ingest(batch(40, {}));
    store.getState().ingest(batch(0, {}));
    expect(store.getState().lostFrames).toBe(0);
  });
});
