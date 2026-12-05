/**
 * The in-browser mock backend (ADR-0013, decision 1). It answers the same questions as the FastAPI backend
 * with the same types (`SentinelApi`), from the same timeline the mock feed replays, so the whole
 * alert → investigation → approval → block → report flow works without a server:
 *
 * - history: alerts, agent runs and steps, approvals and reports from every scripted attack since the epoch
 *   (five minutes before sign-in), and every message for the forensics replay;
 * - state: alert status changes, block requests, approvals and rejections, blocks with renew and unblock, chat;
 * - the same rules as the backend (backend/app/approvals.py): admin-only decisions, a mandatory reason, the
 *   four-eyes rule, no block of a drone or GCS endpoint, approvals expiring after 15 min and blocks after 1 h,
 *   and a block target taken from the alert's evidence packets, never from text;
 * - effects through the feed: a block makes the feed drop the sender's frames (as the sensor does), and status
 *   changes and chat steps arrive on the live feed like the backend's would.
 *
 * Nothing here talks to a network. Chat answers are built from the data by code, not by a language model, and
 * say so.
 */
import {
  COMPONENTS,
  DOCS_EVALUATION,
  componentMetrics,
  componentShap,
  demoScenarios,
  getComponent,
  liveRisk,
} from "@/lib/anatomy/model";
import type { SessionUser } from "@/lib/auth/types";
import {
  ApiError,
  DEFAULT_LIMIT,
  MAX_LIMIT,
  reasonProblem,
  type AgentRunOut,
  type AlertOut,
  type AlertQuery,
  type ApprovalDecisionOut,
  type ApprovalOut,
  type ApprovalRequestOut,
  type BlockActionOut,
  type BlockOut,
  type ChatOut,
  type ComponentDetail,
  type ComponentOut,
  type ComponentShap,
  type DemoRunOut,
  type DemoScenarioOut,
  type MessageQuery,
  type Page,
  type PcapOut,
  type PcapUrl,
  type ReportOut,
  type ReportSummary,
  type SenderTarget,
  type SentinelApi,
  type SettableStatus,
  type TrafficStats,
  type WsMessage,
} from "@/lib/api/sentinel";

import type { AgentStep, Alert, FlightFile } from "../types";
import { EMPTY_OVERLAY, type MockLink, type MockOverlay, overlayPolicy } from "./overlay";
import { defaultTitle, renderReport, reportStats } from "./report";
import { CYCLE_MS, EPISODES, type Episode } from "./script";
import { MockTimeline, episodeIds, type EpisodeIds, type TimelinePolicy } from "./timeline";

/** History before sign-in, in whole cycles so the attacks keep their place in the live cycle. */
export const HISTORY_CYCLES = 5;
export const HISTORY_MS = HISTORY_CYCLES * CYCLE_MS;
export const APPROVAL_TTL_MS = 15 * 60_000;
export const BLOCK_TTL_MS = 60 * 60_000;
/** Traffic window the report's statistics cover (the backend's REPORT_STATS_S). */
const REPORT_STATS_S = 30;
const CHAT_STEP_MS = 300;
const QUESTION_MAX = 2_000;
const CLOSED: readonly Alert["status"][] = ["resolved", "dismissed"];
/** Same as the backend's RECENT_ALERTS (backend/app/api/components.py). */
const RECENT_ALERTS = 10;
/**
 * How long a mock demo run reports "running". The mock sends no traffic: it records the run (admin only, reason
 * required) so the page's flow can be shown, while the scripted feed keeps replaying its own attacks.
 */
export const MOCK_DEMO_MS = 15_000;

export interface MockSession {
  /** Start of the shared timeline (epoch ms); the feed uses the same value. */
  epochMs: number;
  link: MockLink;
  user: SessionUser;
}

interface EpisodeRun {
  key: string;
  episode: Episode;
  ids: EpisodeIds;
  alert: Alert | null;
  receivedAt: number;
  updatedAt: number;
  updates: number;
  steps: AgentStep[];
  attack: WsMessage[];
  startedAt: number | null;
  finishedAt: number | null;
  decision: Episode["decision"] | null;
  reportId: string | null;
}

interface ChatRun {
  run: AgentRunOut;
  steps: AgentStep[];
}

type Clock = () => number;
type Schedule = (fn: () => void, ms: number) => void;

const page = <T>(items: T[], limit: number, key: (t: T) => string, cursor?: string): Page<T> => {
  if (limit < 1 || limit > MAX_LIMIT)
    throw new ApiError(422, `limit must be between 1 and ${MAX_LIMIT}`);
  let start = 0;
  if (cursor !== undefined) {
    const i = items.findIndex((t) => key(t) === cursor);
    if (i < 0) throw new ApiError(400, "invalid cursor");
    start = i + 1;
  }
  const kept = items.slice(start, start + limit);
  const more = start + limit < items.length;
  const last = kept[kept.length - 1];
  return { items: kept, next_cursor: more && last ? key(last) : null };
};

/** Stream IDs ("<ms>-<n>") in stream order. */
export function compareStreamIds(a: string, b: string): number {
  const [am = 0, an = 0] = a.split("-").map(Number);
  const [bm = 0, bn = 0] = b.split("-").map(Number);
  return am - bm || an - bn;
}

const uuid = () => globalThis.crypto.randomUUID();

