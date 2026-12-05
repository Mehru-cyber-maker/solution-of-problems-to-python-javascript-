/**
 * The mock feed's timeline: the recorded normal flight, looped, plus the scripted attack episodes with their
 * alerts and agent steps. Everything is derived from the start time, so the same start always yields the same
 * frames (tests rely on this). Times are epoch milliseconds; message IDs are Redis-style stream IDs built from
 * them, so they increase like the real `mav:messages` IDs.
 */
import type { AgentStep, Alert, FlightFile, MavMessage, MessageEnvelope } from "../types";
import { seededUuid } from "./random";
import { CYCLE_MS, EPISODES, STEP_INTERVAL_MS, stepPlan, type Episode } from "./script";

type CycleEvent =
  | { offset: number; kind: "flight"; index: number; loop: number }
  | { offset: number; kind: "attack"; episode: number; frame: number }
  | { offset: number; kind: "alert"; episode: number; status: Alert["status"] }
  | { offset: number; kind: "step"; episode: number; step: number };

/** One run of a scripted episode: episode `index` of cycle `cycle`. */
export interface EpisodeRef {
  cycle: number;
  index: number;
}

export type TimelineEvent =
  | { at: number; kind: "message"; message: MessageEnvelope; episode?: EpisodeRef }
  | { at: number; kind: "alert"; alert: Alert; episode: EpisodeRef }
  | { at: number; kind: "step"; step: AgentStep; episode: EpisodeRef };

/**
 * What the mock "backend" has changed (ADR-0013): blocks the sensor enforces and alert statuses set by people.
 * Applied the same way to the live feed and to history queries, so both always agree.
 */
export interface TimelinePolicy {
  /** True when the sensor drops frames from this sender at `atMs` (an active block). */
  blocked(ip: string, port: number, sysId: number, atMs: number): boolean;
  /** The status a person set for this alert, and when; later scripted updates keep that status. */
  override(alertId: string): { status: Alert["status"]; at: number } | undefined;
}

/** IDs of everything one episode run produces (seeded, so the same run always has the same IDs). */
export interface EpisodeIds {
  alertId: string;
  runId: string;
  approvalId: string;
  reportId: string;
}

export function episodeIds(cycle: number, index: number): EpisodeIds {
  const seed = cycle * 1009 + index * 31;
  return {
    alertId: seededUuid(seed + 1),
    runId: seededUuid(seed + 2),
    approvalId: seededUuid(seed + 3),
    reportId: seededUuid(seed + 4),
  };
}

export interface TimelineSlice {
  messages: MessageEnvelope[];
  alerts: Alert[];
  agent_steps: AgentStep[];
}

const FIRST_STEP_DELAY_MS = 200;

export class MockTimeline {
  private readonly plan: CycleEvent[];
  /** Same-millisecond counter per event, for unique stream IDs (`<ms>-<n>`). */
  private readonly idSuffix: number[];
  private readonly loopsPerCycle: number;
  private readonly senderCounts = new Map<number, number>();
  private readonly cache = new Map<number, TimelineEvent[]>();

  constructor(
    private readonly flight: FlightFile,
    readonly startMs: number,
    private readonly episodes: readonly Episode[] = EPISODES,
  ) {
    this.loopsPerCycle = Math.ceil(CYCLE_MS / flight.period_ms);
    for (const { msg } of flight.messages) {
      this.senderCounts.set(msg.sys_id, (this.senderCounts.get(msg.sys_id) ?? 0) + 1);
    }
    const events: CycleEvent[] = [];
    for (let loop = 0; loop < this.loopsPerCycle; loop++) {
      flight.messages.forEach((m, index) => {
        const offset = loop * flight.period_ms + m.dt_ms;
        if (offset < CYCLE_MS) events.push({ offset, kind: "flight", index, loop });
      });
    }
    episodes.forEach((ep, e) => {
      ep.frames.forEach((_, frame) => {
        events.push({
          offset: ep.startMs + frame * ep.intervalMs,
          kind: "attack",
          episode: e,
          frame,
        });
      });
      const alertAt = ep.startMs + ep.alertAfterMs;
      events.push({ offset: alertAt, kind: "alert", episode: e, status: "open" });
      const plan = stepPlan(ep.decision);
      plan.forEach((p, step) => {
        const at = alertAt + FIRST_STEP_DELAY_MS + step * STEP_INTERVAL_MS;
        events.push({ offset: at, kind: "step", episode: e, step });
        if (step === 0)
          events.push({ offset: at, kind: "alert", episode: e, status: "investigating" });
        if (p.kind === "approval_request") {
          events.push({ offset: at, kind: "alert", episode: e, status: "awaiting_approval" });
        }
        if (p.kind === "final" && ep.decision === "monitor") {
          events.push({ offset: at, kind: "alert", episode: e, status: "open" });
        }
      });
    });
    const order = { flight: 0, attack: 0, alert: 1, step: 2 } as const;
    events.sort((a, b) => a.offset - b.offset || order[a.kind] - order[b.kind]);
    this.plan = events;
    this.idSuffix = [];
    let prev = -1;
    let n = 0;
    for (const ev of events) {
      n = ev.offset === prev ? n + 1 : 0;
      prev = ev.offset;
      this.idSuffix.push(n);
    }
  }

