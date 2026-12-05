import type { AirNode } from "@/lib/airspace/model";

import { ATTACK_LABEL } from "../ui/labels";

/** Short caption for a node in the scene and the node list. */
export function nodeCaption(n: AirNode): string {
  if (n.role === "gcs") return "Ground station";
  if (n.role === "drone") return n.hasFix ? `Drone ${n.droneId}` : `Drone ${n.droneId} (no fix)`;
  const sender = n.endpoint ?? "unknown";
  if (n.flagged) {
    const types = n.attackTypes.map((t) => ATTACK_LABEL[t].toLowerCase()).join(", ");
    return `Attacker ${sender} · ${types}`;
  }
  return `Unknown sender ${sender}`;
}

/** Shorter caption for labels inside the scene (the node list and inspector carry the full endpoint). */
export function sceneCaption(n: AirNode): string {
  if (n.role !== "sender") return nodeCaption(n);
  if (!n.flagged) return "Unknown sender";
  return `Attacker · ${n.attackTypes.map((t) => ATTACK_LABEL[t].toLowerCase()).join(", ")}`;
}

export const utcTime = (ts: number) => new Date(ts * 1000).toISOString().slice(11, 23);
