import type { Role } from "./types";

export interface NavItem {
  href: string;
  label: string;
  icon: "overview" | "airspace" | "graph" | "alerts" | "forensics" | "reports" | "anatomy";
  /** Roles that may open the page. Pages not listed anywhere are denied (deny by default). */
  roles: readonly Role[];
  /** Phase that builds the page; pages from later phases show a placeholder. */
  phase: "8a" | "8b" | "8c" | "8d";
  description: string;
}

/** Phases whose pages are built; the others still show a placeholder and a phase badge in the sidebar. */
export const BUILT_PHASES: readonly NavItem["phase"][] = ["8a", "8b", "8c", "8d"];

export const isBuilt = (item: Pick<NavItem, "phase">) => BUILT_PHASES.includes(item.phase);

const ALL: readonly Role[] = ["admin", "analyst"];

/** Every signed-in page (FR-51). The landing page and /login are public. */
export const NAV: readonly NavItem[] = [
  {
    href: "/overview",
    label: "Overview",
    icon: "overview",
    roles: ALL,
    phase: "8a",
    description: "Live counters, recent alerts and the latest investigation.",
  },
  {
    href: "/airspace",
    label: "Live airspace",
    icon: "airspace",
    roles: ALL,
    phase: "8b",
    description: "Drones, the ground station and every packet in a live 3D scene.",
  },
  {
    href: "/graph",
    label: "Network graph",
    icon: "graph",
    roles: ALL,
    phase: "8c",
    description: "Who talks to whom, as a 3D force graph with flagged nodes.",
  },
  {
    href: "/alerts",
    label: "Alerts",
    icon: "alerts",
    roles: ALL,
    phase: "8c",
    description: "Alert cards with SHAP bars and the Sentinel agent's reasoning.",
  },
  {
    href: "/forensics",
    label: "Forensics",
    icon: "forensics",
    roles: ALL,
    phase: "8c",
    description: "Scrub a past session and replay it in the 3D airspace.",
  },
  {
    href: "/reports",
    label: "Reports",
    icon: "reports",
    roles: ALL,
    phase: "8c",
    description: "Incident reports with citations, exportable as PDF.",
  },
  {
    href: "/anatomy",
    label: "Drone anatomy",
    icon: "anatomy",
    roles: ALL,
    phase: "8d",
    description: "Hardware components, their threats, detection and mitigations.",
  },
];

/** Deny by default: a path is allowed only when a nav entry covers it and lists the role. */
export function canAccess(pathname: string, role: Role | null | undefined): boolean {
  if (!role) return false;
  const item = NAV.find((n) => pathname === n.href || pathname.startsWith(`${n.href}/`));
  return item ? item.roles.includes(role) : false;
}

export function navFor(role: Role): NavItem[] {
  return NAV.filter((n) => n.roles.includes(role));
}

/** Only same-site paths are followed after login (no open redirect). */
export function safeNext(next: string | null | undefined, fallback = "/overview"): string {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\"))
    return fallback;
  return next;
}
