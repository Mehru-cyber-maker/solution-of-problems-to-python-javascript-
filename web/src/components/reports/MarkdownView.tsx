"use client";

import type { Block, Inline } from "@/lib/reports/markdown";

import { Citation } from "../agent/Inspect";

function Inlines({ c }: { c: readonly Inline[] }) {
  return (
    <>
      {c.map((x, i) => {
        switch (x.t) {
          case "text":
            return <span key={i}>{x.v}</span>;
          case "code":
            return (
              <code key={i} className="rounded bg-sunken px-1 font-mono text-[0.85em]">
                {x.v}
              </code>
            );
          case "strong":
            return (
              <strong key={i} className="font-semibold text-ink">
                <Inlines c={x.c} />
              </strong>
            );
          case "em":
            return (
              <em key={i}>
                <Inlines c={x.c} />
              </em>
            );
          case "cite":
            return <Citation key={i} id={x.id} />;
        }
      })}
    </>
  );
}

/** A parsed report as React elements (text nodes only; citations open the packet inspector). */
export function MarkdownView({ blocks }: { blocks: readonly Block[] }) {
  return (
    <div
      className="flex flex-col gap-3 text-sm leading-relaxed text-ink-muted"
      data-testid="report-body"
    >
      {blocks.map((b, i) => {
        switch (b.t) {
          case "h": {
            const cls =
              b.level === 1
                ? "font-display text-xl font-semibold text-ink"
                : b.level === 2
                  ? "mt-3 font-display text-base font-semibold text-ink"
                  : "font-semibold text-ink";
            // The page already has an h1/h2; report headings sit below them.
            const Tag = b.level === 1 ? "h3" : b.level === 2 ? "h4" : "h5";
            return (
              <Tag key={i} className={cls}>
                <Inlines c={b.c} />
              </Tag>
            );
          }
          case "p":
            return (
              <p key={i}>
                <Inlines c={b.c} />
              </p>
            );
          case "quote":
            return (
              <blockquote key={i} className="border-l-2 border-svc-ml/60 pl-3 italic">
                {b.lines.map((l, j) => (
                  <p key={j}>
                    <Inlines c={l} />
                  </p>
                ))}
              </blockquote>
            );
          case "ul":
            return (
              <ul key={i} className="ml-5 list-disc space-y-1">
                {b.items.map((it, j) => (
                  <li key={j}>
                    <Inlines c={it.c} />
                    {it.sub.length > 0 ? (
                      <ul className="ml-5 list-[circle] space-y-0.5">
                        {it.sub.map((s, k) => (
                          <li key={k}>
                            <Inlines c={s} />
                          </li>
                        ))}
                      </ul>
                    ) : null}
                  </li>
                ))}
              </ul>
            );
          case "table":
            return (
              <div
                key={i}
                className="overflow-x-auto"
                role="region"
                aria-label="Report table"
                tabIndex={0}
              >
                <table className="w-full text-left text-[13px]">
                  <thead className="text-ink-subtle">
                    <tr>
                      {b.head.map((h, j) => (
                        <th key={j} className="border-b border-line py-1 pr-3 font-medium">
                          <Inlines c={h} />
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {b.rows.map((r, j) => (
                      <tr key={j} className="border-b border-line/50">
                        {r.map((cell, k) => (
                          <td key={k} className="py-1 pr-3 align-top">
                            <Inlines c={cell} />
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            );
        }
      })}
    </div>
  );
}