  /** Everything that happened in the half-open interval (fromMs, toMs]. */
  between(fromMs: number, toMs: number, policy?: TimelinePolicy): TimelineSlice {
    const out: TimelineSlice = { messages: [], alerts: [], agent_steps: [] };
    for (const ev of this.events(fromMs, toMs, policy)) {
      if (ev.kind === "message") out.messages.push(ev.message);
      else if (ev.kind === "alert") out.alerts.push(ev.alert);
      else out.agent_steps.push(ev.step);
    }
    return out;
  }

  /**
   * Events in (fromMs, toMs], in order, with the policy applied: frames from a blocked sender are dropped (the
   * sensor drops them before publishing), an episode whose attacker was already blocked when it started raises
   * no alert and starts no investigation, and alert updates after a person's decision keep that decision.
   * `episodesOnly` skips the normal flight (for queries about alerts and runs).
   */
  events(
    fromMs: number,
    toMs: number,
    policy?: TimelinePolicy,
    episodesOnly = false,
  ): TimelineEvent[] {
    const out: TimelineEvent[] = [];
    if (toMs <= fromMs) return out;
    const first = Math.max(0, Math.floor((fromMs - this.startMs) / CYCLE_MS));
    const last = Math.floor((toMs - this.startMs) / CYCLE_MS);
    for (let c = first; c <= last; c++) {
      const silenced = this.episodes.map((ep) =>
        policy
          ? policy.blocked(
              ep.attacker.ip,
              ep.attacker.port,
              ep.attacker.sysId,
              this.startMs + c * CYCLE_MS + ep.startMs,
            )
          : false,
      );
      for (const ev of this.cycle(c)) {
        if (ev.at <= fromMs || ev.at > toMs) continue;
        if (episodesOnly && ev.episode === undefined) continue;
        if (ev.kind === "message") {
          const m = ev.message.msg;
          if (policy?.blocked(m.src_ip, m.src_port, m.sys_id, ev.at)) continue;
          out.push(ev);
          continue;
        }
        if (silenced[ev.episode.index]) continue;
        if (ev.kind === "alert" && policy) {
          const o = policy.override(ev.alert.alert_id);
          if (o && ev.at >= o.at) {
            out.push({ ...ev, alert: { ...ev.alert, status: o.status } });
            continue;
          }
        }
        out.push(ev);
      }
    }
    return out;
  }

  /** Cycle index of a time (episode runs are numbered by it). */
  cycleOf(atMs: number): number {
    return Math.floor((atMs - this.startMs) / CYCLE_MS);
  }

  private cycle(c: number): TimelineEvent[] {
    const hit = this.cache.get(c);
    if (hit) return hit;
    const built = this.materialize(c);
    this.cache.set(c, built);
    for (const key of this.cache.keys()) if (key < c - 1) this.cache.delete(key);
    return built;
  }

