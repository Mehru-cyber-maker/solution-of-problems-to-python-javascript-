/**
 * What the pages ask the backend (ADR-0013). Both implementations return the generated OpenAPI types, so a page
 * cannot tell them apart: the in-browser mock backend (`lib/data/mock/server.ts`, NEXT_PUBLIC_DATA_SOURCE=mock)
 * and the REST client against FastAPI (live mode).
 */
import type { AgentStep } from "@/lib/contracts/types";

import type { Returned } from "./client";

export type AgentRunOut = Returned<"AgentRunOut">;
export type AlertOut = Returned<"AlertOut">;
export type ApprovalOut = Returned<"ApprovalOut">;
export type ApprovalRequestOut = Returned<"ApprovalRequestOut">;
export type ApprovalDecisionOut = Returned<"ApprovalDecisionOut">;
export type BlockOut = Returned<"BlockOut">;
export type BlockActionOut = Returned<"BlockActionOut">;
export type ChatOut = Returned<"ChatOut">;
export type ReportOut = Returned<"ReportOut">;
export type ReportSummary = Returned<"ReportSummary">;
export type TrafficStats = Returned<"TrafficStats">;
export type WsMessage = Returned<"WsMessage">;
export type SenderTarget = Returned<"SenderTarget">;
export type PcapOut = Returned<"PcapOut">;
export type PcapUrl = Returned<"PcapUrl">;
export type ComponentOut = Returned<"ComponentOut">;
export type ComponentDetail = Returned<"ComponentDetail">;
export type ComponentShap = Returned<"ComponentShap">;
export type DemoScenarioOut = Returned<"DemoScenarioOut">;
export type DemoRunOut = Returned<"DemoRunOut">;

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

export type AlertStatus = AlertOut["status"];
export type SettableStatus = "open" | "investigating" | "resolved" | "dismissed";

export interface AlertQuery {
  status?: AlertStatus;
  attack_type?: AlertOut["attack_type"];
  drone_id?: number;
  min_score?: number;
  since?: number;
  until?: number;
  limit?: number;
  cursor?: string;
}

export interface MessageQuery {
  drone_id?: number;
  msg_type?: string;
  sys_id?: number;
  src_ip?: string;
  src_port?: number;
  direction?: "drone_to_gcs" | "gcs_to_drone" | "unknown";
  since?: number;
  until?: number;
  limit?: number;
  cursor?: string;
}

/** Same limits as the backend (pagination.py, schemas.py). */
export const DEFAULT_LIMIT = 50;
export const MAX_LIMIT = 500;
export const REASON_MIN = 3;
export const REASON_MAX = 500;

/** An HTTP error from the backend (or the mock), with the server's `detail` text. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly detail: string,
  ) {
    super(detail);
    this.name = "ApiError";
  }
}

export interface SentinelApi {
  readonly kind: "mock" | "live";
  listAlerts(q?: AlertQuery): Promise<Page<AlertOut>>;
  getAlert(alertId: string): Promise<AlertOut>;
  alertEvidence(alertId: string): Promise<WsMessage[]>;
  setAlertStatus(alertId: string, status: SettableStatus, reason: string): Promise<AlertOut>;

  listRuns(q?: {
    alert_id?: string;
    mode?: "investigation" | "chat";
    conversation_id?: string;
    limit?: number;
  }): Promise<Page<AgentRunOut>>;
  runSteps(runId: string): Promise<AgentStep[]>;
  chat(body: {
    question: string;
    alert_id?: string | null;
    conversation_id?: string | null;
  }): Promise<ChatOut>;

  listApprovals(q?: {
    status?: ApprovalOut["status"];
    alert_id?: string;
    limit?: number;
  }): Promise<Page<ApprovalOut>>;
  requestApproval(alertId: string, reason: string): Promise<ApprovalRequestOut>;
  approve(approvalId: string, reason: string): Promise<ApprovalDecisionOut>;
  reject(
    approvalId: string,
    reason: string,
    alertStatus?: "open" | "dismissed",
  ): Promise<ApprovalDecisionOut>;

  listBlocks(q?: { status?: BlockOut["status"]; limit?: number }): Promise<Page<BlockOut>>;
  renewBlock(blockId: string, reason: string, minutes?: number): Promise<BlockActionOut>;
  unblock(blockId: string, reason: string): Promise<BlockActionOut>;

  listReports(q?: { alert_id?: string; limit?: number }): Promise<Page<ReportSummary>>;
  getReport(reportId: string): Promise<ReportOut>;

  listMessages(q?: MessageQuery): Promise<Page<WsMessage>>;
  getMessage(msgId: string): Promise<WsMessage>;
  trafficStats(q: { drone_id?: number; since: number; until: number }): Promise<TrafficStats>;
  /** PCAP files the sensor recorded (live only; the mock has none, so this returns []). */
  listPcaps(prefix?: string): Promise<PcapOut[]>;
  pcapUrl(objectName: string): Promise<PcapUrl>;

  /** Drone Anatomy (ADR-0015): the catalogue with live risk, one component's metrics, and SHAP by component. */
  listComponents(): Promise<ComponentOut[]>;
  getComponent(componentId: string): Promise<ComponentDetail>;
  componentShap(componentId: string): Promise<ComponentShap>;
  /** Demo runner: admin only and only when the backend runs with DEMO_MODE=true (404 otherwise). */
  listDemoScenarios(): Promise<DemoScenarioOut[]>;
  currentDemoRun(): Promise<DemoRunOut | null>;
  runDemo(scenarioId: string, reason: string): Promise<DemoRunOut>;
}

/** Validates a reason the way the backend does, so the form can say what is wrong before sending. */
export function reasonProblem(reason: string): string | null {
  const n = reason.trim().length;
  if (n < REASON_MIN) return `Give a reason (at least ${REASON_MIN} characters).`;
  if (n > REASON_MAX) return `Keep the reason under ${REASON_MAX} characters.`;
  return null;
}
