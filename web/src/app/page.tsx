import Link from "next/link";

import { HowItWorks } from "@/components/landing/HowItWorks";
import { DroneStage } from "@/components/landing/DroneStage";
import { Results } from "@/components/landing/Results";
import { Brand } from "@/components/shell/Brand";
import { Icon } from "@/components/ui/Icon";

export default function Landing() {
  return (
    <>
      <header className="fixed inset-x-0 top-0 z-30 px-3 pt-3">
        <nav
          aria-label="Site"
          className="glass mx-auto flex h-14 max-w-[1240px] items-center gap-4 px-4"
        >
          <Brand />
          <div className="ml-auto flex items-center gap-1 text-sm">
            <a
              href="#how"
              className="hidden rounded-control px-3 py-2 text-ink-muted hover:text-ink sm:inline"
            >
              How it works
            </a>
            <a
              href="#results"
              className="hidden rounded-control px-3 py-2 text-ink-muted hover:text-ink sm:inline"
            >
              Results
            </a>
            <Link
              href="/login"
              className="rounded-control bg-normal px-3.5 py-2 font-medium text-on-accent"
            >
              Sign in
            </Link>
          </div>
        </nav>
      </header>
      <main id="content">
        <DroneStage
          intro={
            <div>
              <h1
                id="hero-title"
                className="font-display text-4xl font-semibold leading-[1.05] tracking-tight sm:text-5xl"
              >
                Every MAVLink packet, watched. Every block, approved by a person.
              </h1>
              <p className="mt-4 max-w-xl text-lg text-ink-muted">
                Sentinel sits inline between simulated drones and their ground station, detects
                attacks in under 500 ms, has an AI analyst explain each one with cited evidence, and
                blocks the attacker only after a human approves.
              </p>
              <div className="mt-6 flex flex-wrap gap-3">
                <Link
                  href="/login"
                  className="inline-flex items-center gap-2 rounded-control bg-normal px-4 py-2.5 font-medium text-on-accent"
                >
                  Open the dashboard <Icon name="arrow" width={18} height={18} />
                </Link>
                <a
                  href="#how"
                  className="rounded-control border border-line bg-glass px-4 py-2.5 font-medium hover:bg-glass-strong"
                >
                  How it works
                </a>
              </div>
            </div>
          }
        />
        <HowItWorks />
        <Results />
        <section aria-labelledby="scope-title" className="px-gutter pb-16">
          <div className="glass mx-auto flex max-w-[1240px] flex-col gap-2 p-5 sm:flex-row sm:items-center sm:gap-6">
            <h2
              id="scope-title"
              className="flex items-center gap-2 font-display text-lg font-semibold"
            >
              <Icon name="shield" className="text-normal" /> Simulation only
            </h2>
            <p className="text-sm text-ink-muted">
              Drones are PX4 SITL; attacks are MAVLink-level and target localhost only, with rate
              and time caps. RF, hardware and firmware threats are documented, never implemented.
            </p>
          </div>
        </section>
      </main>
      <footer className="border-t border-line px-gutter py-8 text-sm text-ink-subtle">
        <div className="mx-auto flex max-w-[1240px] flex-wrap items-center justify-between gap-3">
          <span>DroneNet Sentinel · final-year project</span>
          <Link href="/login" className="text-ink-muted hover:text-ink">
            Sign in
          </Link>
        </div>
      </footer>
    </>
  );
}
