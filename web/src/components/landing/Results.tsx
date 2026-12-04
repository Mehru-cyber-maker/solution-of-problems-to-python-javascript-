import headline from "@/content/headline.json";

const nf = new Intl.NumberFormat("en-GB");

/** Measured figures from the end-to-end run cited in docs/evaluation.md (scripts/build-headline.mjs). */
export function Results() {
  const h = headline;
  const figures = [
    {
      value: `${h.first_alert_p95_ms} ms`,
      label: "first alert, 95th percentile",
      note: `all ${h.runs} attack runs alerted`,
    },
    {
      value: `${h.block_applied_max_s} s`,
      label: "approved block enforced",
      note: `slowest of ${h.blocks} blocks`,
    },
    {
      value: nf.format(h.legit_lost),
      label: "legitimate frames lost",
      note: `of ${nf.format(h.legit_sent)} forwarded`,
    },
    {
      value: nf.format(h.false_alarms),
      label: "false alarms",
      note: `${h.normal_minutes} min of normal flight`,
    },
    {
      value: `${h.reports_checked}/${h.reports_total}`,
      label: "agent reports pass the citation check",
      note: "every number traced to a tool output",
    },
    {
      value: h.macro_f1_xgb.toFixed(3),
      label: "classifier macro-F1",
      note: "held-out scenario runs",
    },
  ];
  return (
    <section id="results" aria-labelledby="results-title" className="px-gutter py-16 sm:py-24">
      <div className="mx-auto max-w-[1240px]">
        <h2
          id="results-title"
          className="max-w-3xl font-display text-3xl font-semibold tracking-tight sm:text-4xl"
        >
          Measured on the running system, not promised
        </h2>
        <p className="mt-3 max-w-3xl text-ink-muted">
          One command runs every service, {h.attack_types} attack types × 20 runs, restarts and a
          load test. These are the results of run{" "}
          <span className="font-mono text-ink">{h.run_id}</span>.
        </p>
        <dl className="mt-8 grid grid-cols-[repeat(auto-fit,minmax(13rem,1fr))] gap-3">
          {figures.map((f) => (
            <div key={f.label} className="glass p-5">
              <dt className="text-sm text-ink-muted">{f.label}</dt>
              <dd className="tabular mt-1 font-display text-4xl font-semibold tracking-tight">
                {f.value}
              </dd>
              <dd className="mt-1 text-xs text-ink-subtle">{f.note}</dd>
            </div>
          ))}
        </dl>
        <p className="mt-6 max-w-3xl text-sm text-ink-muted">
          Not yet met: the right attack type came first in {h.correct_type_runs} of {h.runs} runs,
          and two types (spoofed system ID and replay) miss the 500 ms target for the correct type.
          The fixes are planned. Traffic is synthetic; the full report is in{" "}
          <span className="font-mono">docs/evaluation.md</span> (commit{" "}
          <span className="font-mono">{h.commit}</span>).
        </p>
      </div>
    </section>
  );
}
