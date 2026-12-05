import Link from "next/link";

import { anatomyHref, getComponent, threatFor } from "@/lib/anatomy/model";

/**
 * Links from an alert or a report to the affected parts on the Drone Anatomy page
 * (docs/drone-anatomy.md §7: `/anatomy?component=cmp_gnss&threat=T-GNSS-01`).
 */
export function ComponentLinks({
  components,
  attackType,
  className = "",
}: {
  components: readonly string[];
  attackType: string | null | undefined;
  className?: string;
}) {
  const known = components.filter((id) => getComponent(id));
  if (known.length === 0) return <span className={className}>—</span>;
  return (
    <span className={`flex flex-wrap gap-x-2 gap-y-1 ${className}`} data-testid="component-links">
      {known.map((id) => {
        const threat = threatFor(id, attackType);
        return (
          <Link
            key={id}
            href={anatomyHref(id, threat?.threat_id)}
            className="text-normal underline-offset-2 hover:underline"
          >
            {getComponent(id)?.name}
            {threat ? ` (${threat.threat_id})` : ""}
          </Link>
        );
      })}
    </span>
  );
}
