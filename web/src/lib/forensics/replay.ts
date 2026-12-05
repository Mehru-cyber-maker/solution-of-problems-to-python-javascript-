/**
 * Forensics replay (FR-55): a recorded window of messages and alerts played back as `/ws/live` frames at
 * 0.5×–8×, so the same airspace model and scene as the live page can show it. Times are epoch ms.
 */
import type { AgentStep, Alert, DataSource, MessageEnvelope, WsFrame } from "@/lib/data/types";

export const SPEEDS = [0.5, 1, 2, 4, 8] as const;
export type Speed = (typeof SPEEDS)[number];
export const REPLAY_FRAME_MS = 100;

/** Replay time: moves at `speed` while playing, stops at the end of the window. */
export class ReplayClock {
  private anchorReal: number;
  private anchorPos: number;
  private playingNow = false;
  private speedNow: Speed = 1;

  constructor(
    readonly startMs: number,
    readonly endMs: number,
    private readonly real: () => number = () => Date.now(),
  ) {
    this.anchorReal = real();
    this.anchorPos = startMs;
  }

  get playing(): boolean {
    return this.playingNow && this.position() < this.endMs;
  }

  get speed(): Speed {
    return this.speedNow;
  }

  position(): number {
    if (!this.playingNow) return this.anchorPos;
    const p = this.anchorPos + (this.real() - this.anchorReal) * this.speedNow;
    return Math.min(this.endMs, p);
  }

  private reanchor(pos = this.position()) {
    this.anchorPos = Math.min(this.endMs, Math.max(this.startMs, pos));
    this.anchorReal = this.real();
  }

  play(): void {
    if (this.position() >= this.endMs) this.reanchor(this.startMs);
    else this.reanchor();
    this.playingNow = true;
  }

  pause(): void {
    this.reanchor();
    this.playingNow = false;
  }

  setSpeed(speed: Speed): void {
    this.reanchor();
    this.speedNow = speed;
  }

  seek(pos: number): void {
    this.reanchor(pos);
  }
}

/** First index whose time is > t (the arrays are sorted by time). */
function after<T>(items: readonly T[], t: number, at: (x: T) => number): number {
  let lo = 0;
  let hi = items.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    const item = items[mid];
    if (item !== undefined && at(item) <= t) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

export interface ReplayOptions {
  now?: () => number;
  every?: (fn: () => void, ms: number) => () => void;
}

/**
 * Frames of the window from the clock's current position on. Alerts are replayed as they were raised (status
 * `open`), so the attacker is flagged the way it was at the time, whatever happened to the alert later; agent
 * steps arrive at the time they were taken.
 */
export function createReplaySource(
  messages: readonly MessageEnvelope[],
  alerts: readonly Alert[],
  steps: readonly AgentStep[],
  clock: ReplayClock,
  options: ReplayOptions = {},
): DataSource {
  const every =
    options.every ??
    ((fn: () => void, ms: number) => {
      const h = globalThis.setInterval(fn, ms);
      return () => globalThis.clearInterval(h);
    });
  const msgAt = (m: MessageEnvelope) => m.msg.ts * 1000;
  const alertAt = (a: Alert) => a.ts * 1000;
  const stepAt = (st: AgentStep) => st.ts * 1000;
  return {
    kind: "mock",
    start({ onFrame, onState }) {
      let last = clock.position();
      let mi = after(messages, last, msgAt);
      let ai = after(alerts, last, alertAt);
      let si = after(steps, last, stepAt);
      let seq = 0;
      onState("open");
      const stop = every(() => {
        const t = clock.position();
        if (t <= last) return;
        const end = after(messages, t, msgAt);
        const aend = after(alerts, t, alertAt);
        const send = after(steps, t, stepAt);
        const frame: WsFrame = {
          type: "batch",
          seq: seq++,
          messages: messages.slice(mi, end),
          alerts: alerts.slice(ai, aend).map((a) => ({ ...a, status: "open" })),
          agent_steps: steps.slice(si, send),
          dropped: 0,
        };
        mi = end;
        ai = aend;
        si = send;
        last = t;
        onFrame(frame);
      }, REPLAY_FRAME_MS);
      return () => {
        stop();
        onState("closed");
      };
    },
  };
}

/** Messages per second over the window, for the scrubber's density strip. */
export function density(
  messages: readonly MessageEnvelope[],
  startMs: number,
  endMs: number,
  bins: number,
): number[] {
  const out = new Array<number>(bins).fill(0);
  const span = Math.max(1, endMs - startMs);
  for (const m of messages) {
    const i = Math.floor(((m.msg.ts * 1000 - startMs) / span) * bins);
    if (i >= 0 && i < bins) out[i] = (out[i] ?? 0) + 1;
  }
  return out;
}