export class MockServer implements SentinelApi {
  readonly kind = "mock" as const;
  private session: MockSession | null = null;
  private timeline: MockTimeline | null = null;
  private loading: Promise<void> | null = null;
  private known = new Set<string>();
  private generation = 0;

  private runs = new Map<string, EpisodeRun>();
  private byAlert = new Map<string, EpisodeRun>();
  private byRun = new Map<string, EpisodeRun>();
  private scannedTo = 0;
  private approvals = new Map<string, ApprovalOut>();
  private demoRun: DemoRunOut | null = null;
  private blocks = new Map<string, BlockOut>();
  private reports = new Map<string, ReportOut>();
  private chats = new Map<string, ChatRun>();
  private overlay: MockOverlay = EMPTY_OVERLAY;
  private policy: TimelinePolicy = overlayPolicy(EMPTY_OVERLAY);

  constructor(
    private readonly loadFlight: () => Promise<FlightFile>,
    private readonly clock: Clock = () => Date.now(),
    private readonly schedule: Schedule = (fn, ms) => void globalThis.setTimeout(fn, ms),
    private readonly episodes: readonly Episode[] = EPISODES,
  ) {}

  /** Starts a session (after sign-in): fresh state on the timeline that starts at `epochMs`. */
  attach(session: MockSession): void {
    this.detach();
    const generation = this.generation;
    this.session = session;
    this.scannedTo = session.epochMs;
    this.loading = this.loadFlight().then((flight) => {
      if (generation !== this.generation) return;
      this.timeline = new MockTimeline(flight, session.epochMs, this.episodes);
      this.known = new Set(flight.messages.map((m) => `${m.msg.src_ip}:${m.msg.src_port}`));
    });
  }

  /** Ends the session (sign-out): forgets everything. */
  detach(): void {
    this.generation++;
    this.session = null;
    this.timeline = null;
    this.loading = null;
    this.runs.clear();
    this.byAlert.clear();
    this.byRun.clear();
    this.approvals.clear();
    this.blocks.clear();
    this.reports.clear();
    this.chats.clear();
    this.demoRun = null;
    this.setOverlay(EMPTY_OVERLAY);
  }

  // ── alerts ────────────────────────────────────────────────────────────────────────────────────
  async listAlerts(q: AlertQuery = {}): Promise<Page<AlertOut>> {
    await this.sync();
    const items = [...this.runs.values()]
      .flatMap((r) => (r.alert ? [this.alertOut(r)] : []))
      .filter(
        (a) =>
          (q.status === undefined || a.status === q.status) &&
          (q.attack_type === undefined || a.attack_type === q.attack_type) &&
          (q.drone_id === undefined || a.drone_id === q.drone_id) &&
          (q.min_score === undefined || a.score >= q.min_score) &&
          (q.since === undefined || a.ts >= q.since) &&
          (q.until === undefined || a.ts < q.until),
      )
      .sort((a, b) => b.ts - a.ts || (a.alert_id < b.alert_id ? 1 : -1));
    return page(items, q.limit ?? DEFAULT_LIMIT, (a) => a.alert_id, q.cursor);
  }

  async getAlert(alertId: string): Promise<AlertOut> {
    await this.sync();
    return this.alertOut(this.runOf(alertId));
  }

  async alertEvidence(alertId: string): Promise<WsMessage[]> {
    await this.sync();
    return this.evidenceOf(this.runOf(alertId));
  }

  async setAlertStatus(alertId: string, status: SettableStatus, reason: string): Promise<AlertOut> {
    this.requireReason(reason);
    await this.sync();
    const run = this.runOf(alertId);
    if (run.alert?.status === "awaiting_approval")
      throw new ApiError(
        409,
        "alert is awaiting an approval decision; decide the approval instead",
      );
    this.setStatus(run, status);
    return this.alertOut(run);
  }

  // ── agent ─────────────────────────────────────────────────────────────────────────────────────
  async listRuns(
    q: {
      alert_id?: string;
      mode?: "investigation" | "chat";
      conversation_id?: string;
      limit?: number;
    } = {},
  ): Promise<Page<AgentRunOut>> {
    await this.sync();
    const investigations = [...this.runs.values()].flatMap((r) =>
      r.startedAt === null ? [] : [this.runOut(r)],
    );
    const chats = [...this.chats.values()].map((c) => c.run);
    const items = [...investigations, ...chats]
      .filter(
        (r) =>
          (q.alert_id === undefined || r.alert_id === q.alert_id) &&
          (q.mode === undefined || r.mode === q.mode) &&
          (q.conversation_id === undefined || r.conversation_id === q.conversation_id),
      )
      .sort((a, b) => b.started_at - a.started_at);
    return page(items, q.limit ?? DEFAULT_LIMIT, (r) => r.run_id);
  }

  async runSteps(runId: string): Promise<AgentStep[]> {
    await this.sync();
    const chat = this.chats.get(runId);
    if (chat) return chat.steps.filter((s) => s.ts * 1000 <= this.clock());
    const run = this.byRun.get(runId);
    if (!run) throw new ApiError(404, "run not found");
    return [...run.steps];
  }