  private materialize(c: number): TimelineEvent[] {
    const base = this.startMs + c * CYCLE_MS;
    const idOf = (i: number) => `${base + (this.plan[i]?.offset ?? 0)}-${this.idSuffix[i] ?? 0}`;
    const attackIds = this.episodes.map(() => [] as string[]);
    const ids = this.episodes.map((_, e) => episodeIds(c, e));
    // Evidence is fixed when the alert is first raised: later status updates cite the same frames.
    const evidenceOf: (string[] | undefined)[] = this.episodes.map(() => undefined);
    const evidence = (e: number, count: number) =>
      (evidenceOf[e] ??= (attackIds[e] ?? []).slice(0, count));
    const out: TimelineEvent[] = [];

    this.plan.forEach((ev, i) => {
      const at = base + ev.offset;
      const ts = at / 1000;
      if (ev.kind === "flight") {
        const tpl = this.flight.messages[ev.index];
        if (!tpl) return;
        const loops = c * this.loopsPerCycle + ev.loop;
        const seq = (tpl.msg.seq + loops * (this.senderCounts.get(tpl.msg.sys_id) ?? 0)) % 256;
        const msg: MavMessage = { ...tpl.msg, ts, seq };
        out.push({ at, kind: "message", message: { id: idOf(i), msg } });
      } else if (ev.kind === "attack") {
        const ep = this.episodes[ev.episode];
        const tpl = ep?.frames[ev.frame];
        if (!ep || !tpl) return;
        const id = idOf(i);
        attackIds[ev.episode]?.push(id);
        const msg: MavMessage = {
          schema_version: 1,
          ts,
          drone_id: ep.droneId,
          src_ip: ep.attacker.ip,
          src_port: ep.attacker.port,
          sys_id: ep.attacker.sysId,
          comp_id: ep.attacker.compId,
          // A replay re-sends old frames, so its sequence number stands still; the others count up.
          seq: ep.attackType === "replay" ? 117 : (ev.frame + c * 7) % 256,
          signed: false,
          ...tpl,
        };
        out.push({
          at,
          kind: "message",
          message: { id, msg },
          episode: { cycle: c, index: ev.episode },
        });
      } else if (ev.kind === "alert") {
        const ep = this.episodes[ev.episode];
        if (!ep) return;
        const [first, ...rest] = evidence(ev.episode, ep.evidenceCount);
        if (first === undefined) return;
        const alert: Alert = {
          schema_version: 1,
          alert_id: ids[ev.episode]?.alertId ?? "",
          ts: (base + ep.startMs + ep.alertAfterMs) / 1000,
          drone_id: ep.droneId,
          attack_type: ep.attackType,
          score: ep.score,
          evidence_msg_ids: [first, ...rest],
          shap_top_features: ep.shap,
          model_version: ep.modelVersion,
          affected_components: ep.components,
          status: ev.status,
        };
        out.push({ at, kind: "alert", alert, episode: { cycle: c, index: ev.episode } });
      } else {
        const ep = this.episodes[ev.episode];
        if (!ep) return;
        const step = this.step(ep, ev.step, {
          ts,
          ids: ids[ev.episode] ?? episodeIds(c, ev.episode),
          stepId: seededUuid(c * 1009 + ev.episode * 31 + 100 + ev.step),
          evidence: evidence(ev.episode, ep.evidenceCount),
          framesSoFar: (attackIds[ev.episode] ?? []).length,
        });
        out.push({ at, kind: "step", step, episode: { cycle: c, index: ev.episode } });
      }
    });
    return out;
  }

  private step(
    ep: Episode,
    index: number,
    ctx: {
      ts: number;
      ids: EpisodeIds;
      stepId: string;
      evidence: string[];
      framesSoFar: number;
    },
  ): AgentStep {
    const plan = stepPlan(ep.decision);
    const p = plan[index] ?? { kind: "final" as const, node: "end" };
    const sender = `${ep.attacker.ip}:${ep.attacker.port}`;
    const cites = ctx.evidence.map((id) => `msg:${id}`);
    const rate = Math.round(1000 / ep.intervalMs);
    const toolCalls = [
      {
        tool: "get_recent_packets",
        args: { src_ip: ep.attacker.ip, src_port: ep.attacker.port, window_s: 10 },
      },
      { tool: "get_traffic_stats", args: { drone_id: ep.droneId, window_s: 30 } },
    ];
    let summary: string;
    let data: Record<string, unknown>;
    switch (p.kind) {
      case "thought":
        summary = `Investigating the ${ep.attackType} alert on drone ${ep.droneId} (score ${ep.score.toFixed(2)}).`;
        data = { alert_id: ctx.ids.alertId };
        break;
      case "tool_call": {
        const call = index < 3 ? toolCalls[0] : toolCalls[1];
        summary = `Calling ${call?.tool ?? "tool"}.`;
        data = { ...call };
        break;
      }
      case "tool_result":
        summary =
          index < 3
            ? `${ctx.framesSoFar} frames from ${sender} (sys_id ${ep.attacker.sysId}); first: ${cites[0] ?? "none"}.`
            : `Drone ${ep.droneId}: the sender ${sender} adds about ${rate} frames/s.`;
        data =
          index < 3
            ? { count: ctx.framesSoFar, msg_ids: ctx.evidence }
            : { drone_id: ep.droneId, attacker_rate_hz: rate };
        break;
      case "analysis":
        summary = `${ep.analysis} Evidence: ${cites.join(", ")}.`;
        data = { evidence: cites };
        break;
      case "decision":
        summary = `Decision: ${ep.decision}`;
        data = { decision: ep.decision, confidence: ep.score, evidence: cites };
        break;
      case "approval_request":
        summary = `Requested admin approval to block ${sender} (sys_id ${ep.attacker.sysId}); it expires in 15 min.`;
        data = {
          action: "block_sender",
          approval_id: ctx.ids.approvalId,
          target: { src_ip: ep.attacker.ip, src_port: ep.attacker.port, sys_id: ep.attacker.sysId },
        };
        break;
      case "report":
        summary = `Report: ${ep.attackType} against drone ${ep.droneId}; recommended action ${ep.decision}.`;
        data = { citations: cites, checker: "passed", report_id: ctx.ids.reportId };
        break;
      default:
        summary = "Investigation finished.";
        data = {};
    }
    return {
      schema_version: 1,
      step_id: ctx.stepId,
      run_id: ctx.ids.runId,
      seq: index,
      ts: ctx.ts,
      mode: "investigation",
      node: p.node,
      kind: p.kind,
      summary,
      data: { ...data, mock: true },
    };
  }
}
