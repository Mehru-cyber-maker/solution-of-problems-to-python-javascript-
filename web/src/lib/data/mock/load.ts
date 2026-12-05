/**
 * Synthetic extra traffic for performance tests of the 3D airspace (`?load=N`, mock mode only; ADR-0012).
 * The mock flight is about 85 msg/s, far below what fills 5,000 particles, so this adds N msg/s of copies of
 * the drones' own telemetry. It only changes what the browser displays: nothing is sent anywhere.
 */
import type { DataSource, MessageEnvelope, WsFrame } from "../types";

export const MAX_SYNTHETIC_LOAD = 20_000;
/** Stream-ID suffixes from here on are synthetic (the timeline's own suffixes stay far below). */
export const SYNTHETIC_ID_BASE = 1_000;

export function parseLoad(search: string): number {
  const n = Number(new URLSearchParams(search).get("load"));
  return Number.isFinite(n) && n > 0 ? Math.min(MAX_SYNTHETIC_LOAD, Math.round(n)) : 0;
}

export function withSyntheticLoad(
  source: DataSource,
  ratePerS: number,
  now: () => number = () => Date.now(),
): DataSource {
  if (ratePerS <= 0) return source;
  return {
    kind: source.kind,
    start({ onFrame, onState }) {
      const templates: MessageEnvelope[] = [];
      let last: number | null = null;
      let carry = 0;
      let k = 0;
      return source.start({
        onState,
        onFrame: (frame: WsFrame) => {
          for (const m of frame.messages) {
            if (m.msg.direction === "drone_to_gcs" && m.msg.sys_id === m.msg.drone_id) {
              templates.push(m);
              if (templates.length > 64) templates.shift();
            }
          }
          const t = now();
          const dt = last === null ? 100 : Math.min(1_000, t - last);
          last = t;
          carry += (ratePerS * dt) / 1000;
          const n = Math.floor(carry);
          carry -= n;
          if (n === 0 || templates.length === 0) {
            onFrame(frame);
            return;
          }
          const extra: MessageEnvelope[] = [];
          for (let i = 0; i < n; i++) {
            const tpl = templates[(k + i) % templates.length];
            if (!tpl) continue;
            const ms = Math.floor(t - dt + (dt * i) / n);
            extra.push({
              id: `${ms}-${SYNTHETIC_ID_BASE + ((k + i) % 1_000_000)}`,
              msg: { ...tpl.msg, ts: ms / 1000 },
            });
          }
          k += n;
          onFrame({ ...frame, messages: frame.messages.concat(extra) });
        },
      });
    },
  };
}
