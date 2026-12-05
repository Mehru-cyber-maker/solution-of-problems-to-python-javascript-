"use client";

import { usePathname, useRouter } from "next/navigation";

import { useAuth } from "@/lib/auth/AuthProvider";
import { NAV } from "@/lib/auth/roles";
import { useLive } from "@/lib/data/LiveProvider";

import { Badge } from "../ui/Badge";
import { Icon } from "../ui/Icon";
import { CONNECTION } from "../ui/labels";

export function TopBar({ onMenu }: { onMenu: () => void }) {
  const pathname = usePathname();
  const router = useRouter();
  const auth = useAuth();
  const connection = useLive((s) => s.connection);
  const rate = useLive((s) => s.messageRate);
  const openAlerts = useLive(
    (s) =>
      Object.values(s.alerts).filter((a) => a.status !== "resolved" && a.status !== "dismissed")
        .length,
  );
  const page = NAV.find((n) => pathname === n.href || pathname.startsWith(`${n.href}/`));
  // In mock mode the feed is scripted, so an open connection must not read as "Live" (FR-52).
  const mock = auth.backend === "mock";
  const conn =
    mock && connection === "open"
      ? { ...CONNECTION.open, label: "Mock feed", tone: "neutral" as const }
      : CONNECTION[connection];

  return (
    <header className="glass sticky top-3 z-20 mx-3 mt-3 flex h-topbar items-center gap-3 px-3 sm:px-4 lg:ml-0">
      <button
        type="button"
        onClick={onMenu}
        className="inline-flex h-10 w-10 items-center justify-center rounded-control text-ink-muted hover:bg-glass hover:text-ink lg:hidden"
        aria-label="Open navigation"
      >
        <Icon name="menu" />
      </button>
      <h1 className="truncate font-display text-lg font-semibold tracking-tight">
        {page?.label ?? "Sentinel"}
      </h1>
      <div className="ml-auto flex items-center gap-2">
        <span className="inline-flex" data-testid="connection">
          <Badge tone={conn.tone} icon={conn.icon}>
            {conn.label}
            {connection === "open" ? (
              <span className="tabular hidden text-ink-muted sm:inline">
                · {Math.round(rate)} msg/s
              </span>
            ) : null}
          </Badge>
        </span>
        {openAlerts > 0 ? (
          <span className="hidden md:inline-flex">
            <Badge tone="malicious" icon="alerts">
              {openAlerts} open
            </Badge>
          </span>
        ) : null}
        <div className="flex items-center gap-2 rounded-control border border-line px-2 py-1">
          <Icon name="user" className="text-ink-subtle" />
          <span className="hidden max-w-[14rem] truncate text-sm text-ink-muted md:inline">
            {auth.session?.user.email}
          </span>
          <span className="rounded-full bg-glass-strong px-2 text-xs font-medium capitalize text-ink">
            {auth.session?.user.role}
          </span>
        </div>
        <button
          type="button"
          onClick={async () => {
            await auth.logout();
            router.replace("/login");
          }}
          className="inline-flex h-10 w-10 items-center justify-center rounded-control text-ink-muted hover:bg-glass hover:text-ink"
          aria-label="Sign out"
        >
          <Icon name="logout" />
        </button>
      </div>
    </header>
  );
}
