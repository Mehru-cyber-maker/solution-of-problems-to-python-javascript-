import Link from "next/link";

import { NAV } from "@/lib/auth/roles";

import { Icon } from "../ui/Icon";

/** A page whose content arrives in a later phase: it exists now so navigation and guards are testable. */
export function PlannedPage({ href }: { href: string }) {
  const item = NAV.find((n) => n.href === href);
  if (!item) return null;
  return (
    <section className="glass mx-auto mt-6 max-w-2xl p-6 sm:p-8" aria-labelledby="planned-title">
      <div className="flex items-start gap-4">
        <span className="grid h-12 w-12 shrink-0 place-items-center rounded-card bg-glass-strong text-normal">
          <Icon name={item.icon} width={26} height={26} />
        </span>
        <div>
          <h2 id="planned-title" className="font-display text-2xl font-semibold tracking-tight">
            {item.label}
          </h2>
          <p className="mt-2 text-ink-muted">{item.description}</p>
          <p className="mt-4 text-sm text-ink-subtle">
            This page is built in Phase {item.phase}. Until then the{" "}
            <Link href="/overview" className="text-normal underline underline-offset-4">
              overview
            </Link>{" "}
            shows the live feed.
          </p>
        </div>
      </div>
    </section>
  );
}
