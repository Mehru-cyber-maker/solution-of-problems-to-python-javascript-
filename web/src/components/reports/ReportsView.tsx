"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useMemo, useState } from "react";

import { useApiData } from "@/lib/hooks/useApiData";
import { parseMarkdown } from "@/lib/reports/markdown";

import { InspectorHost } from "../agent/Inspect";
import { ComponentLinks } from "../anatomy/ComponentLinks";
import { Icon } from "../ui/Icon";
import { MarkdownView } from "./MarkdownView";

const when = (ts: number) => new Date(ts * 1000).toISOString().replace("T", " ").slice(0, 19);

/**
 * Reports (FR-51; citations FR-44): every investigation report, newest first, rendered from the backend's Markdown with
 * clickable citations, and downloadable as a PDF built in the browser.
 */
export function ReportsView() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const selected = params.get("id");
  const list = useApiData("reports", (a) => a.listReports({ limit: 200 }));

  const items = list.data?.items ?? [];

  return (
    <InspectorHost>
      <div className="mx-auto grid max-w-[1440px] gap-4 lg:h-[calc(100dvh-7.5rem)] lg:grid-cols-[22rem_minmax(0,1fr)]">
        <section
          aria-labelledby="reports-title"
          className="glass flex min-h-0 flex-col overflow-hidden"
        >
          <header className="flex items-center gap-2 border-b border-line p-3">
            <h2 id="reports-title" className="font-display text-lg font-semibold">
              Reports
            </h2>
            <span className="tabular text-sm text-ink-muted">
              {list.data ? items.length : "loading…"}
            </span>
            <button
              type="button"
              className="btn-ghost ml-auto"
              onClick={list.reload}
              aria-label="Reload reports"
            >
              <Icon name="reset" width={18} height={18} />
            </button>
          </header>
          {list.error ? (
            <p role="alert" className="p-3 text-sm text-malicious">
              Reports could not be loaded: {list.error.message}
            </p>
          ) : null}
          <ul
            className="max-h-[45vh] min-h-0 flex-1 overflow-y-auto p-2 lg:max-h-none"
            data-testid="reports-list"
          >
            {items.map((r) => (
              <li key={r.id}>
                <button
                  type="button"
                  onClick={() => router.replace(`${pathname}?id=${r.id}`, { scroll: false })}
                  aria-current={r.id === selected ? "true" : undefined}
                  data-report-id={r.id}
                  className={`flex w-full flex-col gap-0.5 rounded-control border px-3 py-2 text-left text-sm ${
                    r.id === selected
                      ? "border-normal/60 bg-normal/10"
                      : "border-transparent hover:bg-glass"
                  }`}
                >
                  <span className="flex items-center gap-2">
                    <Icon
                      name="reports"
                      width={16}
                      height={16}
                      className="shrink-0 text-ink-subtle"
                    />
                    <span className="truncate font-medium">{r.title}</span>
                  </span>
                  <span className="pl-6 text-xs text-ink-subtle">
                    {when(r.created_at)} UTC ·{" "}
                    {r.created_by.startsWith("agent:") ? "Sentinel agent" : r.created_by}
                  </span>
                </button>
              </li>
            ))}
            {list.data && items.length === 0 ? (
              <li className="p-3 text-sm text-ink-muted">
                No reports yet: the agent writes one per investigation.
              </li>
            ) : null}
          </ul>
        </section>
        <section aria-label="Report" className="glass min-h-0 overflow-y-auto">
          {selected ? (
            <ReportDetail key={selected} reportId={selected} />
          ) : (
            <div className="grid h-full min-h-[200px] place-items-center p-6 text-center text-sm text-ink-muted">
              <p>Select a report to read it, follow its citations, or download it as a PDF.</p>
            </div>
          )}
        </section>
      </div>
    </InspectorHost>
  );
}

function ReportDetail({ reportId }: { reportId: string }) {
  const report = useApiData(`report:${reportId}`, (a) => a.getReport(reportId));
  const blocks = useMemo(() => (report.data ? parseMarkdown(report.data.body) : []), [report.data]);
  const [pdfState, setPdfState] = useState<"idle" | "building" | "error">("idle");
  const r = report.data;

  if (!r) {
    return (
      <p className="p-5 text-sm text-ink-muted" role="status">
        {report.error
          ? `The report could not be loaded: ${report.error.message}`
          : "Loading the report…"}
      </p>
    );
  }

  const download = async () => {
    setPdfState("building");
    try {
      const { reportPdfBlob } = await import("./ReportPdf");
      const meta = `Report ${r.id} · created ${when(r.created_at)} UTC by ${r.created_by}`;
      const blob = await reportPdfBlob(r.title, meta, blocks);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `sentinel-report-${r.id.slice(0, 8)}.pdf`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 10_000);
      setPdfState("idle");
    } catch {
      setPdfState("error");
    }
  };

  return (
    <article
      className="flex flex-col gap-4 p-4 sm:p-6"
      aria-label={r.title}
      data-testid="report-detail"
    >
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          className="btn font-medium"
          onClick={() => void download()}
          disabled={pdfState === "building"}
          data-testid="download-pdf"
        >
          <Icon name="arrow" width={16} height={16} className="rotate-90" />
          {pdfState === "building" ? "Building the PDF…" : "Download PDF"}
        </button>
        {r.alert_id ? (
          <>
            <Link href={`/alerts?id=${r.alert_id}`} className="btn">
              <Icon name="alerts" width={16} height={16} /> Open the alert
            </Link>
            <Link href={`/forensics?alert=${r.alert_id}`} className="btn">
              <Icon name="forensics" width={16} height={16} /> Replay the attack
            </Link>
            <AffectedParts alertId={r.alert_id} />
          </>
        ) : null}
        {pdfState === "error" ? (
          <span role="alert" className="text-sm text-malicious">
            The PDF could not be built.
          </span>
        ) : null}
      </div>
      <MarkdownView blocks={blocks} />
    </article>
  );
}

/** The report's affected components, linked to the Drone Anatomy page. */
function AffectedParts({ alertId }: { alertId: string }) {
  const alert = useApiData(`report-alert:${alertId}`, (a) => a.getAlert(alertId));
  if (!alert.data || alert.data.affected_components.length === 0) return null;
  return (
    <span className="inline-flex flex-wrap items-center gap-2 text-sm">
      <Icon name="anatomy" width={16} height={16} />
      <ComponentLinks
        components={alert.data.affected_components}
        attackType={alert.data.attack_type}
      />
    </span>
  );
}