  async chat(body: {
    question: string;
    alert_id?: string | null;
    conversation_id?: string | null;
  }): Promise<ChatOut> {
    const question = body.question.trim();
    if (question.length < 1 || question.length > QUESTION_MAX)
      throw new ApiError(422, `the question must be 1 to ${QUESTION_MAX} characters`);
    await this.sync();
    const session = this.requireSession();
    const run = body.alert_id ? this.runOf(body.alert_id) : null;
    const runId = uuid();
    const conversationId = body.conversation_id ?? runId;
    const t0 = this.clock();
    const answer = this.answer(run, t0);
    const steps = this.chatSteps(runId, question, run, answer, t0);
    const out: AgentRunOut = {
      run_id: runId,
      mode: "chat",
      trigger: "chat",
      status: "running",
      alert_id: run?.ids.alertId ?? null,
      conversation_id: conversationId,
      requested_by: `user:${session.user.id}`,
      started_at: t0 / 1000,
      finished_at: null,
      decision: null,
      report_id: null,
      degraded_reason: null,
      model: "mock",
      provider: "mock",
      prompt_version: "mock",
      llm_calls: 0,
      tool_calls: 2,
      input_tokens: 0,
      output_tokens: 0,
      cache_read_tokens: 0,
      cache_write_tokens: 0,
      cost_usd: null,
      checker: { ok: true, citations: answer.citations },
    };
    this.chats.set(runId, { run: out, steps });
    const generation = this.generation;
    // The steps arrive on the live feed one by one, as the backend's would.
    await new Promise<void>((resolve) => {
      steps.forEach((step, i) => {
        this.schedule(() => {
          if (generation !== this.generation) return resolve();
          this.session?.link.inject({ alerts: [], agent_steps: [step] });
          if (i === steps.length - 1) {
            out.status = "completed";
            out.finished_at = step.ts;
            resolve();
          }
        }, i * CHAT_STEP_MS);
      });
    });
    return {
      answer: answer.text,
      run_id: runId,
      conversation_id: conversationId,
      status: "completed",
      degraded_reason: null,
      duration_s: ((steps.length - 1) * CHAT_STEP_MS) / 1000,
      checker: { ok: true, citations: answer.citations },
      usage: { input_tokens: 0, output_tokens: 0, mock: true },
    };
  }

  // ── approvals and blocks ──────────────────────────────────────────────────────────────────────
  async listApprovals(
    q: { status?: ApprovalOut["status"]; alert_id?: string; limit?: number } = {},
  ): Promise<Page<ApprovalOut>> {
    await this.sync();
    const items = [...this.approvals.values()]
      .filter(
        (a) =>
          (q.status === undefined || a.status === q.status) &&
          (q.alert_id === undefined || a.alert_id === q.alert_id),
      )
      .sort((a, b) => b.created_at - a.created_at);
    return page(items, q.limit ?? DEFAULT_LIMIT, (a) => a.id);
  }

  async requestApproval(alertId: string, reason: string): Promise<ApprovalRequestOut> {
    this.requireReason(reason);
    await this.sync();
    const session = this.requireSession();
    const run = this.runOf(alertId);
    const alert = run.alert;
    if (!alert || CLOSED.includes(alert.status))
      throw new ApiError(409, `alert is ${alert?.status ?? "unknown"}; nothing to block`);
    const evidence = this.evidenceOf(run);
    if (evidence.length === 0)
      throw new ApiError(409, "none of the alert's evidence messages are stored");
    const suspects = evidence.filter((e) => !this.isKnown(e.msg.src_ip, e.msg.src_port));
    if (suspects.length === 0)
      throw new ApiError(
        409,
        "every evidence message comes from a configured drone or GCS endpoint; blocking it would cut a legitimate link",
      );
    const target = mostCited(suspects);
    const targetEvidence = suspects.filter((e) => sameSender(e.msg, target)).map((e) => e.id);
    const now = this.clock();
    const existing = [...this.approvals.values()].find(
      (a) =>
        a.alert_id === alertId &&
        a.status === "pending" &&
        a.action === "block_sender" &&
        sameTarget(a.target, target),
    );
    if (existing) {
      return {
        outcome: "already_pending",
        detail: "an approval for this sender is already waiting for an admin",
        target,
        target_evidence: targetEvidence,
        approval: existing,
      };
    }
    const approval: ApprovalOut = {
      id: uuid(),
      alert_id: alertId,
      action: "block_sender",
      target,
      evidence_msg_ids: targetEvidence,
      status: "pending",
      requested_by: `user:${session.user.id}`,
      request_reason: reason.trim(),
      created_at: now / 1000,
      expires_at: (now + APPROVAL_TTL_MS) / 1000,
      decided_at: null,
      decided_by: null,
      reason: null,
    };
    this.approvals.set(approval.id, approval);
    this.setAlertStatusInternal(run, "awaiting_approval");
    return {
      outcome: "pending_approval",
      detail: "approval requested; an admin must approve before anything is blocked",
      target,
      target_evidence: targetEvidence,
      approval,
    };
  }

  async approve(approvalId: string, reason: string): Promise<ApprovalDecisionOut> {
    this.requireReason(reason);
    await this.sync();
    const session = this.requireAdmin();
    const a = this.pendingApproval(approvalId, "approved");
    if (a.requested_by === `user:${session.user.id}`)
      throw new ApiError(
        403,
        "four-eyes rule: you requested this block; another admin must approve it",
      );
    if (this.isKnown(a.target.src_ip, a.target.src_port))
      throw new ApiError(
        409,
        "the target is a configured drone or GCS endpoint; refusing to block it",
      );
    if (this.activeBlockFor(a.target)) throw new ApiError(409, "this sender is already blocked");
    const now = this.clock();
    const block: BlockOut = {
      id: uuid(),
      approval_id: a.id,
      alert_id: a.alert_id,
      match: { ...a.target },
      status: "active",
      created_at: now / 1000,
      expires_at: (now + BLOCK_TTL_MS) / 1000,
      renewals: 0,
      ended_at: null,
      ended_by: null,
      end_reason: null,
    };
    this.blocks.set(block.id, block);
    Object.assign(a, {
      status: "approved",
      decided_at: now / 1000,
      decided_by: session.user.id,
      reason: reason.trim(),
    } satisfies Partial<ApprovalOut>);
    this.publishBlocks();
    this.settle(a.alert_id, "resolved");
    return {
      approval: a,
      block,
      control: this.control("block_sender", block, now),
      published: true,
    };
  }

