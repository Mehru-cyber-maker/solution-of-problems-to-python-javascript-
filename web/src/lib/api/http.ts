/**
 * `SentinelApi` against the FastAPI backend (live mode, ADR-0013/0014). Every call carries the in-memory access
 * token; a 401 triggers one refresh from the httpOnly cookie and one retry. Errors become `ApiError` with the
 * server's `detail` text, so pages show the backend's own words (four-eyes, expired approval, ...). A network
 * failure is `ApiError(0, ...)` and, like a gateway error, is reported to `onReachable(false)` for the offline
 * banner.
 */
import type { AgentStep } from "@/lib/contracts/types";

import { createApiClient } from "./client";
import {
  ApiError,
  type AlertQuery,
  type MessageQuery,
  type Page,
  type SentinelApi,
} from "./sentinel";

export interface HttpApiOptions {
  baseUrl: string;
  getAccessToken: () => string | null;
  /** Gets a new access token (from the refresh cookie); false when the session is gone. */
  refresh: () => Promise<boolean>;
  /** Called with false when the backend cannot be reached, and with true once it answers again. */
  onReachable?: (reachable: boolean) => void;
  fetch?: typeof globalThis.fetch;
}

export const UNREACHABLE = "The backend could not be reached.";

/** FastAPI's `detail`: a string, or a list of validation errors. */
export function detailText(body: unknown, status: number): string {
  const detail =
    body && typeof body === "object" && "detail" in body
      ? (body as { detail: unknown }).detail
      : body;
  if (typeof detail === "string" && detail) return detail;
  if (Array.isArray(detail)) {
    const msgs = detail
      .map((d) =>
        d && typeof d === "object" && "msg" in d ? String((d as { msg: unknown }).msg) : "",
      )
      .filter(Boolean);
    if (msgs.length > 0) return msgs.join("; ");
  }
  return `HTTP ${status}`;
}

/**
 * A gateway in front of a stopped backend answers 502-504 with its own page: that counts as unreachable. The
 * backend's own 503s ("PCAP storage not configured", "the agent is not running") carry FastAPI's `detail` and
 * mean the backend is up, so they must not raise the offline banner.
 */
export function fromGateway(status: number, body: unknown): boolean {
  if (status < 502 || status > 504) return false;
  return !(body && typeof body === "object" && "detail" in body);
}

interface Result<T> {
  data?: T;
  error?: unknown;
  response: Response;
}

