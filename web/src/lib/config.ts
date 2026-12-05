/** Public runtime config. The UI must run fully on mock data (CLAUDE.md "3D UI rules"). */

export type DataSource = "mock" | "live";

export interface PublicConfig {
  dataSource: DataSource;
  apiUrl: string;
  wsUrl: string;
  maxParticles: number;
}

const DEFAULT_MAX_PARTICLES = 5000;

type Env = Record<string, string | undefined>;

/** Anything other than an explicit "live" falls back to mock, so a demo never needs the backend. */
export function parseDataSource(value: string | undefined): DataSource {
  return value === "live" ? "live" : "mock";
}

export function parseMaxParticles(value: string | undefined): number {
  const n = Number(value);
  return Number.isInteger(n) && n > 0 ? n : DEFAULT_MAX_PARTICLES;
}

export function readPublicConfig(env: Env): PublicConfig {
  return {
    dataSource: parseDataSource(env.NEXT_PUBLIC_DATA_SOURCE),
    apiUrl: env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000",
    wsUrl: env.NEXT_PUBLIC_WS_URL ?? "ws://localhost:8000/ws/live",
    maxParticles: parseMaxParticles(env.NEXT_PUBLIC_MAX_PARTICLES),
  };
}