  async reject(
    approvalId: string,
    reason: string,
    alertStatus: "open" | "dismissed" = "open",
  ): Promise<ApprovalDecisionOut> {
    this.requireReason(reason);
    await this.sync();
    const session = this.requireAdmin();
    const a = this.pendingApproval(approvalId, "rejected");
    Object.assign(a, {
      status: "rejected",
      decided_at: this.clock() / 1000,
      decided_by: session.user.id,
      reason: reason.trim(),
    } satisfies Partial<ApprovalOut>);
    this.settle(a.alert_id, alertStatus);
    return { approval: a, block: null, control: null, published: false };
  }

  async listBlocks(
    q: { status?: BlockOut["status"]; limit?: number } = {},
  ): Promise<Page<BlockOut>> {
    await this.sync();
    const items = [...this.blocks.values()]
      .filter((b) => q.status === undefined || b.status === q.status)
      .sort((a, b) => b.created_at - a.created_at);
    return page(items, q.limit ?? DEFAULT_LIMIT, (b) => b.id);
  }

  async renewBlock(blockId: string, reason: string, minutes?: number): Promise<BlockActionOut> {
    this.requireReason(reason);
    await this.sync();
    this.requireAdmin();
    const b = this.activeBlock(blockId, "renewed");
    const now = this.clock();
    const expiry = now + (minutes ?? BLOCK_TTL_MS / 60_000) * 60_000;
    if (expiry <= b.expires_at * 1000)
      throw new ApiError(
        409,
        `renewing for ${minutes ?? BLOCK_TTL_MS / 60_000} min would not extend the block`,
      );
    b.expires_at = expiry / 1000;
    b.renewals += 1;
    this.publishBlocks();
    return { block: b, control: this.control("block_sender", b, now), published: true };
  }

  async unblock(blockId: string, reason: string): Promise<BlockActionOut> {
    this.requireReason(reason);
    await this.sync();
    const session = this.requireAdmin();
    const b = this.activeBlock(blockId, "unblocked");
    const now = this.clock();
    Object.assign(b, {
      status: "unblocked",
      ended_at: now / 1000,
      ended_by: session.user.id,
      end_reason: reason.trim(),
    } satisfies Partial<BlockOut>);
    this.publishBlocks();
    return { block: b, control: this.control("unblock_sender", b, now), published: true };
  }

  // ── reports ───────────────────────────────────────────────────────────────────────────────────
  async listReports(q: { alert_id?: string; limit?: number } = {}): Promise<Page<ReportSummary>> {
    await this.sync();
    const items = [...this.reports.values()]
      .filter((r) => q.alert_id === undefined || r.alert_id === q.alert_id)
      .sort((a, b) => b.created_at - a.created_at)
      .map(({ id, title, alert_id, run_id, created_at, created_by }) => ({
        id,
        title,
        alert_id,
        run_id,
        created_at,
        created_by,
      }));
    return page(items, q.limit ?? DEFAULT_LIMIT, (r) => r.id);
  }

  async getReport(reportId: string): Promise<ReportOut> {
    await this.sync();
    const r = this.reports.get(reportId);
    if (!r) throw new ApiError(404, "report not found");
    return r;
  }

  // ── traffic ───────────────────────────────────────────────────────────────────────────────────
  async listMessages(q: MessageQuery = {}): Promise<Page<WsMessage>> {
    await this.sync();
    const timeline = this.requireTimeline();
    const now = this.clock();
    const until = Math.min(now, q.until !== undefined ? q.until * 1000 : now);
    const since = q.since !== undefined ? q.since * 1000 : timeline.startMs;
    const items: WsMessage[] = [];
    for (const ev of timeline.events(Math.ceil(since) - 1, until, this.policy)) {
      if (ev.kind !== "message") continue;
      const m = ev.message.msg;
      if (
        (q.drone_id === undefined || m.drone_id === q.drone_id) &&
        (q.msg_type === undefined || m.msg_type === q.msg_type) &&
        (q.sys_id === undefined || m.sys_id === q.sys_id) &&
        (q.src_ip === undefined || m.src_ip === q.src_ip) &&
        (q.src_port === undefined || m.src_port === q.src_port) &&
        (q.direction === undefined || m.direction === q.direction) &&
        m.ts * 1000 < until + 1
      )
        items.push(ev.message);
    }
    items.reverse(); // newest first, like the backend
    return page(items, q.limit ?? DEFAULT_LIMIT, (m) => m.id, q.cursor);
  }

