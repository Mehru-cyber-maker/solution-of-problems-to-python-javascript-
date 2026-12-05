import type { ReactNode } from "react";

import { Icon, type IconName } from "./Icon";

export type Tone = "normal" | "malicious" | "warning" | "good" | "neutral";

const TONE: Record<Tone, string> = {
  normal: "text-normal border-normal/40 bg-normal/10",
  malicious: "text-malicious border-malicious/40 bg-malicious/10",
  warning: "text-warning border-warning/40 bg-warning/10",
  good: "text-good border-good/40 bg-good/10",
  neutral: "text-ink-muted border-line bg-glass",
};

/** Status chip: always an icon and a text label, never colour alone (CLAUDE.md, NFR-25). */
export function Badge({
  tone,
  icon,
  children,
}: {
  tone: Tone;
  icon: IconName;
  children: ReactNode;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 py-0.5 text-xs font-medium ${TONE[tone]}`}
    >
      <Icon name={icon} width={14} height={14} />
      {children}
    </span>
  );
}
