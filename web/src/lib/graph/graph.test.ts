import { describe, expect, it } from "vitest";

import type { AirLink, AirNode } from "@/lib/airspace/model";

import { GraphState, layout2d } from "./graph";

const node = (key: string, role: AirNode["role"], flagged = false): AirNode => ({
  key,
  role,
  label: key,
  droneId: role === "drone" ? Number(key.split(":")[1]) : null,
  endpoint: role === "sender" ? key.slice(7) : null,
  pos: [0, 0, 0],
  hasFix: true,
  flagged,
  attackTypes: flagged ? ["command_injection"] : [],
  lastSeenMs: 0,
});
const link = (from: string, to: string, rate: number, flagged = false): AirLink => ({
  key: `${from}~${to}`,
  from,
  to,
  rate,
  flagged,
});

describe("graph state", () => {
  it("keeps node objects and the data object while only rates change", () => {
    const g = new GraphState();
    const snap = {
      nodes: [node("gcs", "gcs"), node("drone:1", "drone")],
      links: [link("gcs", "drone:1", 40)],
    };
    const a = g.sync(snap);
    const first = a.nodes[0];
    if (first) first.x = 12; // the layout writes positions
    const b = g.sync({ ...snap, links: [link("gcs", "drone:1", 55)] });
    expect(b).toBe(a);
    expect(b.links[0]?.rate).toBe(55);
    expect(b.nodes.find((n) => n.id === "gcs")?.rate).toBe(55);
    expect(b.nodes[0]?.x).toBe(12);
  });

  it("hands over new data when a sender appears or is flagged", () => {
    const g = new GraphState();
    const base = { nodes: [node("gcs", "gcs"), node("drone:1", "drone")], links: [] };
    const a = g.sync(base);
    const s = "sender:127.0.0.1:14999/42";
    const b = g.sync({
      nodes: [...base.nodes, node(s, "sender")],
      links: [link(s, "drone:1", 5)],
    });
    expect(b).not.toBe(a);
    const c = g.sync({
      nodes: [...base.nodes, node(s, "sender", true)],
      links: [link(s, "drone:1", 5, true)],
    });
    expect(c).not.toBe(b);
    expect(c.nodes.find((n) => n.id === s)?.flagged).toBe(true);
    expect(c.nodes[0]).toBe(b.nodes[0]);
  });

  it("lays out the 2D view in columns by role", () => {
    const g = new GraphState();
    const d = g.sync({
      nodes: [
        node("gcs", "gcs"),
        node("drone:2", "drone"),
        node("drone:1", "drone"),
        node("sender:x", "sender"),
      ],
      links: [],
    });
    const pos = layout2d(d.nodes, 800, 400);
    expect(pos.get("gcs")?.x).toBeLessThan(pos.get("drone:1")?.x ?? 0);
    expect(pos.get("drone:1")?.x).toBeLessThan(pos.get("sender:x")?.x ?? 0);
    expect(pos.get("drone:1")?.y).toBeLessThan(pos.get("drone:2")?.y ?? 0);
  });
});
