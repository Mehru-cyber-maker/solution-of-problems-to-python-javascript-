import { describe, expect, it } from "vitest";

import { parseDataSource, parseMaxParticles, readPublicConfig } from "./config";

describe("public config", () => {
  it("defaults to mock data so the UI demos without a backend", () => {
    expect(parseDataSource(undefined)).toBe("mock");
    expect(parseDataSource("LIVE")).toBe("mock");
    expect(parseDataSource("live")).toBe("live");
  });

  it("caps particles at 5000 unless a positive integer is given", () => {
    expect(parseMaxParticles(undefined)).toBe(5000);
    expect(parseMaxParticles("-3")).toBe(5000);
    expect(parseMaxParticles("2.5")).toBe(5000);
    expect(parseMaxParticles("800")).toBe(800);
  });

  it("reads every public variable", () => {
    expect(
      readPublicConfig({
        NEXT_PUBLIC_DATA_SOURCE: "live",
        NEXT_PUBLIC_API_URL: "http://api:8000",
        NEXT_PUBLIC_WS_URL: "ws://api:8000/ws/live",
        NEXT_PUBLIC_MAX_PARTICLES: "1000",
      }),
    ).toEqual({
      dataSource: "live",
      apiUrl: "http://api:8000",
      wsUrl: "ws://api:8000/ws/live",
      maxParticles: 1000,
    });
  });
});