  async getMessage(msgId: string): Promise<WsMessage> {
    await this.sync();
    const ms = Number(msgId.split("-")[0]);
    if (!Number.isFinite(ms) || ms > this.clock()) throw new ApiError(404, "message not found");
    const hit = this.requireTimeline()
      .events(ms - 1, ms, this.policy)
      .find((ev) => ev.kind === "message" && ev.message.id === msgId);
    if (!hit || hit.kind !== "message") throw new ApiError(404, "message not found");
    return hit.message;
  }

  async trafficStats(q: {
    drone_id?: number;
    since: number;
    until: number;
  }): Promise<TrafficStats> {
    await this.sync();
    const buckets = new Map<string, TrafficStats["buckets"][number]>();
    const COMMANDS = new Set(["COMMAND_LONG", "COMMAND_INT", "SET_MODE"]);
    for (const ev of this.requireTimeline().events(q.since * 1000, q.until * 1000, this.policy)) {
      if (ev.kind !== "message") continue;
      const m = ev.message.msg;
      if (q.drone_id !== undefined && m.drone_id !== q.drone_id) continue;
      const bucket = Math.floor(m.ts / 60) * 60;
      const key = `${bucket}|${m.drone_id}|${m.msg_type}|${m.direction}`;
      const b = buckets.get(key) ?? {
        bucket,
        drone_id: m.drone_id,
        msg_type: m.msg_type,
        direction: m.direction,
        n: 0,
        bytes: 0,
        unsigned_n: 0,
      };
      b.n++;
      b.bytes += m.length;
      if (COMMANDS.has(m.msg_type) && !m.signed) b.unsigned_n++;
      buckets.set(key, b);
    }
    const list = [...buckets.values()].sort((a, b) => a.bucket - b.bucket);
    const byType: Record<string, number> = {};
    for (const b of list) byType[b.msg_type] = (byType[b.msg_type] ?? 0) + b.n;
    return {
      since: q.since,
      until: q.until,
      total_messages: list.reduce((s, b) => s + b.n, 0),
      total_bytes: list.reduce((s, b) => s + b.bytes, 0),
      by_type: Object.fromEntries(Object.entries(byType).sort((a, b) => b[1] - a[1])),
      buckets: list,
    };
  }

  async listPcaps(): Promise<PcapOut[]> {
    return [];
  }

  async pcapUrl(): Promise<PcapUrl> {
    throw new ApiError(404, "the mock data source records no PCAP files");
  }

  // ── Drone Anatomy (same rules as backend/app/api/components.py; figures from docs/evaluation.md) ──────
  async listComponents(): Promise<ComponentOut[]> {
    const risk = liveRisk(await this.allAlerts());
    return COMPONENTS.map((component) => ({ component, risk: risk[component.id]! }));
  }

  async getComponent(componentId: string): Promise<ComponentDetail> {
    const component = getComponent(componentId);
    if (!component) {
      this.requireSession();
      throw new ApiError(404, "unknown component");
    }
    const alerts = await this.allAlerts();
    return {
      component,
      risk: liveRisk(alerts)[componentId]!,
      metrics: componentMetrics(componentId, DOCS_EVALUATION),
      recent_alerts: alerts
        .filter((a) => a.affected_components.includes(componentId))
        .sort((a, b) => b.ts - a.ts || (a.alert_id < b.alert_id ? -1 : 1))
        .slice(0, RECENT_ALERTS),
    };
  }

  async componentShap(componentId: string): Promise<ComponentShap> {
    this.requireSession();
    if (!getComponent(componentId)) throw new ApiError(404, "unknown component");
    return componentShap(componentId, DOCS_EVALUATION);
  }

  async listDemoScenarios(): Promise<DemoScenarioOut[]> {
    this.requireSession();
    return demoScenarios();
  }

  async currentDemoRun(): Promise<DemoRunOut | null> {
    this.requireSession();
    return this.demoRun ? this.demoOut(this.demoRun) : null;
  }

  async runDemo(scenarioId: string, reason: string): Promise<DemoRunOut> {
    const session = this.requireAdmin();
    this.requireReason(reason);
    const entry = demoScenarios().find((d) => d.scenario_id === scenarioId);
    if (!entry) throw new ApiError(404, "not a catalogued demo scenario");
    if (this.demoRun && this.demoOut(this.demoRun).status === "running") {
      throw new ApiError(409, "a demo run is already in progress");
    }
    this.demoRun = {
      run_id: uuid(),
      scenario_id: entry.scenario_id,
      scenario: entry.scenario,
      status: "running",
      requested_by: `user:${session.user.id}`,
      started_at: this.clock() / 1000,
      finished_at: null,
      exit_code: null,
    };
    return this.demoOut(this.demoRun);
  }

  // ── internals ─────────────────────────────────────────────────────────────────────────────────
  private async allAlerts(): Promise<AlertOut[]> {
    await this.sync();
    return [...this.runs.values()].flatMap((r) => (r.alert ? [this.alertOut(r)] : []));
  }

  /** A mock run completes MOCK_DEMO_MS after it starts. */
  private demoOut(run: DemoRunOut): DemoRunOut {
    const end = run.started_at + MOCK_DEMO_MS / 1000;
    if (run.status !== "running" || this.clock() / 1000 < end) return { ...run };
    return { ...run, status: "completed", finished_at: end, exit_code: 0 };
  }

