/**
 * What the in-browser mock backend changes in the mock feed (ADR-0013). The real backend writes approved
 * blocks to `mav:control` and the sensor drops the blocked sender's frames; here the mock server hands the
 * same information to the feed (which runs in the Web Worker), so approving a block visibly stops the attack.
 * Status changes and chat steps reach the page the same way the backend's would: through the live feed.
 */
import type { AgentStep, Alert } from "../types";
import type { TimelinePolicy } from "./timeline";

/** A sender the sensor drops from `from` until `to` (epoch ms). */
export interface BlockWindow {
  ip: string;
  port: number;
  sysId: number;
  from: number;
  to: number;
}

export interface MockOverlay {
  blocks: BlockWindow[];
  /** Status a person set, by alert ID, and when (epoch ms). */
  overrides: Record<string, { status: Alert["status"]; at: number }>;
}

/** Records the mock backend publishes now, as if they had come through Redis to `/ws/live`. */
export interface MockInjection {
  alerts: Alert[];
  agent_steps: AgentStep[];
}

/** How the mock server reaches the feed: directly on the main thread, or by message to the worker. */
export interface MockLink {
  setOverlay(overlay: MockOverlay): void;
  inject(injection: MockInjection): void;
}

export const EMPTY_OVERLAY: MockOverlay = { blocks: [], overrides: {} };

export function overlayPolicy(overlay: MockOverlay): TimelinePolicy {
  return {
    blocked: (ip, port, sysId, at) =>
      overlay.blocks.some(
        (b) => b.ip === ip && b.port === port && b.sysId === sysId && at >= b.from && at < b.to,
      ),
    override: (alertId) => overlay.overrides[alertId],
  };
}

/** The feed side of the link: holds the overlay and queues injections until the next frame. */
export class MockControl implements MockLink {
  private overlay: MockOverlay = EMPTY_OVERLAY;
  private queue: MockInjection = { alerts: [], agent_steps: [] };
  private current: TimelinePolicy = overlayPolicy(EMPTY_OVERLAY);

  setOverlay(overlay: MockOverlay): void {
    this.overlay = overlay;
    this.current = overlayPolicy(overlay);
  }

  inject(injection: MockInjection): void {
    this.queue.alerts.push(...injection.alerts);
    this.queue.agent_steps.push(...injection.agent_steps);
  }

  policy(): TimelinePolicy {
    return this.current;
  }

  /** Everything injected since the last call. */
  drain(): MockInjection {
    const out = this.queue;
    this.queue = { alerts: [], agent_steps: [] };
    return out;
  }

  snapshot(): MockOverlay {
    return this.overlay;
  }
}
