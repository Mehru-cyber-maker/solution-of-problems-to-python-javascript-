import { readPublicConfig } from "./config";

/**
 * The browser's copy of the public config. Next.js inlines NEXT_PUBLIC_* only where they are written out
 * literally, so each variable is named here once.
 */
export const publicConfig = readPublicConfig({
  NEXT_PUBLIC_DATA_SOURCE: process.env.NEXT_PUBLIC_DATA_SOURCE,
  NEXT_PUBLIC_API_URL: process.env.NEXT_PUBLIC_API_URL,
  NEXT_PUBLIC_WS_URL: process.env.NEXT_PUBLIC_WS_URL,
  NEXT_PUBLIC_MAX_PARTICLES: process.env.NEXT_PUBLIC_MAX_PARTICLES,
});