export function createHttpApi(options: HttpApiOptions): SentinelApi {
  const client = createApiClient({
    baseUrl: options.baseUrl,
    getAccessToken: options.getAccessToken,
    ...(options.fetch ? { fetch: options.fetch } : {}),
  });
  let reachable = true;
  const setReachable = (ok: boolean) => {
    if (ok !== reachable) {
      reachable = ok;
      options.onReachable?.(ok);
    }
  };

  /** Runs a request; after a 401 refreshes once and retries; unwraps the body or throws `ApiError`. */
  async function call<T>(request: () => Promise<Result<T>>): Promise<T> {
    let result: Result<T>;
    try {
      result = await request();
      if (result.response.status === 401 && (await options.refresh())) result = await request();
    } catch (e) {
      if (e instanceof ApiError) throw e;
      setReachable(false);
      throw new ApiError(0, UNREACHABLE);
    }
    const { status } = result.response;
    setReachable(!fromGateway(status, result.error));
    if (result.error !== undefined || result.data === undefined) {
      throw new ApiError(status, detailText(result.error, status));
    }
    return result.data;
  }

  const page = <T>(p: { items: T[]; next_cursor?: string | null }): Page<T> => ({
    items: p.items,
    next_cursor: p.next_cursor ?? null,
  });

  return {
    kind: "live",

    async listAlerts(q: AlertQuery = {}) {
      return page(await call(() => client.GET("/api/alerts", { params: { query: q } })));
    },
    getAlert(alertId) {
      return call(() =>
        client.GET("/api/alerts/{alert_id}", { params: { path: { alert_id: alertId } } }),
      );
    },
    alertEvidence(alertId) {
      return call(() =>
        client.GET("/api/alerts/{alert_id}/evidence", { params: { path: { alert_id: alertId } } }),
      );
    },
    setAlertStatus(alertId, status, reason) {
      return call(() =>
        client.PATCH("/api/alerts/{alert_id}", {
          params: { path: { alert_id: alertId } },
          body: { status, reason },
        }),
      );
    },

    async listRuns(q = {}) {
      return page(await call(() => client.GET("/api/agent/runs", { params: { query: q } })));
    },
    async runSteps(runId) {
      const steps = await call(() =>
        client.GET("/api/agent/runs/{run_id}/steps", { params: { path: { run_id: runId } } }),
      );
      // The backend validates every step against contracts/agent_step.schema.json before storing it.
      return steps as unknown as AgentStep[];
    },
    chat(body) {
      return call(() => client.POST("/api/agent/chat", { body }));
    },

    async listApprovals(q = {}) {
      return page(await call(() => client.GET("/api/approvals", { params: { query: q } })));
    },
    requestApproval(alertId, reason) {
      return call(() => client.POST("/api/approvals", { body: { alert_id: alertId, reason } }));
    },
    approve(approvalId, reason) {
      return call(() =>
        client.POST("/api/approvals/{approval_id}/approve", {
          params: { path: { approval_id: approvalId } },
          body: { reason },
        }),
      );
    },
    reject(approvalId, reason, alertStatus) {
      return call(() =>
        client.POST("/api/approvals/{approval_id}/reject", {
          params: { path: { approval_id: approvalId } },
          // The backend defaults to "open"; sent explicitly because the generated type requires it.
          body: { reason, alert_status: alertStatus ?? "open" },
        }),
      );
    },

    async listBlocks(q = {}) {
      return page(await call(() => client.GET("/api/blocks", { params: { query: q } })));
    },
    renewBlock(blockId, reason, minutes) {
      return call(() =>
        client.POST("/api/blocks/{block_id}/renew", {
          params: { path: { block_id: blockId } },
          body: minutes === undefined ? { reason } : { reason, minutes },
        }),
      );
    },
    unblock(blockId, reason) {
      return call(() =>
        client.POST("/api/blocks/{block_id}/unblock", {
          params: { path: { block_id: blockId } },
          body: { reason },
        }),
      );
    },

    async listReports(q = {}) {
      return page(await call(() => client.GET("/api/reports", { params: { query: q } })));
    },
    getReport(reportId) {
      return call(() =>
        client.GET("/api/reports/{report_id}", { params: { path: { report_id: reportId } } }),
      );
    },

    async listMessages(q: MessageQuery = {}) {
      return page(await call(() => client.GET("/api/messages", { params: { query: q } })));
    },
    getMessage(msgId) {
      return call(() =>
        client.GET("/api/messages/{msg_id}", { params: { path: { msg_id: msgId } } }),
      );
    },
    trafficStats(q) {
      return call(() => client.GET("/api/stats/traffic", { params: { query: q } }));
    },
    listPcaps(prefix) {
      return call(() =>
        client.GET("/api/pcaps", { params: { query: prefix === undefined ? {} : { prefix } } }),
      );
    },
    pcapUrl(objectName) {
      return call(() =>
        client.GET("/api/pcaps/url", { params: { query: { object_name: objectName } } }),
      );
    },

    listComponents() {
      return call(() => client.GET("/api/components"));
    },
    getComponent(componentId) {
      return call(() =>
        client.GET("/api/components/{component_id}", {
          params: { path: { component_id: componentId } },
        }),
      );
    },
    componentShap(componentId) {
      return call(() =>
        client.GET("/api/components/{component_id}/shap", {
          params: { path: { component_id: componentId } },
        }),
      );
    },
    listDemoScenarios() {
      return call(() => client.GET("/api/demo/scenarios"));
    },
    currentDemoRun() {
      // JSON `null` before the first run since the backend started.
      return call(() => client.GET("/api/demo/runs/current"));
    },
    runDemo(scenarioId, reason) {
      return call(() =>
        client.POST("/api/demo/scenarios/{scenario_id}/run", {
          params: { path: { scenario_id: scenarioId } },
          body: { reason },
        }),
      );
    },
  };
}
