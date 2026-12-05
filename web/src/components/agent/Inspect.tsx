"use client";

import { createContext, useCallback, useContext, useState, type ReactNode } from "react";

import { useApi, useLive } from "@/lib/data/LiveProvider";
import type { MessageEnvelope } from "@/lib/data/types";

import { PacketInspector } from "../airspace/PacketInspector";
import { Icon } from "../ui/Icon";

/** `msg:<stream id>` citations in agent text and reports (CLAUDE.md: the agent cites message IDs). */
export const CITATION = /msg:(\d+-\d+)/g;

type Open = (msgId: string) => void;

const InspectContext = createContext<Open | null>(null);

/**
 * Lets any citation on the page open the packet inspector for the cited message: from the live feed when it is
 * still in memory, otherwise from the backend (`GET /api/messages/{id}`).
 */
export function InspectorHost({ children }: { children: ReactNode }) {
  const api = useApi();
  const flags = useLive((s) => s.airspace?.flags ?? null);
  const [shown, setShown] = useState<{
    id: string;
    message: MessageEnvelope | null;
    error: string | null;
  } | null>(null);

  const open = useCallback<Open>(
    (id) => {
      setShown({ id, message: null, error: null });
      if (!api) {
        setShown({ id, message: null, error: "The backend is not connected." });
        return;
      }
      api.getMessage(id).then(
        (message) => setShown((s) => (s?.id === id ? { id, message, error: null } : s)),
        (e: unknown) =>
          setShown((s) =>
            s?.id === id
              ? { id, message: null, error: e instanceof Error ? e.message : "not found" }
              : s,
          ),
      );
    },
    [api],
  );
  const close = useCallback(() => setShown(null), []);

  return (
    <InspectContext.Provider value={open}>
      {children}
      {shown ? (
        <div className="fixed inset-0 z-40 flex justify-end p-3 sm:p-6">
          <button
            type="button"
            aria-label="Close packet inspector"
            tabIndex={-1}
            className="absolute inset-0 bg-sunken/60 backdrop-blur-sm"
            onClick={close}
          />
          <div className="relative flex max-h-full w-full max-w-md flex-col">
            {shown.message ? (
              <PacketInspector
                message={shown.message}
                flags={flags}
                mock={api?.kind === "mock"}
                onClose={close}
              />
            ) : (
              <div
                role="dialog"
                aria-label={`Message ${shown.id}`}
                className="flex items-start gap-3 rounded-card border border-line bg-raised p-4 shadow-xl"
              >
                <p className="flex-1 text-sm text-ink-muted" role="status">
                  {shown.error
                    ? `Message ${shown.id} could not be loaded: ${shown.error}`
                    : `Loading message ${shown.id}…`}
                </p>
                <button
                  type="button"
                  onClick={close}
                  className="btn-ghost"
                  aria-label="Close packet inspector"
                >
                  <Icon name="close" />
                </button>
              </div>
            )}
          </div>
        </div>
      ) : null}
    </InspectContext.Provider>
  );
}

export function useInspect(): Open {
  const open = useContext(InspectContext);
  if (!open) throw new Error("useInspect outside <InspectorHost>");
  return open;
}

/** A citation as a button that opens the cited packet. */
export function Citation({ id }: { id: string }) {
  const open = useInspect();
  return (
    <button
      type="button"
      onClick={() => open(id)}
      className="mx-0.5 inline rounded border border-normal/40 bg-normal/10 px-1 font-mono text-[12px] text-normal hover:bg-normal/20"
      data-citation={id}
      title="Open the cited message"
    >
      msg:{id}
    </button>
  );
}

/**
 * Agent or report text with its citations turned into buttons. The text is untrusted data (CLAUDE.md): it is
 * rendered as text nodes only, never as markup. `plain` keeps citations as text, for places that are already
 * interactive (a `<summary>`), where a nested button would be unreachable for assistive technology.
 */
export function Cited({ text, plain = false }: { text: string; plain?: boolean }) {
  if (plain) return <>{text}</>;
  const parts: ReactNode[] = [];
  let last = 0;
  for (const m of text.matchAll(CITATION)) {
    const id = m[1];
    if (m.index === undefined || !id) continue;
    if (m.index > last) parts.push(text.slice(last, m.index));
    parts.push(<Citation key={`${m.index}-${id}`} id={id} />);
    last = m.index + m[0].length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return <>{parts}</>;
}
