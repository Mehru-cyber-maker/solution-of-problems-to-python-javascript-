import { readFileSync } from "node:fs";
import { join } from "node:path";

import { beforeEach, describe, expect, it } from "vitest";

import { COMPONENT_IDS, DOCS_EVALUATION, liveRisk } from "@/lib/anatomy/model";
import { ApiError } from "@/lib/api/sentinel";
import type { SessionUser } from "@/lib/auth/types";
import { openapiErrors } from "@/test/openapi";

import type { FlightFile } from "../types";
import { MockControl, type MockInjection } from "./overlay";
import { CYCLE_MS } from "./script";
import { APPROVAL_TTL_MS, HISTORY_MS, MOCK_DEMO_MS, MockServer, compareStreamIds } from "./server";
import { MockTimeline } from "./timeline";

const flight = JSON.parse(
  readFileSync(join(__dirname, "..", "..", "..", "..", "public", "mock", "flight.json"), "utf8"),
) as FlightFile;
const START = 1_796_400_000_000;
const EPOCH = START - HISTORY_MS;
/** In the live cycle: the injection attack's approval request is at 9.47 s, its report at 9.92 s. */
const AFTER_FIRST_INVESTIGATION = START + 11_000;

const admin: SessionUser = {
  id: "00000000-0000-4000-8000-00000000a001",
  email: "admin@demo.sentinel",
  role: "admin",
};
const analyst: SessionUser = {
  id: "00000000-0000-4000-8000-00000000a002",
  email: "analyst@demo.sentinel",
  role: "analyst",
};

function setup(user: SessionUser = admin) {
  let now = START;
  const link = new MockControl();
  const injected: MockInjection[] = [];
  const inject = link.inject.bind(link);
  link.inject = (i) => {
    injected.push(i);
    inject(i);
  };
  const server = new MockServer(
    async () => flight,
    () => now,
    (fn) => fn(),
  );
  server.attach({ epochMs: EPOCH, link, user });
  return {
    server,
    link,
    injected,
    at: (t: number) => {
      now = t;
    },
    as: (u: SessionUser) => server.attach({ epochMs: EPOCH, link, user: u }),
  };
}

async function rejects(p: Promise<unknown>, status: number) {
  const err = await p.then(
    () => null,
    (e: unknown) => e,
  );
  expect(err).toBeInstanceOf(ApiError);
  expect((err as ApiError).status).toBe(status);
}

