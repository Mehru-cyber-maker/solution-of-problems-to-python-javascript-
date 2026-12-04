import type { Metadata } from "next";

import { PlannedPage } from "@/components/shell/PlannedPage";

export const metadata: Metadata = { title: "Network graph" };

export default function Page() {
  return <PlannedPage href="/graph" />;
}
