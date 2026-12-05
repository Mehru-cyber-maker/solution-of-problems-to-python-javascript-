import type { Metadata } from "next";

import { PlannedPage } from "@/components/shell/PlannedPage";

export const metadata: Metadata = { title: "Live airspace" };

export default function Page() {
  return <PlannedPage href="/airspace" />;
}
