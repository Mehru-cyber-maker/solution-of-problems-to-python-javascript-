import type { GraphNode } from "@/lib/graph/graph";

import { ATTACK_LABEL } from "../ui/labels";

/** Caption for a graph node; flagged senders carry the ⚠ sign so colour is not the only signal. */
export function graphCaption(n: GraphNode): string {
  if (n.role === "gcs") return "Ground station";
  if (n.role === "drone") return `Drone ${n.droneId ?? "?"}`;
  return n.flagged ? `⚠ Attacker ${n.endpoint ?? ""}` : `Sender ${n.endpoint ?? ""}`;
}

export function roleLabel(n: GraphNode): string {
  if (n.role === "gcs") return "Ground station";
  if (n.role === "drone") return "Drone";
  return n.flagged ? "Flagged sender" : "Unknown sender";
}

export const attackList = (n: GraphNode) =>
  n.attackTypes.map((t) => ATTACK_LABEL[t].toLowerCase()).join(", ");
