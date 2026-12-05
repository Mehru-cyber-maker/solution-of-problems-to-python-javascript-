import type { Metadata } from "next";

import { GraphView } from "@/components/graph/GraphView";

export const metadata: Metadata = { title: "Network graph" };

export default function Page() {
  return <GraphView />;
}