  private async sync(): Promise<void> {
    if (!this.session || !this.loading) throw new ApiError(401, "not signed in");
    await this.loading;
    const timeline = this.requireTimeline();
    const now = this.clock();
    if (now > this.scannedTo) {
      for (const ev of timeline.events(this.scannedTo, now, this.policy, true)) {
        const key = `${ev.episode?.cycle}:${ev.episode?.index}`;
        const ref = ev.episode;
        if (!ref) continue;
        const run = this.runs.get(key) ?? this.newRun(key, ref.cycle, ref.index);
        if (ev.kind === "message") run.attack.push(ev.message);
        else if (ev.kind === "alert") this.onAlert(run, ev.alert, ev.at);
        else this.onStep(run, ev.step);
      }
      this.scannedTo = now;
    }
    this.sweep(now);
  }

  private newRun(key: string, cycle: number, index: number): EpisodeRun {
    const episode = this.episodes[index];
    if (!episode) throw new Error(`unknown episode ${index}`);
    const run: EpisodeRun = {
      key,
      episode,
      ids: episodeIds(cycle, index),
      alert: null,
      receivedAt: 0,
      updatedAt: 0,
      updates: 0,
      steps: [],
      attack: [],
      startedAt: null,
      finishedAt: null,
      decision: null,
      reportId: null,
    };
    this.runs.set(key, run);
    this.byAlert.set(run.ids.alertId, run);
    this.byRun.set(run.ids.runId, run);
    return run;
  }

  private onAlert(run: EpisodeRun, alert: Alert, at: number) {
    if (run.alert === null) run.receivedAt = at / 1000;
    run.alert = alert;
    run.updatedAt = at / 1000;
    run.updates++;
  }

  private onStep(run: EpisodeRun, step: AgentStep) {
    run.steps.push(step);
    run.startedAt ??= step.ts;
    if (step.kind === "decision") run.decision = run.episode.decision;
    if (step.kind === "final") run.finishedAt = step.ts;
    if (step.kind === "approval_request") {
      const ep = run.episode;
      const target = {
        src_ip: ep.attacker.ip,
        src_port: ep.attacker.port,
        sys_id: ep.attacker.sysId,
      };
      // Like the agent's request_block: nothing for a closed alert, nothing twice for one sender.
      const closed = run.alert !== null && CLOSED.includes(run.alert.status);
      const pending = [...this.approvals.values()].some(
        (a) =>
          a.alert_id === run.ids.alertId && a.status === "pending" && sameTarget(a.target, target),
      );
      if (closed || pending) return;
      this.approvals.set(run.ids.approvalId, {
        id: run.ids.approvalId,
        alert_id: run.ids.alertId,
        action: "block_sender",
        target,
        evidence_msg_ids: this.evidenceOf(run)
          .filter((e) => sameSender(e.msg, target))
          .map((e) => e.id),
        status: "pending",
        requested_by: `agent:${run.ids.runId}`,
        request_reason: `Sentinel investigation recommends block_sender (score ${ep.score.toFixed(2)}).`,
        created_at: step.ts,
        expires_at: step.ts + APPROVAL_TTL_MS / 1000,
        decided_at: null,
        decided_by: null,
        reason: null,
      });
    }
    if (step.kind === "report") this.writeReport(run, step);
  }

  private writeReport(run: EpisodeRun, step: AgentStep) {
    const alert = run.alert;
    if (!alert) return;
    const timeline = this.requireTimeline();
    const until = alert.ts;
    const since = until - REPORT_STATS_S;
    const traffic = timeline
      .events(since * 1000, until * 1000, this.policy)
      .flatMap((ev) =>
        ev.kind === "message" && ev.message.msg.drone_id === alert.drone_id ? [ev.message] : [],
      );
    const evidence = this.evidenceOf(run);
    const cites = alert.evidence_msg_ids.map((id) => `msg:${id}`).join(", ");
    const body = renderReport({
      title: defaultTitle(alert),
      alert,
      evidence,
      stats: reportStats(traffic, since, until, (ip, port) => this.isKnown(ip, port)),
      approvals: [...this.approvals.values()].filter((a) => a.alert_id === alert.alert_id),
      decision: run.episode.decision,
      analysis: `${run.episode.analysis}\nEvidence: ${cites}.`,
      generatedAt: step.ts,
      actor: `agent:${run.ids.runId}`,
      runId: run.ids.runId,
    });
    run.reportId = run.ids.reportId;
    this.reports.set(run.ids.reportId, {
      id: run.ids.reportId,
      title: defaultTitle(alert),
      alert_id: alert.alert_id,
      run_id: run.ids.runId,
      format: "markdown",
      body,
      created_at: step.ts,
      created_by: `agent:${run.ids.runId}`,
      data: {
        decision: run.episode.decision,
        attack_type: alert.attack_type,
        evidence_msg_ids: evidence.map((e) => e.id),
        approval_ids: [...this.approvals.values()]
          .filter((a) => a.alert_id === alert.alert_id)
          .map((a) => a.id),
        has_analysis: true,
        mock: true,
      },
    });
  }

  /** Lapsed approvals expire (the alert goes back to open); lapsed blocks end. */
  private sweep(now: number) {
    for (const a of this.approvals.values()) {
      if (a.status === "pending" && a.expires_at * 1000 <= now) {
        Object.assign(a, {
          status: "expired",
          decided_at: a.expires_at,
          reason: "expired before anyone decided",
        } satisfies Partial<ApprovalOut>);
        if (a.alert_id) this.settle(a.alert_id, "open");
      }
    }
    for (const b of this.blocks.values()) {
      if (b.status === "active" && b.expires_at * 1000 <= now) {
        Object.assign(b, {
          status: "expired",
          ended_at: b.expires_at,
          end_reason: "expired",
        } satisfies Partial<BlockOut>);
      }
    }
  }

