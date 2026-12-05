import type { Metadata } from "next";
import { Suspense } from "react";

import { AlertsView } from "@/components/alerts/AlertsView";

export const metadata: Metadata = { title: "Alerts" };

export default function Page() {
  // The view reads its filters and selection from the URL (useSearchParams needs a Suspense boundary).
  return (
    <Suspense fallback={<p className="p-6 text-ink-muted">Loading alerts…</p>}>
      <AlertsView />
    </Suspense>
  );
}
