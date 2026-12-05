/**
 * The alert's top SHAP features (FR-22) as a diverging bar chart: a bar to the right pushes the model towards
 * this attack, a bar to the left away from it. Direction and the signed value carry the meaning, so colour is
 * never the only signal; a table with the same numbers is available to screen readers.
 */
export function ShapBars({ features }: { features: readonly (readonly [string, number])[] }) {
  if (features.length === 0) {
    return (
      <p className="text-sm text-ink-muted">
        No SHAP values: a fast-path rule raised this alert before the model&apos;s window filled.
      </p>
    );
  }
  const max = Math.max(...features.map(([, v]) => Math.abs(v)), 1e-9);
  return (
    <figure>
      <div aria-hidden="true" className="flex flex-col gap-1.5" data-testid="shap-bars">
        {features.map(([name, value]) => {
          const pct = (Math.abs(value) / max) * 50;
          return (
            <div
              key={name}
              className="grid grid-cols-[minmax(7rem,40%)_minmax(0,1fr)_3.75rem] items-center gap-2"
            >
              <span className="truncate font-mono text-[12px] text-ink-muted" title={name}>
                {name}
              </span>
              <span className="relative h-3">
                <span className="absolute inset-y-[-3px] left-1/2 w-px bg-line" />
                <span
                  className={`absolute top-0 h-3 ${
                    value >= 0 ? "rounded-r bg-svc-ml" : "rounded-l bg-ink-subtle/70"
                  }`}
                  style={
                    value >= 0
                      ? { left: "50%", width: `${pct}%` }
                      : { right: "50%", width: `${pct}%` }
                  }
                />
              </span>
              <span className="tabular text-right font-mono text-[12px] text-ink">
                {value >= 0 ? "+" : "−"}
                {Math.abs(value).toFixed(2)}
              </span>
            </div>
          );
        })}
        <div className="grid grid-cols-[minmax(7rem,40%)_minmax(0,1fr)_3.75rem] gap-2 text-[11px] text-ink-subtle">
          <span />
          <span className="flex justify-between">
            <span>← against</span>
            <span>towards attack →</span>
          </span>
          <span />
        </div>
      </div>
      <table className="sr-only">
        <caption>Top SHAP features (positive values push towards the attack)</caption>
        <thead>
          <tr>
            <th scope="col">Feature</th>
            <th scope="col">SHAP value</th>
          </tr>
        </thead>
        <tbody>
          {features.map(([name, value]) => (
            <tr key={name}>
              <td>{name}</td>
              <td>{value.toFixed(4)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </figure>
  );
}
