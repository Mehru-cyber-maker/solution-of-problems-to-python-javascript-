import type { Page } from "@/lib/api/sentinel";

/** What `collectPages` gathered, and whether it stopped before the last page. */
export interface Collected<T> {
  items: T[];
  /** True when `maxItems` was reached and the API still had more: the caller must say so. */
  truncated: boolean;
}

/**
 * Follow `next_cursor` until the API has no more pages or `maxItems` items are in hand. The bound keeps a dense
 * recording from stalling the page; `truncated` reports it instead of cutting silently (review U-2).
 */
export async function collectPages<T>(
  fetchPage: (cursor: string | undefined) => Promise<Page<T>>,
  maxItems: number,
): Promise<Collected<T>> {
  const items: T[] = [];
  let cursor: string | undefined;
  for (;;) {
    const page = await fetchPage(cursor);
    items.push(...page.items);
    cursor = page.next_cursor ?? undefined;
    if (!cursor) return { items, truncated: false };
    if (items.length >= maxItems) return { items: items.slice(0, maxItems), truncated: true };
  }
}