  /** The backend's `_settle_alert`: move the alert once no pending approval is left for it. */
  private settle(alertId: string | null, target: Alert["status"]) {
    if (!alertId) return;
    const run = this.byAlert.get(alertId);
    const alert = run?.alert;
    if (!run || !alert || CLOSED.includes(alert.status)) return;
    const pending = [...this.approvals.values()].some(
      (a) => a.alert_id === alertId && a.status === "pending",
    );
    if (pending) return;
    if (target === "open" && alert.status !== "awaiting_approval") return;
    this.setAlertStatusInternal(run, target);
  }

  private setStatus(run: EpisodeRun, status: Alert["status"]) {
    this.setAlertStatusInternal(run, status);
  }

  /** Records a person's (or the workflow's) status change and publishes it on the feed. */
  private setAlertStatusInternal(run: EpisodeRun, status: Alert["status"]) {
    const alert = run.alert;
    if (!alert) return;
    const now = this.clock();
    run.alert = { ...alert, status };
    run.updatedAt = now / 1000;
    run.updates++;
    this.setOverlay({
      ...this.overlay,
      overrides: { ...this.overlay.overrides, [alert.alert_id]: { status, at: now } },
    });
    this.session?.link.inject({ alerts: [run.alert], agent_steps: [] });
  }

  private publishBlocks() {
    const blocks = [...this.blocks.values()].map((b) => ({
      ip: b.match.src_ip,
      port: b.match.src_port,
      sysId: b.match.sys_id,
      from: b.created_at * 1000,
      to: (b.ended_at ?? b.expires_at) * 1000,
    }));
    this.setOverlay({ ...this.overlay, blocks });
  }

  private setOverlay(overlay: MockOverlay) {
    this.overlay = overlay;
    this.policy = overlayPolicy(overlay);
    this.session?.link.setOverlay(overlay);
  }

  private control(action: "block_sender" | "unblock_sender", b: BlockOut, now: number) {
    return {
      control_id: uuid(),
      action,
      approval_id: b.approval_id,
      block_id: b.id,
      match: { ...b.match },
      expires_at: b.expires_at,
      ts: now / 1000,
      published_at: now / 1000,
      stream_id: `${Math.floor(now)}-0`,
    };
  }

  private alertOut(run: EpisodeRun): AlertOut {
    const a = run.alert;
    if (!a) throw new ApiError(404, "alert not found");
    return {
      ...a,
      evidence_msg_ids: [...a.evidence_msg_ids],
      shap_top_features: a.shap_top_features.map(([f, v]) => [f, v]),
      received_at: run.receivedAt,
      updated_at: run.updatedAt,
      updates: run.updates,
    };
  }

  private runOut(r: EpisodeRun): AgentRunOut {
    return {
      run_id: r.ids.runId,
      mode: "investigation",
      trigger: "auto",
      status: r.finishedAt === null ? "running" : "completed",
      alert_id: r.ids.alertId,
      conversation_id: null,
      requested_by: "system",
      started_at: r.startedAt ?? 0,
      finished_at: r.finishedAt,
      decision: r.decision,
      report_id: r.reportId,
      degraded_reason: null,
      model: "mock",
      provider: "mock",
      prompt_version: "mock",
      llm_calls: 0,
      tool_calls: 2,
      input_tokens: 0,
      output_tokens: 0,
      cache_read_tokens: 0,
      cache_write_tokens: 0,
      cost_usd: null,
      checker: { ok: true },
    };
  }

  private runOf(alertId: string): EpisodeRun {
    const run = this.byAlert.get(alertId);
    if (!run?.alert) throw new ApiError(404, "alert not found");
    return run;
  }

  private evidenceOf(run: EpisodeRun): WsMessage[] {
    const ids = run.alert?.evidence_msg_ids ?? [];
    const by = new Map(run.attack.map((m) => [m.id, m]));
    return ids.flatMap((id) => {
      const m = by.get(id);
      return m ? [m] : [];
    });
  }

  private pendingApproval(id: string, verb: string): ApprovalOut {
    const a = this.approvals.get(id);
    if (!a) throw new ApiError(404, "approval not found");
    if (a.status !== "pending")
      throw new ApiError(409, `approval is ${a.status}; it can no longer be ${verb}`);
    return a;
  }

  private activeBlock(id: string, verb: string): BlockOut {
    const b = this.blocks.get(id);
    if (!b) throw new ApiError(404, "block not found");
    if (b.status !== "active")
      throw new ApiError(409, `block is ${b.status}; it can no longer be ${verb}`);
    return b;
  }

  private activeBlockFor(t: SenderTarget): BlockOut | undefined {
    return [...this.blocks.values()].find((b) => b.status === "active" && sameTarget(b.match, t));
  }

  private isKnown(ip: string, port: number): boolean {
    return this.known.has(`${ip}:${port}`);
  }

  private requireSession(): MockSession {
    if (!this.session) throw new ApiError(401, "not signed in");
    return this.session;
  }

  private requireAdmin(): MockSession {
    const s = this.requireSession();
    if (s.user.role !== "admin") throw new ApiError(403, "admin role required");
    return s;
  }

  private requireTimeline(): MockTimeline {
    if (!this.timeline) throw new ApiError(503, "mock data is still loading");
    return this.timeline;
  }

