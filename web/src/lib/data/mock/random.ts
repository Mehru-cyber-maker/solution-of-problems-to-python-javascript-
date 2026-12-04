/** Deterministic helpers for the mock feed: the same seed always yields the same IDs and values. */

/** Park–Miller minimal standard generator; returns floats in [0, 1). */
export function seededRandom(seed: number): () => number {
  let s = Math.abs(Math.trunc(seed)) % 2147483647 || 1;
  return () => {
    s = (s * 16807) % 2147483647;
    return (s - 1) / 2147483646;
  };
}

/** A UUID-shaped (version 4 layout) ID derived from a seed, matching the contracts' uuid pattern. */
export function seededUuid(seed: number): string {
  const rnd = seededRandom(seed * 7919 + 17);
  const hex = Array.from({ length: 32 }, () => Math.floor(rnd() * 16).toString(16));
  hex[12] = "4";
  hex[16] = ((Number.parseInt(hex[16] ?? "0", 16) & 0x3) | 0x8).toString(16);
  const s = hex.join("");
  return `${s.slice(0, 8)}-${s.slice(8, 12)}-${s.slice(12, 16)}-${s.slice(16, 20)}-${s.slice(20)}`;
}
