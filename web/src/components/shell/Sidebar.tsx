"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { isBuilt, navFor } from "@/lib/auth/roles";
import type { Role } from "@/lib/auth/types";

import { Icon } from "../ui/Icon";
import { Brand } from "./Brand";

export function SidebarNav({ role, onNavigate }: { role: Role; onNavigate?: () => void }) {
  const pathname = usePathname();
  return (
    <nav aria-label="Main" className="flex flex-col gap-1">
      {navFor(role).map((item) => {
        const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
        return (
          <Link
            key={item.href}
            href={item.href}
            {...(onNavigate ? { onClick: onNavigate } : {})}
            aria-current={active ? "page" : undefined}
            className={`group flex items-center gap-3 rounded-control px-3 py-2.5 text-sm transition-colors ${
              active
                ? "bg-glass-strong text-ink shadow-elev-1 ring-1 ring-line"
                : "text-ink-muted hover:bg-glass hover:text-ink"
            }`}
          >
            <Icon
              name={item.icon}
              className={active ? "text-normal" : "text-ink-subtle group-hover:text-ink-muted"}
            />
            <span className="flex-1">{item.label}</span>
            {!isBuilt(item) ? (
              <span
                className="rounded-full border border-line px-1.5 text-[11px] text-ink-subtle"
                title={`Arrives in Phase ${item.phase}`}
              >
                {item.phase}
              </span>
            ) : null}
          </Link>
        );
      })}
    </nav>
  );
}

export function Sidebar({ role }: { role: Role }) {
  return (
    <aside className="glass-strong sticky top-3 m-3 hidden h-[calc(100dvh-1.5rem)] w-sidebar shrink-0 flex-col gap-6 p-4 lg:flex">
      <Brand href="/overview" />
      <SidebarNav role={role} />
      <p className="mt-auto text-xs leading-relaxed text-ink-subtle">
        Inline MAVLink sensor · ML detection · human-approved blocks
      </p>
    </aside>
  );
}