describe("mock server: history", () => {
  let env: ReturnType<typeof setup>;
  beforeEach(() => {
    env = setup();
  });

  it("serves five minutes of alerts, newest first, matching the OpenAPI schema", async () => {
    const page = await env.server.listAlerts({ limit: 500 });
    expect(page.items).toHaveLength(20);
    for (const a of page.items) expect(openapiErrors("AlertOut", a)).toEqual([]);
    const ts = page.items.map((a) => a.ts);
    expect([...ts].sort((x, y) => y - x)).toEqual(ts);
    expect(page.items.every((a) => a.ts * 1000 <= START)).toBe(true);
  });

  it("pages with a cursor", async () => {
    const first = await env.server.listAlerts({ limit: 8 });
    expect(first.items).toHaveLength(8);
    expect(first.next_cursor).not.toBeNull();
    const second = await env.server.listAlerts({ limit: 8, cursor: first.next_cursor ?? "" });
    const third = await env.server.listAlerts({ limit: 8, cursor: second.next_cursor ?? "" });
    expect(third.items).toHaveLength(4);
    expect(third.next_cursor).toBeNull();
    const ids = [...first.items, ...second.items, ...third.items].map((a) => a.alert_id);
    expect(new Set(ids).size).toBe(20);
    await rejects(env.server.listAlerts({ limit: 501 }), 422);
  });

  it("filters by status and attack type", async () => {
    const waiting = await env.server.listAlerts({ status: "awaiting_approval", limit: 500 });
    // injection, GPS tampering and replay end with an approval request; flooding is only monitored.
    expect(waiting.items).toHaveLength(15);
    const floods = await env.server.listAlerts({ attack_type: "flooding", limit: 500 });
    expect(floods.items).toHaveLength(5);
    expect(floods.items.every((a) => a.status === "open")).toBe(true);
  });

  it("has the agent's runs, steps, pending approvals and reports for every alert", async () => {
    const runs = await env.server.listRuns({ limit: 500 });
    expect(runs.items).toHaveLength(20);
    for (const r of runs.items) expect(openapiErrors("AgentRunOut", r)).toEqual([]);
    const run = runs.items[0];
    if (!run) throw new Error("no run");
    const steps = await env.server.runSteps(run.run_id);
    expect(steps.map((s) => s.seq)).toEqual(steps.map((_, i) => i));
    expect(steps.at(-1)?.kind).toBe("final");

    const approvals = await env.server.listApprovals({ status: "pending", limit: 500 });
    expect(approvals.items).toHaveLength(15);
    for (const a of approvals.items) {
      expect(openapiErrors("ApprovalOut", a)).toEqual([]);
      expect(a.requested_by).toMatch(/^agent:/);
      expect(a.evidence_msg_ids.length).toBeGreaterThan(0);
    }

    const reports = await env.server.listReports({ limit: 500 });
    expect(reports.items).toHaveLength(20);
    const report = await env.server.getReport(reports.items[0]?.id ?? "");
    expect(openapiErrors("ReportOut", report)).toEqual([]);
    expect(report.format).toBe("markdown");
    expect(report.body).toMatch(/^# /);
    expect(report.body).toContain("## Evidence");
    expect(report.body).toMatch(/msg:\d+-\d+/);
  });

  it("returns an alert's evidence and the messages it cites", async () => {
    const [alert] = (await env.server.listAlerts({ attack_type: "gps_tampering", limit: 1 })).items;
    if (!alert) throw new Error("no alert");
    const evidence = await env.server.alertEvidence(alert.alert_id);
    expect(evidence.map((e) => e.id)).toEqual(alert.evidence_msg_ids);
    for (const e of evidence) expect(openapiErrors("WsMessage", e)).toEqual([]);
    const one = await env.server.getMessage(alert.evidence_msg_ids[0] ?? "");
    expect(one.msg.src_port).toBe(15002);
    await rejects(env.server.getAlert("00000000-0000-4000-8000-000000000000"), 404);
  });

  it("lists messages newest first, filtered, with the same IDs as the feed", async () => {
    const since = (START - 10_000) / 1000;
    const until = START / 1000;
    const page = await env.server.listMessages({ since, until, drone_id: 2, limit: 100 });
    expect(page.items.length).toBe(100);
    expect(page.items.every((m) => m.msg.drone_id === 2)).toBe(true);
    const ids = page.items.map((m) => m.id);
    expect([...ids].sort(compareStreamIds).reverse()).toEqual(ids);
    const feed = new MockTimeline(flight, EPOCH).between(START - 10_000 - 1, START);
    const feedIds = new Set(feed.messages.map((m) => m.id));
    expect(ids.every((id) => feedIds.has(id))).toBe(true);
    const next = await env.server.listMessages({
      since,
      until,
      drone_id: 2,
      limit: 100,
      cursor: page.next_cursor ?? "",
    });
    expect(compareStreamIds(next.items[0]?.id ?? "", ids.at(-1) ?? "")).toBeLessThan(0);
  });
});

describe("mock server: approvals and blocks", () => {
  it("an admin approves the agent's request: block, resolved alert, and the attacker goes quiet", async () => {
    const env = setup(admin);
    env.at(AFTER_FIRST_INVESTIGATION);
    const [alert] = (
      await env.server.listAlerts({ attack_type: "command_injection", since: START / 1000 })
    ).items;
    if (!alert) throw new Error("no live alert");
    expect(alert.status).toBe("awaiting_approval");
    const [approval] = (await env.server.listApprovals({ alert_id: alert.alert_id })).items;
    if (!approval) throw new Error("no approval");
    expect(approval.target).toEqual({ src_ip: "127.0.0.1", src_port: 14999, sys_id: 42 });

    await rejects(env.server.approve(approval.id, "no"), 422);
    const out = await env.server.approve(approval.id, "Confirmed injection from sys 42");
    expect(openapiErrors("ApprovalDecisionOut", out)).toEqual([]);
    expect(out.approval.status).toBe("approved");
    expect(out.block?.match).toEqual(approval.target);
    expect((await env.server.getAlert(alert.alert_id)).status).toBe("resolved");
    // The page hears about it on the live feed, as with the backend.
    expect(env.injected.flatMap((i) => i.alerts).at(-1)?.status).toBe("resolved");
    expect(env.link.snapshot().blocks).toHaveLength(1);
    await rejects(env.server.approve(approval.id, "again please"), 409);

    // The rest of this attack and the next cycle's are dropped, so no new injection alert is raised.
    env.at(START + CYCLE_MS + 40_000);
    const later = await env.server.listMessages({
      since: AFTER_FIRST_INVESTIGATION / 1000,
      src_port: 14999,
      limit: 500,
    });
    expect(later.items).toEqual([]);
    const injections = await env.server.listAlerts({
      attack_type: "command_injection",
      since: START / 1000,
    });
    expect(injections.items).toHaveLength(1);
    // The other attacks continue.
    const gps = await env.server.listAlerts({ attack_type: "gps_tampering", since: START / 1000 });
    expect(gps.items).toHaveLength(2);
  });

  it("only admins decide, the four-eyes rule holds, and rejecting can dismiss the alert", async () => {
    const env = setup(analyst);
    env.at(AFTER_FIRST_INVESTIGATION);
    const [flood] = (await env.server.listAlerts({ attack_type: "flooding", limit: 1 })).items;
    if (!flood) throw new Error("no flood alert");
    const req = await env.server.requestApproval(flood.alert_id, "Flood from sys 77");
    expect(openapiErrors("ApprovalRequestOut", req)).toEqual([]);
    expect(req.outcome).toBe("pending_approval");
    expect(req.target.sys_id).toBe(77);
    expect((await env.server.getAlert(flood.alert_id)).status).toBe("awaiting_approval");
    const again = await env.server.requestApproval(flood.alert_id, "Flood from sys 77");
    expect(again.outcome).toBe("already_pending");
    await rejects(env.server.approve(req.approval.id, "approve it"), 403);
    await rejects(env.server.setAlertStatus(flood.alert_id, "dismissed", "noise"), 409);

    // An admin who asked for a block may not approve it themselves.
    const env2 = setup(admin);
    env2.at(AFTER_FIRST_INVESTIGATION);
    const [flood2] = (await env2.server.listAlerts({ attack_type: "flooding", limit: 1 })).items;
    const own = await env2.server.requestApproval(flood2?.alert_id ?? "", "Flood from sys 77");
    await rejects(env2.server.approve(own.approval.id, "approve it"), 403);
    const rejected = await env2.server.reject(own.approval.id, "Only a test burst", "dismissed");
    expect(rejected.approval.status).toBe("rejected");
    expect((await env2.server.getAlert(flood2?.alert_id ?? "")).status).toBe("dismissed");
    await rejects(env2.server.requestApproval(flood2?.alert_id ?? "", "Block it now"), 409);
  });

  it("approvals expire after 15 minutes and the alert reopens", async () => {
    const env = setup();
    const [first] = (await env.server.listApprovals({ status: "pending", limit: 500 })).items
      .slice()
      .sort((a, b) => a.created_at - b.created_at);
    if (!first) throw new Error("no approval");
    env.at(first.expires_at * 1000 + 1);
    const a = (await env.server.listApprovals({ alert_id: first.alert_id ?? "" })).items[0];
    expect(a?.status).toBe("expired");
    expect((await env.server.getAlert(first.alert_id ?? "")).status).toBe("open");
    expect(APPROVAL_TTL_MS).toBe(15 * 60_000);
  });

  it("renews and lifts a block; the sender's frames come back after unblocking", async () => {
    const env = setup(admin);
    env.at(AFTER_FIRST_INVESTIGATION);
    const pending = (await env.server.listApprovals({ status: "pending", limit: 500 })).items;
    const inj = pending.find((a) => a.target.src_port === 14999 && a.created_at * 1000 > START);
    const { block } = await env.server.approve(inj?.id ?? "", "Confirmed injection");
    if (!block) throw new Error("no block");
    await rejects(env.server.renewBlock(block.id, "keep it", 30), 409);
    const renewed = await env.server.renewBlock(block.id, "keep it for two hours", 120);
    expect(openapiErrors("BlockActionOut", renewed)).toEqual([]);
    expect(renewed.block.renewals).toBe(1);
    const lifted = await env.server.unblock(block.id, "Attacker contained");
    expect(lifted.block.status).toBe("unblocked");
    expect(lifted.control.action).toBe("unblock_sender");
    env.at(START + CYCLE_MS + 15_000);
    const next = await env.server.listAlerts({
      attack_type: "command_injection",
      since: (START + CYCLE_MS) / 1000,
    });
    expect(next.items).toHaveLength(1);
  });
});

describe("mock server: chat", () => {
  it("answers about an alert with citations and streams the steps on the feed", async () => {
    const env = setup(analyst);
    const [alert] = (await env.server.listAlerts({ limit: 1 })).items;
    if (!alert) throw new Error("no alert");
    const out = await env.server.chat({ question: "Who sent this?", alert_id: alert.alert_id });
    expect(openapiErrors("ChatOut", out)).toEqual([]);
    expect(out.answer).toContain(`msg:${alert.evidence_msg_ids[0]}`);
    expect(out.answer).toContain("not by a language model");
    const steps = env.injected.flatMap((i) => i.agent_steps);
    expect(steps.map((s) => s.kind)).toEqual([
      "thought",
      "tool_call",
      "tool_result",
      "answer",
      "final",
    ]);
    expect(steps.every((s) => s.run_id === out.run_id && s.mode === "chat")).toBe(true);
    const runs = await env.server.listRuns({ mode: "chat" });
    expect(runs.items[0]?.status).toBe("completed");
    await rejects(env.server.chat({ question: "   " }), 422);
  });

  it("refuses everything after sign-out", async () => {
    const env = setup();
    env.server.detach();
    await rejects(env.server.listAlerts(), 401);
  });
});

function omitTop(r: Record<string, unknown> | undefined): Record<string, unknown> {
  return Object.fromEntries(Object.entries(r ?? {}).filter(([k]) => k !== "top_alert_id"));
}

describe("mock server: drone anatomy", () => {
  it("lists every component with the live risk of the mock alerts", async () => {
    const env = setup(analyst);
    env.at(AFTER_FIRST_INVESTIGATION);
    const out = await env.server.listComponents();
    expect(out.map((c) => c.component.id)).toEqual(COMPONENT_IDS);
    for (const c of out) expect(openapiErrors("ComponentOut", c)).toEqual([]);
    const alerts = (await env.server.listAlerts({ limit: 500 })).items;
    const expected = liveRisk(alerts);
    for (const c of out) {
      // Equal scores may name a different top alert (the backend's order is unspecified too).
      const top = c.risk.top_alert_id;
      expect(omitTop(c.risk)).toEqual(omitTop(expected[c.component.id]));
      const a = alerts.find((x) => x.alert_id === top);
      if (top !== null) expect(a?.affected_components).toContain(c.component.id);
    }
    expect(out.some((c) => c.risk.level !== "none")).toBe(true);
  });

  it("returns one component with docs/evaluation.md metrics and its recent alerts", async () => {
    const env = setup(analyst);
    env.at(AFTER_FIRST_INVESTIGATION);
    const d = await env.server.getComponent("cmp_gnss");
    expect(openapiErrors("ComponentDetail", d)).toEqual([]);
    expect(d.metrics.model_version).toBe(DOCS_EVALUATION.model_version);
    expect(d.recent_alerts.length).toBeGreaterThan(0);
    expect(d.recent_alerts.length).toBeLessThanOrEqual(10);
    expect(d.recent_alerts.every((a) => a.affected_components.includes("cmp_gnss"))).toBe(true);
    const ts = d.recent_alerts.map((a) => a.ts);
    expect([...ts].sort((x, y) => y - x)).toEqual(ts);
    const shap = await env.server.componentShap("cmp_gnss");
    expect(openapiErrors("ComponentShap", shap)).toEqual([]);
    await rejects(env.server.getComponent("cmp_nope"), 404);
    await rejects(env.server.componentShap("cmp_nope"), 404);
  });

  it("runs a catalogued demo for admins only, one at a time, with a reason", async () => {
    const env = setup(analyst);
    const scenarios = await env.server.listDemoScenarios();
    for (const s of scenarios) expect(openapiErrors("DemoScenarioOut", s)).toEqual([]);
    expect(await env.server.currentDemoRun()).toBeNull();
    await rejects(env.server.runDemo("gps_tampering", "Show the examiner"), 403);

    env.as(admin);
    await rejects(env.server.runDemo("rm -rf", "Show the examiner"), 404);
    await rejects(env.server.runDemo("gps_tampering", " "), 422);
    const run = await env.server.runDemo("gps_tampering", "Show the examiner");
    expect(openapiErrors("DemoRunOut", run)).toEqual([]);
    expect(run.status).toBe("running");
    expect(run.scenario).toBe("scenarios/gps_tampering.yaml");
    await rejects(env.server.runDemo("flooding", "Show the examiner"), 409);
    env.at(START + MOCK_DEMO_MS);
    const done = await env.server.currentDemoRun();
    expect(done?.status).toBe("completed");
    expect(done?.exit_code).toBe(0);
    expect((await env.server.runDemo("flooding", "Show the examiner")).status).toBe("running");
  });
});
