/**
 * Chooses between the 3D scene and the 2D fallback (FR-57). The 3D pages need WebGL 2 on a real GPU; software
 * renderers (SwiftShader, llvmpipe — headless browsers, VMs, blocklisted GPUs) and low-end devices get 2D.
 * `?render=2d` / `?render=3d` overrides the heuristics (demos, tests); the last override is remembered per tab.
 * No override can turn on 3D without WebGL 2: the scene would only crash, so that case is always 2D.
 */
export type RenderMode = "3d" | "2d";

export interface GpuProbe {
  webgl2: boolean;
  renderer: string | null;
  deviceMemoryGb: number | null;
  cores: number | null;
  saveData: boolean;
}

export interface RenderDecision {
  mode: RenderMode;
  reason: string;
}

const SOFTWARE =
  /swiftshader|llvmpipe|softpipe|software|basic render|microsoft basic|mesa offscreen/i;

export function parseOverride(search: string): RenderMode | null {
  const v = new URLSearchParams(search).get("render");
  return v === "2d" || v === "3d" ? v : null;
}

export function decideRenderMode(
  probe: GpuProbe,
  override: RenderMode | null = null,
): RenderDecision {
  if (!probe.webgl2) return { mode: "2d", reason: "WebGL 2 is not available" };
  if (override) return { mode: override, reason: `forced with ?render=${override}` };
  if (probe.renderer && SOFTWARE.test(probe.renderer)) {
    return { mode: "2d", reason: `software renderer (${probe.renderer})` };
  }
  if (probe.saveData) return { mode: "2d", reason: "data saver is on" };
  if (probe.deviceMemoryGb !== null && probe.deviceMemoryGb < 4) {
    return { mode: "2d", reason: `low device memory (${probe.deviceMemoryGb} GB)` };
  }
  if (probe.cores !== null && probe.cores < 4)
    return { mode: "2d", reason: `few CPU cores (${probe.cores})` };
  return { mode: "3d", reason: probe.renderer ? `GPU: ${probe.renderer}` : "WebGL 2 available" };
}

interface NavigatorHints {
  deviceMemory?: number;
  hardwareConcurrency?: number;
  connection?: { saveData?: boolean };
}

/** Browser-only. Creates a throw-away WebGL 2 context to read the renderer name, then releases it. */
export function probeGpu(): GpuProbe {
  const nav = navigator as Navigator & NavigatorHints;
  let webgl2 = false;
  let renderer: string | null = null;
  try {
    const canvas = document.createElement("canvas");
    const gl = canvas.getContext("webgl2", { failIfMajorPerformanceCaveat: false });
    if (gl) {
      webgl2 = true;
      const ext = gl.getExtension("WEBGL_debug_renderer_info");
      renderer = ext
        ? String(gl.getParameter(ext.UNMASKED_RENDERER_WEBGL))
        : String(gl.getParameter(gl.RENDERER));
      gl.getExtension("WEBGL_lose_context")?.loseContext();
    }
  } catch {
    webgl2 = false;
  }
  return {
    webgl2,
    renderer,
    deviceMemoryGb: typeof nav.deviceMemory === "number" ? nav.deviceMemory : null,
    cores: typeof nav.hardwareConcurrency === "number" ? nav.hardwareConcurrency : null,
    saveData: nav.connection?.saveData === true,
  };
}

const OVERRIDE_KEY = "dronenet.render";

export function readOverride(): RenderMode | null {
  const fromUrl = parseOverride(window.location.search);
  try {
    if (fromUrl) window.sessionStorage.setItem(OVERRIDE_KEY, fromUrl);
    const stored = window.sessionStorage.getItem(OVERRIDE_KEY);
    return fromUrl ?? (stored === "2d" || stored === "3d" ? stored : null);
  } catch {
    return fromUrl;
  }
}
