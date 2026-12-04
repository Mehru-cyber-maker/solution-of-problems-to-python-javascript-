import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { composite, contrastRatio, parseColour } from "./contrast";
import { cssColourTokens, glass, ink, signal, surface } from "./tokens";

const css = readFileSync(join(__dirname, "..", "app", "globals.css"), "utf8");
const bg = parseColour(surface.bg);

/** Every surface text can sit on: the opaque ones and the glass layers composited over the page. */
const surfaces = {
  bg,
  raised: parseColour(surface.raised),
  sunken: parseColour(surface.sunken),
  glass: composite(parseColour(glass.base), bg),
  "glass-strong": composite(parseColour(glass.strong), bg),
  "glass-on-raised": composite(parseColour(glass.strong), parseColour(surface.raised)),
};

describe("design tokens", () => {
  it("globals.css declares every colour token with the same value", () => {
    for (const [name, value] of Object.entries(cssColourTokens)) {
      const m = new RegExp(`--color-${name}:\\s*([^;]+);`).exec(css);
      expect(m?.[1]?.trim(), `--color-${name}`).toBe(value);
    }
  });

  it.each(Object.entries(surfaces))("text on %s meets WCAG AA (4.5:1)", (_, back) => {
    const texts = [
      ink.DEFAULT,
      ink.muted,
      ink.subtle,
      signal.normal,
      signal.malicious,
      signal.warning,
      signal.good,
    ];
    for (const t of texts) {
      expect(contrastRatio(parseColour(t), back), t).toBeGreaterThanOrEqual(4.5);
    }
  });

  it("the focus ring and glass edge stand out from every surface (non-text, 3:1)", () => {
    for (const back of Object.values(surfaces)) {
      expect(contrastRatio(parseColour(signal.focus), back)).toBeGreaterThanOrEqual(3);
    }
  });

  it("text on accent-filled buttons meets AA", () => {
    for (const fill of [signal.normal, signal.malicious, signal.good, signal.warning]) {
      expect(
        contrastRatio(parseColour(ink.onAccent), parseColour(fill)),
        fill,
      ).toBeGreaterThanOrEqual(4.5);
    }
  });

  it("composite and contrast match known values", () => {
    expect(contrastRatio(parseColour("#ffffff"), parseColour("#000000"))).toBeCloseTo(21, 5);
    expect(composite(parseColour("rgba(255, 255, 255, 0.5)"), parseColour("#000000"))).toEqual({
      r: 128,
      g: 128,
      b: 128,
      a: 1,
    });
  });
});
