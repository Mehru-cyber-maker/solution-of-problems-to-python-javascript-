import { describe, expect, it } from "vitest";

import { offlineReason } from "./offline";

describe("offline banner state", () => {
  it("is never offline on mock data", () => {
    expect(offlineReason("mock", false, "closed")).toBeNull();
  });

  it("names the API first, then a lost feed; connecting is not offline", () => {
    expect(offlineReason("live", false, "open")).toBe("api");
    expect(offlineReason("live", true, "reconnecting")).toBe("feed");
    expect(offlineReason("live", true, "closed")).toBe("feed");
    expect(offlineReason("live", true, "connecting")).toBeNull();
    expect(offlineReason("live", true, "open")).toBeNull();
  });
});
