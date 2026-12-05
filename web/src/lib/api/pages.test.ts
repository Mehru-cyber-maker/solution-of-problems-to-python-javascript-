import { describe, expect, it } from "vitest";

import { collectPages } from "@/lib/api/pages";
import type { Page } from "@/lib/api/sentinel";

/** A fake paged API over `n` numbers, `size` per page; records the cursors it was asked for. */
function paged(n: number, size: number) {
  const asked: (string | undefined)[] = [];
  const fetchPage = async (cursor: string | undefined): Promise<Page<number>> => {
    asked.push(cursor);
    const start = cursor ? Number(cursor) : 0;
    const items = Array.from({ length: Math.min(size, n - start) }, (_, i) => start + i);
    const next = start + size < n ? String(start + size) : null;
    return { items, next_cursor: next };
  };
  return { fetchPage, asked };
}

describe("collectPages", () => {
  it("follows the cursor to the last page", async () => {
    const api = paged(1_234, 500);
    const out = await collectPages(api.fetchPage, 5_000);
    expect(out.truncated).toBe(false);
    expect(out.items).toHaveLength(1_234);
    expect(out.items.at(-1)).toBe(1_233);
    expect(api.asked).toEqual([undefined, "500", "1000"]);
  });

  it("is not truncated when one page holds everything", async () => {
    const out = await collectPages(paged(120, 500).fetchPage, 5_000);
    expect(out).toEqual({ items: Array.from({ length: 120 }, (_, i) => i), truncated: false });
  });

  it("stops at the bound and says so when the API has more", async () => {
    const api = paged(10_000, 500);
    const out = await collectPages(api.fetchPage, 1_200);
    expect(out.truncated).toBe(true);
    expect(out.items).toHaveLength(1_200);
    expect(api.asked).toHaveLength(3); // never fetches past the bound
  });

  it("is not truncated when the bound falls exactly on the last page", async () => {
    const out = await collectPages(paged(1_000, 500).fetchPage, 1_000);
    expect(out.truncated).toBe(false);
    expect(out.items).toHaveLength(1_000);
  });
});
