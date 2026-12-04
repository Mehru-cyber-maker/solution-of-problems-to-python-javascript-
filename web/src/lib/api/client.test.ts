import { describe, expect, it } from "vitest";

import { createApiClient, liveProtocols, type AlertOut } from "./client";
import spec from "./openapi.json";

function recordingFetch(body: unknown, status = 200) {
  const requests: Request[] = [];
  const fetchFn = async (input: Request | string | URL, init?: RequestInit) => {
    const request = input instanceof Request ? input : new Request(input, init);
    requests.push(request);
    return new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  };
  return { requests, fetch: fetchFn as typeof globalThis.fetch };
}

describe("typed API client", () => {
  it("sends typed query parameters and the bearer token", async () => {
    const { requests, fetch } = recordingFetch({ items: [], next_cursor: null });
    const client = createApiClient({
      baseUrl: "http://api.test",
      getAccessToken: () => "token-123",
      fetch,
    });
    const { data, error } = await client.GET("/api/alerts", {
      params: { query: { status: "open", attack_type: "replay", limit: 5 } },
    });
    expect(error).toBeUndefined();
    const items: AlertOut[] = data?.items ?? [];
    expect(items).toEqual([]);
    const url = new URL(requests[0]?.url ?? "");
    expect(url.pathname).toBe("/api/alerts");
    expect(Object.fromEntries(url.searchParams)).toEqual({
      status: "open",
      attack_type: "replay",
      limit: "5",
    });
    expect(requests[0]?.headers.get("Authorization")).toBe("Bearer token-123");
  });

  it("sends no Authorization header without a token and surfaces API errors", async () => {
    const { requests, fetch } = recordingFetch({ detail: "not authenticated" }, 401);
    const client = createApiClient({ baseUrl: "http://api.test", fetch });
    const { data, error } = await client.GET("/api/auth/me");
    expect(data).toBeUndefined();
    expect(error).toEqual({ detail: "not authenticated" });
    expect(requests[0]?.headers.has("Authorization")).toBe(false);
  });

  it("puts the access token in the WebSocket subprotocol list, not the URL", () => {
    expect(liveProtocols("abc")).toEqual(["dronenet.v1", "bearer.abc"]);
  });

  it("is generated from the committed OpenAPI document", () => {
    expect(spec.info.title).toBe("DroneNet Sentinel API");
    expect(Object.keys(spec.paths)).toContain("/api/alerts/{alert_id}/evidence");
  });
});

// Compile-time checks: unknown paths and wrong parameter types do not type-check.
export function typeChecks(client: ReturnType<typeof createApiClient>) {
  // @ts-expect-error -- no such endpoint
  void client.GET("/api/does-not-exist");
  // @ts-expect-error -- limit is a number
  void client.GET("/api/messages", { params: { query: { limit: "many" } } });
}
