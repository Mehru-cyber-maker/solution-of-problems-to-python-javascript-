"use client";

import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { useAuth } from "@/lib/auth/AuthProvider";
import { canAccess } from "@/lib/auth/roles";
import { LiveProvider } from "@/lib/data/LiveProvider";

import { Icon } from "../ui/Icon";
import { Brand } from "./Brand";
import { OfflineBanner } from "./OfflineBanner";
import { Sidebar, SidebarNav } from "./Sidebar";
import { TopBar } from "./TopBar";

/**
 * Signed-in layout: sidebar (a drawer below 1024 px), top bar, content. Pages are denied by default: no session
 * sends the user to /login, a role without access sees a refusal. The backend enforces the same rules on every
 * endpoint; this guard only keeps the UI honest.
 */
export function AppShell({ children }: { children: ReactNode }) {
  const auth = useAuth();
  const pathname = usePathname();
  const router = useRouter();
  const [drawer, setDrawer] = useState(false);
  const drawerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (auth.ready && !auth.session) router.replace(`/login?next=${encodeURIComponent(pathname)}`);
  }, [auth.ready, auth.session, pathname, router]);

  useEffect(() => {
    if (!drawer) return;
    drawerRef.current?.querySelector<HTMLElement>("a,button")?.focus();
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setDrawer(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [drawer]);

  if (!auth.ready || !auth.session) {
    return (
      <div className="grid min-h-dvh place-items-center text-ink-muted" role="status">
        Checking your session…
      </div>
    );
  }
  const role = auth.session.user.role;
  return (
    <LiveProvider>
      <a
        href="#content"
        className="fixed left-3 top-3 z-50 -translate-y-20 rounded-control bg-normal px-3 py-2 text-on-accent focus:translate-y-0"
      >
        Skip to content
      </a>
      <div className="flex min-h-dvh">
        <Sidebar role={role} />
        {drawer ? (
          <div className="fixed inset-0 z-40 lg:hidden">
            <button
              type="button"
              aria-label="Close navigation"
              className="absolute inset-0 bg-sunken/70 backdrop-blur-sm"
              onClick={() => setDrawer(false)}
            />
            <div
              ref={drawerRef}
              role="dialog"
              aria-modal="true"
              aria-label="Navigation"
              className="glass-strong absolute inset-y-3 left-3 flex w-[min(18rem,calc(100vw-1.5rem))] flex-col gap-6 p-4"
            >
              <div className="flex items-center justify-between">
                <Brand href="/overview" />
                <button
                  type="button"
                  onClick={() => setDrawer(false)}
                  aria-label="Close navigation"
                  className="inline-flex h-10 w-10 items-center justify-center rounded-control text-ink-muted hover:bg-glass"
                >
                  <Icon name="close" />
                </button>
              </div>
              <SidebarNav role={role} onNavigate={() => setDrawer(false)} />
            </div>
          </div>
        ) : null}
        <div className="flex min-w-0 flex-1 flex-col">
          <TopBar onMenu={() => setDrawer(true)} />
          <OfflineBanner />
          <main id="content" tabIndex={-1} className="flex-1 px-3 py-5 sm:px-4 lg:pl-0 lg:pr-3">
            {canAccess(pathname, role) ? (
              children
            ) : (
              <section className="glass mx-auto mt-10 max-w-lg p-6 text-center">
                <h2 className="font-display text-xl font-semibold">No access</h2>
                <p className="mt-2 text-ink-muted">Your role ({role}) cannot open this page.</p>
              </section>
            )}
          </main>
        </div>
      </div>
    </LiveProvider>
  );
}
