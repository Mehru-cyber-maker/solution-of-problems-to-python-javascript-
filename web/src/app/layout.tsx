import type { Metadata, Viewport } from "next";
import { Inter, JetBrains_Mono, Space_Grotesk } from "next/font/google";
import type { ReactNode } from "react";

import { PerfOverlay } from "@/components/dev/PerfOverlay";
import { AuthProvider } from "@/lib/auth/AuthProvider";

import "./globals.css";

const inter = Inter({ subsets: ["latin"], variable: "--font-inter", display: "swap" });
const display = Space_Grotesk({
  subsets: ["latin"],
  variable: "--font-space-grotesk",
  display: "swap",
});
const mono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-jetbrains-mono",
  display: "swap",
});

export const metadata: Metadata = {
  title: { default: "DroneNet Sentinel", template: "%s · DroneNet Sentinel" },
  description:
    "Sentinel sits inline between simulated drones and their ground station, detects MAVLink attacks in under 500 ms, " +
    "has an AI analyst explain each one with cited evidence, and blocks the attacker only after a human approves.",
};

export const viewport: Viewport = {
  themeColor: "#060a12",
  colorScheme: "dark",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className={`${inter.variable} ${display.variable} ${mono.variable}`}>
      <body>
        <AuthProvider>{children}</AuthProvider>
        <PerfOverlay />
      </body>
    </html>
  );
}
