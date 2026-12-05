import { describe, expect, it } from "vitest";

import { UNREACHABLE, createHttpApi, detailText, fromGateway } from "./http";
import { ApiError } from "./sentinel";

type Handler = (req: Request) => Response | Promise<Response>;

function fake(handler: Handler) {
  const calls: Request[] = [];
  const fetchFn = (async (input: Request | string | URL, init?: RequestInit) => {
    const req = input instanceof Request ? input : new Request(input, init);
    calls.push(req);
    return handler(req);
  }) as typeof fetch;
  return { calls, fetchFn };
}

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

function api(handler: Handler, refresh = async () => true) {
  const { calls, fetchFn } = fake(handler);
  let token = "t1";
  const reach: boolean[] = [];
  const client = createHttpApi({
    baseUrl: "http://api.test",
    getAccessToken: () => token,
    refresh: async () => {
      token = "t2";
      return refresh();
    },
    onReachable: (ok) => reach.push(ok),
    fetch: fetchFn,
  });
  return { client, calls, reach };
}

describe("HTTP SentinelApi", () => {
  it("sends the bearer token and the query, and maps pages", async () => {
    const { client, calls } = api(() => json(200, { items: [], next_cursor: null }));
    const page = await client.listAlerts({ status: "open", limit: 10 });
    expect(page).toEqual({ items: [], next_cursor: null });
    const url = new URL(calls[0]?.url ?? "");
    expect(url.pathname).toBe("/api/alerts");
    expect(url.searchParams.get("status")).toBe("open");
    expect(url.searchParams.get("limit")).toBe("10");
    expect(calls[0]?.headers.get("authorization")).toBe("Bearer t1");
  });

  it("refreshes once after a 401 and retries with the new token", async () => {
    const { client, calls } = api((req) =>
      req.headers.get("authorization") === "Bearer t2"
        ? json(200, { items: [{ id: "r" }], next_cursor: "c" })
        : json(401, { detail: "token expired" }),
    );
    const page = await client.listReports();
    expect(page.next_cursor).toBe("c");
    expect(calls).toHaveLength(2);
  });

  it("gives up when the refresh fails: the 401 surfaces", async () => {
    const { client, calls } = api(
      () => json(401, { detail: "invalid credentials" }),
      async () => false,
    );
    await expect(client.getAlert("a")).rejects.toMatchObject({ status: 401 });
    expect(calls).toHaveLength(1);
  });

  it("keeps the backend's detail text (four-eyes, validation)", async () => {
    const { client, calls } = api(() =>
      json(403, { detail: "four-eyes rule: you requested this block" }),
    );
    const err = await client.approve("ap", "looks right").catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 403, detail: "four-eyes rule: you requested this block" });
    expect(calls[0]?.method).toBe("POST");
    expect(new URL(calls[0]?.url ?? "").pathname).toBe("/api/approvals/ap/approve");
    expect(await calls[0]?.json()).toEqual({ reason: "looks right" });
    expect(detailText({ detail: [{ msg: "reason too short" }, { msg: "bad status" }] }, 422)).toBe(
      "reason too short; bad status",
    );
    expect(detailText("", 500)).toBe("HTTP 500");
  });

  it("reads components and runs a demo with only a reason in the body", async () => {
    const { client, calls } = api((req) => {
      const path = new URL(req.url).pathname;
      if (path === "/api/demo/runs/current") return json(200, null);
      if (path === "/api/demo/scenarios/gps_tampering/run") return json(202, { run_id: "r" });
      return json(200, []);
    });
    expect(await client.currentDemoRun()).toBeNull();
    expect(await client.runDemo("gps_tampering", "Show the examiner")).toEqual({ run_id: "r" });
    expect(await calls[1]?.json()).toEqual({ reason: "Show the examiner" });
    await client.listComponents();
    await client.getComponent("cmp_gnss");
    await client.componentShap("cmp_gnss");
    expect(calls.slice(2).map((c) => new URL(c.url).pathname)).toEqual([
      "/api/components",
      "/api/components/cmp_gnss",
      "/api/components/cmp_gnss/shap",
    ]);
  });

  it("sends reject with the alert status (open by default)", async () => {
    const { client, calls } = api(() => json(200, { approval: {}, block: null }));
    await client.reject("ap", "not an attack", "dismissed");
    await client.reject("ap", "not sure");
    expect(await calls[0]?.json()).toEqual({ reason: "not an attack", alert_status: "dismissed" });
    expect(await calls[1]?.json()).toEqual({ reason: "not sure", alert_status: "open" });
  });

  it("reports the backend unreachable on a network error or a gateway error, and back", async () => {
    let mode: "down" | "gateway" | "up" = "down";
    const { client, reach } = api(() => {
      if (mode === "down") throw new TypeError("Failed to fetch");
      return mode === "gateway"
        ? new Response("<html>502 Bad Gateway</html>", { status: 502 })
        : json(200, []);
    });
    await expect(client.listPcaps()).rejects.toMatchObject({ status: 0, detail: UNREACHABLE });
    mode = "gateway";
    await expect(client.listPcaps()).rejects.toMatchObject({ status: 502 });
    mode = "up";
    expect(await client.listPcaps()).toEqual([]);
    expect(reach).toEqual([false, true]);
  });

  it("does not report the backend's own 503 (no PCAP storage) as unreachable", async () => {
    const { client, reach } = api(() => json(503, { detail: "PCAP storage not configured" }));
    await expect(client.listPcaps()).rejects.toMatchObject({
      status: 503,
      detail: "PCAP storage not configured",
    });
    expect(reach).toEqual([]);
    expect(fromGateway(504, "gateway timeout")).toBe(true);
    expect(fromGateway(500, "boom")).toBe(false);
  });
});
