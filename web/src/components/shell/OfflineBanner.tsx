"use client";

import { useOffline } from "@/lib/data/LiveProvider";

import { Icon } from "../ui/Icon";

const TEXT = {
  api: "The backend cannot be reached. The page shows the last data it loaded; approvals, status changes and chat wait until it is back.",
  feed: "The live feed lost its connection and is reconnecting. Alerts and packets may be behind; approvals, status changes and chat wait until it is back.",
} as const;

/** Live mode only: says when the dashboard is offline and why (the shell re-checks every few seconds). */
export function OfflineBanner() {
  const offline = useOffline();
  return (
    <div role="status" aria-live="polite" className="empty:hidden px-3 sm:px-4 lg:pl-0 lg:pr-3">
      {offline ? (
        <p
          className="mt-3 flex items-start gap-2 rounded-control border border-warning/50 bg-warning/10 px-3 py-2 text-sm text-ink"
          data-testid="offline-banner"
          data-reason={offline}
        >
          <Icon name="plug" width={18} height={18} className="mt-0.5 shrink-0 text-warning" />
          <span>
            <strong className="font-semibold">Offline.</strong> {TEXT[offline]}
          </span>
        </p>
      ) : null}
    </div>
  );
}
