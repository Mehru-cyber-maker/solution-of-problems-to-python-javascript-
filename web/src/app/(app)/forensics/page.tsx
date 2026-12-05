import type { Metadata } from "next";
import { Suspense } from "react";

import { ForensicsView } from "@/components/forensics/ForensicsView";

export const metadata: Metadata = { title: "Forensics" };

export default function Page() {
  return (
    <Suspense fallback={<p className="p-6 text-ink-muted">Loading forensics…</p>}>
      <ForensicsView />
    </Suspense>
  );
}
