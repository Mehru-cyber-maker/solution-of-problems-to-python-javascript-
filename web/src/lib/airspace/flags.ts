/**
 * Which packets the airspace paints as malicious (ADR-0012). The `/ws/live` contract carries no verdict per
 * message, so the browser derives one from the alerts it receives:
 *
 * - a message an alert cites as evidence (`evidence_msg_ids`) is malicious;
 * - every message from the sender (src_ip, src_port, sys_id) of an evidence packet is malicious while that
 *   alert is not resolved or dismissed. This is the same match a `block_sender` approval would use, taken
 *   from the evidence packets and never from text.
 *
 * Alerts arrive after the packets they cite, so the first packets of an attack turn red when the alert lands
 * (the particle engine recolours packets already in flight).
 */
import type { AttackType } from "@/lib/contracts/types";
import type { Alert, MavMessage } from "@/lib/data/types";

/** The sender endpoint a block would match: `ip:port/sys_id`. */
export type SenderKey = string;

export function senderKey(msg: Pick<MavMessage, "src_ip" | "src_port" | "sys_id">): SenderKey {
  return `${msg.src_ip}:${msg.src_port}/${msg.sys_id}`;
}

/** How many message IDs are remembered for resolving evidence to a sender (about 10 s at 5,000 msg/s). */
export const ID_MEMORY = 50_000;
/** Alerts kept; older ones are forgotten (the feed only shows the last few thousand messages anyway). */
export const ALERT_MEMORY = 500;

interface AlertEntry {
  attackType: AttackType;
  droneId: number;
  active: boolean;
  senders: SenderKey[];
  evidence: string[];
}

export interface FlagSnapshot {
  /** Senders cited by an alert that is still open, investigating or awaiting approval. */
  senders: SenderKey[];
  /** Attack types per flagged sender (for labels). */
  attackTypes: Record<SenderKey, AttackType[]>;
  /** Every evidence message ID of the remembered alerts. */
  evidence: string[];
  /** Increments whenever the flags change. */
  version: number;
}

const INACTIVE: ReadonlySet<Alert["status"]> = new Set(["resolved", "dismissed"]);

export class Flags {
  private readonly idSender = new Map<string, SenderKey>();
  private readonly alerts = new Map<string, AlertEntry>();
  private flaggedSenders = new Map<SenderKey, AttackType[]>();
  private evidence = new Set<string>();
  private version = 0;

  /** Remembers which sender sent a message, so a later alert can name the sender of its evidence. */
  note(id: string, sender: SenderKey): void {
    this.idSender.set(id, sender);
    if (this.idSender.size > ID_MEMORY) {
      const oldest = this.idSender.keys().next();
      if (!oldest.done) this.idSender.delete(oldest.value);
    }
  }

  /** Applies an alert (new or a status update). Returns true when the flags changed. */
  apply(alert: Alert): boolean {
    const known = this.alerts.get(alert.alert_id);
    const active = !INACTIVE.has(alert.status);
    if (known) {
      // Evidence is fixed when an alert is raised; later entries only change its status.
      if (known.active === active) return false;
      known.active = active;
    } else {
      const senders = new Set<SenderKey>();
      for (const id of alert.evidence_msg_ids) {
        const s = this.idSender.get(id);
        if (s !== undefined) senders.add(s);
      }
      this.alerts.set(alert.alert_id, {
        attackType: alert.attack_type,
        droneId: alert.drone_id,
        active,
        senders: [...senders],
        evidence: [...alert.evidence_msg_ids],
      });
      if (this.alerts.size > ALERT_MEMORY) {
        const oldest = this.alerts.keys().next();
        if (!oldest.done) this.alerts.delete(oldest.value);
      }
    }
    this.rebuild();
    return true;
  }

  isMalicious(id: string, sender: SenderKey): boolean {
    return this.evidence.has(id) || this.flaggedSenders.has(sender);
  }

  isFlaggedSender(sender: SenderKey): boolean {
    return this.flaggedSenders.has(sender);
  }

  attackTypesOf(sender: SenderKey): AttackType[] {
    return this.flaggedSenders.get(sender) ?? [];
  }

  snapshot(): FlagSnapshot {
    return {
      senders: [...this.flaggedSenders.keys()],
      attackTypes: Object.fromEntries(this.flaggedSenders),
      evidence: [...this.evidence],
      version: this.version,
    };
  }

  private rebuild(): void {
    const senders = new Map<SenderKey, AttackType[]>();
    const evidence = new Set<string>();
    for (const a of this.alerts.values()) {
      for (const id of a.evidence) evidence.add(id);
      if (!a.active) continue;
      for (const s of a.senders) {
        const types = senders.get(s) ?? [];
        if (!types.includes(a.attackType)) types.push(a.attackType);
        senders.set(s, types);
      }
    }
    this.flaggedSenders = senders;
    this.evidence = evidence;
    this.version += 1;
  }
}

/** The same rule on the main thread, from a snapshot (the feed's "malicious only" filter, the inspector). */
export function snapshotClassifier(snap: Pick<FlagSnapshot, "senders" | "evidence">) {
  const senders = new Set(snap.senders);
  const evidence = new Set(snap.evidence);
  return (id: string, msg: Pick<MavMessage, "src_ip" | "src_port" | "sys_id">) =>
    evidence.has(id) || senders.has(senderKey(msg));
}
