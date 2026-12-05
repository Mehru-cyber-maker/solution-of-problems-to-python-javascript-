import Link from "next/link";

import { Icon } from "../ui/Icon";

/**
 * Live mode before Phase 8c-2 wires the REST client: the page says so instead of failing. Mock mode
 * (NEXT_PUBLIC_DATA_SOURCE=mock) has the full page.
 */
export function LiveBackendPending({ page }: { page: string }) {
  return (
    <section className="glass mx-auto mt-6 max-w-2xl p-6 sm:p-8" aria-labelledby="pending-title">
      <div className="flex items-start gap-4">
        <span className="grid h-12 w-12 shrink-0 place-items-center rounded-card bg-glass-strong text-warning">
          <Icon name="plug" width={26} height={26} />
        </span>
        <div>
          <h2 id="pending-title" className="font-display text-2xl font-semibold tracking-tight">
            {page}
          </h2>
          <p className="mt-2 text-ink-muted">
            This page reads the backend&apos;s REST API, which is connected in Phase 8c-2. Run the
            web app with <code className="font-mono text-sm">NEXT_PUBLIC_DATA_SOURCE=mock</code> to
            use it now; the{" "}
            <Link href="/airspace" className="text-normal underline underline-offset-4">
              live airspace
            </Link>{" "}
            already shows the backend&apos;s live feed.
          </p>
        </div>
      </div>
    </section>
  );
}
