const STEPS = [
  {
    title: "Capture",
    budget: "≤ 20 ms",
    text: "The inline proxy decodes each MAVLink frame and publishes it, adding under 5 ms; it forwards traffic even if monitoring is down.",
  },
  {
    title: "Detect",
    budget: "< 500 ms",
    text: "Fast-path rules fire on the first suspicious frame; the model scores a 1 s window every 100 ms.",
  },
  {
    title: "Explain",
    budget: "seconds",
    text: "The Sentinel agent pulls packets and stats, cites them by message ID, and a checker verifies every number.",
  },
  {
    title: "Approve",
    budget: "human",
    text: "Blocking needs an admin's approval with a reason. The sensor then drops the attacker's frames, and the block expires.",
  },
];

/** The detection path as one route through four stations, with each hop's latency budget. */
export function HowItWorks() {
  return (
    <section
      id="how"
      aria-labelledby="how-title"
      className="border-y border-line bg-sunken/50 px-gutter py-16 sm:py-24"
    >
      <div className="mx-auto max-w-[1240px]">
        <h2
          id="how-title"
          className="max-w-3xl font-display text-3xl font-semibold tracking-tight sm:text-4xl"
        >
          From packet to blocked attacker, with a person in the loop
        </h2>
        <ol className="relative mt-10 grid gap-6 md:grid-cols-4 md:gap-4">
          <div
            aria-hidden="true"
            className="absolute left-0 right-0 top-[18px] hidden h-px bg-gradient-to-r from-normal via-svc-ml to-good md:block"
          />
          {STEPS.map((s, i) => (
            <li key={s.title} className="relative flex gap-4 md:flex-col md:gap-3">
              <span className="relative z-10 grid h-9 w-9 shrink-0 place-items-center rounded-full border border-line bg-raised font-mono text-sm text-normal">
                {i + 1}
              </span>
              <div>
                <div className="flex items-baseline gap-2">
                  <h3 className="font-display text-xl font-semibold">{s.title}</h3>
                  <span className="font-mono text-xs text-ink-subtle">{s.budget}</span>
                </div>
                <p className="mt-1.5 text-sm text-ink-muted">{s.text}</p>
              </div>
            </li>
          ))}
        </ol>
      </div>
    </section>
  );
}
