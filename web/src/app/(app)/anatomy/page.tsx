import type { Metadata } from "next";
import { Suspense } from "react";

import { AnatomyView } from "@/components/anatomy/AnatomyView";

export const metadata: Metadata = { title: "Drone anatomy" };

export default function Page() {
  // The view reads its selection from the URL (useSearchParams needs a Suspense boundary).
  return (
    <Suspense fallback={<p className="p-6 text-ink-muted">Loading the drone…</p>}>
      <AnatomyView />
    </Suspense>
  );
}
