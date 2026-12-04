/**
 * Typed REST client for the Sentinel API.
 *
 * `schema.d.ts` is generated from the backend's OpenAPI document (`openapi.json`, exported with
 * `python -m app openapi`); regenerate both with `make api-client` from the repo root. CI fails when
 * either is stale, so request and response types always match the running API.
 */
import createClient, { type Middleware } from "openapi-fetch";

import type { Readable } from "openapi-typescript-helpers";

import type { components, paths } from "./schema";

export type { components, paths };
export type Schemas = components["schemas"];
/**
 * A schema as the client returns it. openapi-fetch maps response bodies through `Readable`, which
 * turns tuples into arrays (e.g. `shap_top_features: [string, number][]` becomes
 * `(string | number)[][]`); these aliases match `client.GET(...)` results exactly.
 */
export type Returned<Name extends keyof Schemas> = Readable<Schemas[Name]>;
export type AlertOut = Returned<"AlertOut">;
export type ApprovalOut = Returned<"ApprovalOut">;
export type IncidentOut = Returned<"IncidentOut">;
export type ReportOut = Returned<"ReportOut">;
export type TokenOut = Returned<"TokenOut">;
export type TrafficStats = Returned<"TrafficStats">;
export type UserOut = Returned<"UserOut">;
export type WsMessage = Returned<"WsMessage">;

/** `/ws/live` authentication (ADR-0006): the token travels as a subprotocol, never in the URL. */
export const LIVE_SUBPROTOCOL = "dronenet.v1";
export const LIVE_TOKEN_PREFIX = "bearer.";
/** Close code the server uses when the access token expires: refresh, then reconnect. */
export const LIVE_CLOSE_UNAUTHORIZED = 4401;

export function liveProtocols(accessToken: string): string[] {
  return [LIVE_SUBPROTOCOL, `${LIVE_TOKEN_PREFIX}${accessToken}`];
}

export interface ApiClientOptions {
  baseUrl: string;
  /** Current access token (≤ 15 min); omitted or null sends no Authorization header. */
  getAccessToken?: () => string | null | undefined;
  /** For tests and server components. */
  fetch?: typeof globalThis.fetch;
}

export function bearerAuth(getAccessToken: () => string | null | undefined): Middleware {
  return {
    onRequest({ request }) {
      const token = getAccessToken();
      if (token) {
        request.headers.set("Authorization", `Bearer ${token}`);
      }
      return request;
    },
  };
}

export function createApiClient(options: ApiClientOptions) {
  const client = createClient<paths>(
    options.fetch === undefined
      ? { baseUrl: options.baseUrl }
      : { baseUrl: options.baseUrl, fetch: options.fetch },
  );
  if (options.getAccessToken !== undefined) {
    client.use(bearerAuth(options.getAccessToken));
  }
  return client;
}

export type ApiClient = ReturnType<typeof createApiClient>;
