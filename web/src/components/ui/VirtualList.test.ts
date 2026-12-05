import { describe, expect, it } from "vitest";

import { visibleRange } from "./VirtualList";

describe("visibleRange", () => {
  it("renders the rows in view plus the overscan", () => {
    expect(visibleRange(0, 360, 36, 2_000, 6)).toEqual({ start: 0, end: 17 });
    expect(visibleRange(3_600, 360, 36, 2_000, 6)).toEqual({ start: 94, end: 117 });
  });

  it("stays inside the list", () => {
    expect(visibleRange(1e9, 360, 36, 50, 6)).toEqual({ start: 50, end: 50 });
    expect(visibleRange(-20, 360, 36, 5, 6)).toEqual({ start: 0, end: 5 });
    expect(visibleRange(0, 360, 36, 0)).toEqual({ start: 0, end: 0 });
  });

  it("keeps the DOM small for a long feed", () => {
    const { start, end } = visibleRange(20_000, 600, 36, 2_000);
    expect(end - start).toBeLessThanOrEqual(31);
  });
});
