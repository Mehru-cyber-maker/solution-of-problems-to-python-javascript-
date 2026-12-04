/**
 * Design tokens: the single source of truth for colours used outside CSS (the 3D scene, the 2D fallback,
 * canvas overlays). `src/app/globals.css` declares the same values in Tailwind's `@theme`; `tokens.test.ts`
 * fails when the two drift apart and checks WCAG 2.2 AA contrast for every text/surface pair.
 */

/** Opaque surfaces, darkest first. */
export const surface = {
  bg: "#060a12",
  raised: "#0b1220",
  sunken: "#04070d",
} as const;

/** Translucent glass layers, painted over `surface.bg` with a backdrop blur. */
export const glass = {
  base: "rgba(148, 175, 230, 0.07)",
  strong: "rgba(148, 175, 230, 0.12)",
  line: "rgba(160, 190, 240, 0.18)",
} as const;

export const ink = {
  DEFAULT: "#e6edf8",
  muted: "#a9b6cb",
  subtle: "#8c9ab2",
  onAccent: "#03141b",
} as const;

/**
 * Traffic and status colours. Colour is never the only signal (CLAUDE.md): `normal` marks are circles,
 * `malicious` marks are triangles or carry a warning icon, and every status badge has an icon and a label.
 */
export const signal = {
  normal: "#22d3ee",
  malicious: "#ff5c70",
  warning: "#f6b73c",
  good: "#3ddc97",
  focus: "#93c5fd",
} as const;

export const blur = { glass: 16, strong: 28 } as const;
export const radius = { control: 10, card: 18, pill: 999 } as const;

/** The five services, in the order the landing page's exploded drone stacks them (bottom to top). */
export const serviceColours = {
  sensor: "#22d3ee",
  attacks: "#ff5c70",
  ml: "#a78bfa",
  backend: "#f6b73c",
  web: "#3ddc97",
} as const;

/** Every token that globals.css must declare, as `--color-<name>` → value. */
export const cssColourTokens: Record<string, string> = {
  bg: surface.bg,
  raised: surface.raised,
  sunken: surface.sunken,
  glass: glass.base,
  "glass-strong": glass.strong,
  line: glass.line,
  ink: ink.DEFAULT,
  "ink-muted": ink.muted,
  "ink-subtle": ink.subtle,
  "on-accent": ink.onAccent,
  normal: signal.normal,
  malicious: signal.malicious,
  warning: signal.warning,
  good: signal.good,
  focus: signal.focus,
  "svc-sensor": serviceColours.sensor,
  "svc-attacks": serviceColours.attacks,
  "svc-ml": serviceColours.ml,
  "svc-backend": serviceColours.backend,
  "svc-web": serviceColours.web,
};
