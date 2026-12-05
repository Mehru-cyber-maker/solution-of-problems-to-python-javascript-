import type { NextConfig } from "next";

/**
 * Security headers on every page (docs/review.md S-5). `frame-ancestors 'none'` + X-Frame-Options stop
 * clickjacking (another site framing the admin Approve button); the rest close cheap gaps. A script-src policy
 * needs per-request nonces for Next's inline scripts and is left for later (docs/review.md, residual risks).
 */
export const SECURITY_HEADERS = [
  {
    key: "Content-Security-Policy",
    value: "frame-ancestors 'none'; base-uri 'self'; object-src 'none'; form-action 'self'",
  },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  {
    key: "Permissions-Policy",
    value: "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
  },
] as const;

const nextConfig: NextConfig = {
  // NEXT_DIST_DIR lets the live-mode e2e build (.next-live) sit next to the mock build (.next).
  distDir: process.env.NEXT_DIST_DIR || ".next",
  reactStrictMode: true,
  output: "standalone",
  poweredByHeader: false,
  turbopack: {
    rules: {
      "*.css": { loaders: ["@tailwindcss/turbopack"] },
    },
  },
  async headers() {
    return [{ source: "/:path*", headers: [...SECURITY_HEADERS] }];
  },
};

export default nextConfig;
