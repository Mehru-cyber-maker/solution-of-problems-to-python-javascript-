import type { Alert } from "@/lib/contracts/types";
import type { ConnectionState } from "@/lib/data/types";

import type { Tone } from "./Badge";
import type { IconName } from "./Icon";

export const ATTACK_LABEL: Record<Alert["attack_type"], string> = {
  normal: "Normal",
  command_injection: "Command injection",
  replay: "Replay",
  flooding: "Flooding",
  spoofed_sysid: "Spoofed system ID",
  gps_tampering: "GPS tampering",
  param_tampering: "Parameter tampering",
  mission_tampering: "Mission tampering",
  telemetry_tampering: "Telemetry tampering",
};

export const STATUS: Record<Alert["status"], { label: string; tone: Tone; icon: IconName }> = {
  open: { label: "Open", tone: "malicious", icon: "warning" },
  investigating: { label: "Investigating", tone: "warning", icon: "airspace" },
  awaiting_approval: { label: "Awaiting approval", tone: "warning", icon: "shield" },
  resolved: { label: "Resolved", tone: "good", icon: "check" },
  dismissed: { label: "Dismissed", tone: "neutral", icon: "close" },
};

export const CONNECTION: Record<ConnectionState, { label: string; tone: Tone; icon: IconName }> = {
  idle: { label: "Idle", tone: "neutral", icon: "pause" },
  connecting: { label: "Connecting", tone: "warning", icon: "plug" },
  open: { label: "Live", tone: "good", icon: "dot" },
  reconnecting: { label: "Reconnecting", tone: "warning", icon: "plug" },
  closed: { label: "Offline", tone: "malicious", icon: "close" },
  unauthorized: { label: "Signed out", tone: "malicious", icon: "user" },
};
