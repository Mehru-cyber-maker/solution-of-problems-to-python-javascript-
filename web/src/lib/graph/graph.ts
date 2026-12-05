/**
 * The network graph's data (FR-55): who talks to whom, from the live airspace model (ADR-0012). The force
 * layout library adds positions to the node objects and swaps link endpoints for node objects, so the same
 * objects are kept between updates (the layout stays put) and a new data object is handed over only when the
 * set of nodes or links, or a node's flag, changes.
 */
import type { AirLink, AirNode, ModelSnapshot } from "@/lib/airspace/model";
import type { AttackType } from "@/lib/contracts/types";

export interface GraphNode {
  id: string;
  role: AirNode["role"];
  droneId: number | null;
  endpoint: string | null;
  flagged: boolean;
  attackTypes: AttackType[];
  /** Messages per second through this node (sum of its links). */
  rate: number;
  /** Set by the force layout. */
  x?: number;
  y?: number;
  z?: number;
}

export interface GraphLink {
  id: string;
  /** Node IDs (the layout replaces `source`/`target` with node objects; these stay strings). */
  from: string;
  to: string;
  source: string | GraphNode;
  target: string | GraphNode;
  rate: number;
  flagged: boolean;
}

export interface GraphData {
  nodes: GraphNode[];
  links: GraphLink[];
}

export class GraphState {
  private nodes = new Map<string, GraphNode>();
  private links = new Map<string, GraphLink>();
  private data: GraphData = { nodes: [], links: [] };
  private shape = "";

  /** Updates the kept objects from a snapshot; returns the same data object unless the graph's shape changed. */
  sync(snap: Pick<ModelSnapshot, "nodes" | "links"> | null): GraphData {
    if (!snap) return this.data;
    const rate = new Map<string, number>();
    for (const l of snap.links) {
      rate.set(l.from, (rate.get(l.from) ?? 0) + l.rate);
      rate.set(l.to, (rate.get(l.to) ?? 0) + l.rate);
    }
    for (const n of snap.nodes) this.upsertNode(n, rate.get(n.key) ?? 0);
    for (const l of snap.links) this.upsertLink(l);
    const nodeKeys = new Set(snap.nodes.map((n) => n.key));
    const linkKeys = new Set(snap.links.map((l) => l.key));
    for (const k of this.nodes.keys()) if (!nodeKeys.has(k)) this.nodes.delete(k);
    for (const k of this.links.keys()) if (!linkKeys.has(k)) this.links.delete(k);

    const shape = [
      ...[...this.nodes.values()].map((n) => `${n.id}:${n.role}:${n.flagged ? 1 : 0}`),
      ...[...this.links.values()].map((l) => `${l.id}:${l.flagged ? 1 : 0}`),
    ]
      .sort()
      .join("|");
    if (shape !== this.shape) {
      this.shape = shape;
      this.data = { nodes: [...this.nodes.values()], links: [...this.links.values()] };
    }
    return this.data;
  }

  private upsertNode(n: AirNode, rate: number) {
    const g = this.nodes.get(n.key);
    if (g) {
      g.role = n.role;
      g.flagged = n.flagged;
      g.attackTypes = n.attackTypes;
      g.rate = rate;
      return;
    }
    this.nodes.set(n.key, {
      id: n.key,
      role: n.role,
      droneId: n.droneId,
      endpoint: n.endpoint,
      flagged: n.flagged,
      attackTypes: n.attackTypes,
      rate,
    });
  }

  private upsertLink(l: AirLink) {
    const g = this.links.get(l.key);
    if (g) {
      g.rate = l.rate;
      g.flagged = l.flagged;
      return;
    }
    this.links.set(l.key, {
      id: l.key,
      from: l.from,
      to: l.to,
      source: l.from,
      target: l.to,
      rate: l.rate,
      flagged: l.flagged,
    });
  }
}

/** Deterministic 2D layout (the fallback view): GCS left, drones in a column, other senders right. */
export function layout2d(
  nodes: readonly GraphNode[],
  width: number,
  height: number,
): Map<string, { x: number; y: number }> {
  const out = new Map<string, { x: number; y: number }>();
  const pad = 48;
  const column = (list: readonly GraphNode[], x: number) =>
    list.forEach((n, i) =>
      out.set(n.id, { x, y: pad + ((i + 0.5) * (height - 2 * pad)) / Math.max(1, list.length) }),
    );
  const byId = (a: GraphNode, b: GraphNode) => (a.id < b.id ? -1 : 1);
  column(
    nodes.filter((n) => n.role === "gcs"),
    pad + 40,
  );
  column(
    nodes.filter((n) => n.role === "drone").sort((a, b) => (a.droneId ?? 0) - (b.droneId ?? 0)),
    width / 2,
  );
  // Sender captions are long ("⚠ Attacker 127.0.0.1:14999/42"): keep their centre well inside the edge.
  column(nodes.filter((n) => n.role === "sender").sort(byId), width - Math.min(150, width * 0.22));
  return out;
}
