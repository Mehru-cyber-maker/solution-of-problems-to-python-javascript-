import type { Metadata } from "next";

import { AirspaceView } from "@/components/airspace/AirspaceView";

export const metadata: Metadata = { title: "Live airspace" };

export default function Page() {
  return <AirspaceView />;
}
