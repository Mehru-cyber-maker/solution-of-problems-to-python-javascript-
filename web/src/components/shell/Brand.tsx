import Link from "next/link";

/** The Sentinel mark: a drone's four rotors around a shield. */
export function BrandMark({ size = 28 }: { size?: number }) {
  return (
    <svg viewBox="0 0 32 32" width={size} height={size} aria-hidden="true">
      <g fill="none" stroke="var(--color-normal)" strokeWidth="1.6">
        <circle cx="7" cy="7" r="4.2" />
        <circle cx="25" cy="7" r="4.2" />
        <circle cx="7" cy="25" r="4.2" />
        <circle cx="25" cy="25" r="4.2" />
        <path d="M10 10l3 3M22 10l-3 3M10 22l3-3M22 22l-3-3" />
      </g>
      <path
        d="M16 9.5l5 2v4.2c0 3.3-2.2 5.4-5 6.3-2.8-.9-5-3-5-6.3v-4.2z"
        fill="var(--color-normal)"
        opacity="0.9"
      />
    </svg>
  );
}

export function Brand({ href = "/" }: { href?: string }) {
  return (
    <Link
      href={href}
      className="flex items-center gap-2.5 rounded-control font-display text-lg font-semibold tracking-tight"
    >
      <BrandMark />
      <span>
        DroneNet <span className="text-normal">Sentinel</span>
      </span>
    </Link>
  );
}