  private requireReason(reason: string) {
    const problem = reasonProblem(reason);
    if (problem) throw new ApiError(422, problem);
  }

  /** A chat answer built from the data by code, with citations (mock mode has no language model). */
  private answer(run: EpisodeRun | null, now: number): { text: string; citations: number } {
    if (run?.alert) {
      const a = run.alert;
      const ev = this.evidenceOf(run);
      const first = ev[0]?.msg;
      const cites = a.evidence_msg_ids.map((id) => `msg:${id}`);
      const approvals = [...this.approvals.values()].filter((x) => x.alert_id === a.alert_id);
      const lines = [
        `Alert ${a.alert_id} is a ${a.attack_type} alert on drone ${a.drone_id} with score ${a.score.toFixed(2)} (model ${a.model_version}); its status is ${a.status}.`,
        first
          ? `The evidence (${cites.join(", ")}) comes from ${first.src_ip}:${first.src_port} with sys_id ${first.sys_id}, sending ${[...new Set(ev.map((e) => e.msg.msg_type))].join(", ")}.`
          : `It cites ${cites.join(", ")}.`,
        approvals.length > 0
          ? `Actions: ${approvals.map((x) => `block_sender ${x.target.src_ip}:${x.target.src_port} is ${x.status}`).join("; ")}.`
          : "No action has been requested for it.",
        "(Mock answer: written by code from the stored data, not by a language model.)",
      ];
      return { text: lines.join("\n"), citations: cites.length };
    }
    const open = [...this.runs.values()].filter((r) => r.alert && !CLOSED.includes(r.alert.status));
    const blocks = [...this.blocks.values()].filter((b) => b.status === "active");
    const recent = open
      .slice(-3)
      .map(
        (r) =>
          `${r.alert?.attack_type} on drone ${r.alert?.drone_id} (msg:${r.alert?.evidence_msg_ids[0]})`,
      );
    const lines = [
      `There are ${open.length} open alert(s) since ${new Date(this.requireSession().epochMs).toISOString()}${recent.length ? `; the latest: ${recent.join("; ")}` : ""}.`,
      `${blocks.length} sender(s) are blocked right now.`,
      `Ask about a specific alert for its evidence (as of ${new Date(now).toISOString()}).`,
      "(Mock answer: written by code from the stored data, not by a language model.)",
    ];
    return { text: lines.join("\n"), citations: recent.length };
  }

  private chatSteps(
    runId: string,
    question: string,
    run: EpisodeRun | null,
    answer: { text: string },
    t0: number,
  ): AgentStep[] {
    const base = { schema_version: 1 as const, run_id: runId, mode: "chat" as const };
    const at = (i: number) => (t0 + i * CHAT_STEP_MS) / 1000;
    const tool = run ? "get_recent_packets" : "get_traffic_stats";
    return [
      {
        ...base,
        step_id: uuid(),
        seq: 0,
        ts: at(0),
        node: "receive_question",
        kind: "thought",
        summary: `Question: ${question}`,
        data: { alert_id: run?.ids.alertId ?? null, history_turns: 0, mock: true },
      },
      {
        ...base,
        step_id: uuid(),
        seq: 1,
        ts: at(1),
        node: "answer",
        kind: "tool_call",
        summary: `Calling ${tool}.`,
        data: { tool, args: run ? { alert_id: run.ids.alertId } : { window_s: 60 }, mock: true },
      },
      {
        ...base,
        step_id: uuid(),
        seq: 2,
        ts: at(2),
        node: "answer",
        kind: "tool_result",
        summary: run
          ? `${this.evidenceOf(run).length} evidence message(s) for alert ${run.ids.alertId}.`
          : `${this.runs.size} alert(s) on record.`,
        data: { tool, mock: true },
      },
      {
        ...base,
        step_id: uuid(),
        seq: 3,
        ts: at(3),
        node: "check_answer",
        kind: "answer",
        summary: answer.text.slice(0, 500),
        data: { answer: answer.text, checker: { ok: true }, revised: false, mock: true },
      },
      {
        ...base,
        step_id: uuid(),
        seq: 4,
        ts: at(4),
        node: "end",
        kind: "final",
        summary: "Answered.",
        data: { mock: true },
      },
    ];
  }
}

function sameTarget(a: SenderTarget, b: SenderTarget): boolean {
  return a.src_ip === b.src_ip && a.src_port === b.src_port && a.sys_id === b.sys_id;
}

function sameSender(m: WsMessage["msg"], t: SenderTarget): boolean {
  return m.src_ip === t.src_ip && m.src_port === t.src_port && m.sys_id === t.sys_id;
}

/** The sender cited most often (ties: the first cited), as `request_block` picks it. */
function mostCited(evidence: readonly WsMessage[]): SenderTarget {
  const counts = new Map<string, { t: SenderTarget; n: number }>();
  for (const { msg } of evidence) {
    const key = `${msg.src_ip}:${msg.src_port}/${msg.sys_id}`;
    const c = counts.get(key) ?? {
      t: { src_ip: msg.src_ip, src_port: msg.src_port, sys_id: msg.sys_id },
      n: 0,
    };
    c.n++;
    counts.set(key, c);
  }
  let best: { t: SenderTarget; n: number } | undefined;
  for (const c of counts.values()) if (!best || c.n > best.n) best = c;
  if (!best) throw new ApiError(409, "no evidence sender");
  return best.t;
}
