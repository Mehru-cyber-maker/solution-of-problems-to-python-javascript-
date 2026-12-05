import { describe, expect, it } from "vitest";

import { decideRenderMode, parseOverride, type GpuProbe } from "./capability";

const good: GpuProbe = {
  webgl2: true,
  renderer: "ANGLE (Intel, Mesa Intel(R) Iris(R) Xe Graphics, OpenGL 4.6)",
  deviceMemoryGb: 8,
  cores: 8,
  saveData: false,
};

describe("render mode", () => {
  it("uses 3D on a real GPU", () => {
    expect(decideRenderMode(good).mode).toBe("3d");
  });

  it.each([
    [{ webgl2: false, renderer: null }, "WebGL 2"],
    [
      {
        renderer: "ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (Subzero)), SwiftShader driver)",
      },
      "software",
    ],
    [{ renderer: "llvmpipe (LLVM 15.0.7, 256 bits)" }, "software"],
    [{ deviceMemoryGb: 2 }, "memory"],
    [{ cores: 2 }, "cores"],
    [{ saveData: true }, "data saver"],
  ] as [Partial<GpuProbe>, string][])("falls back to 2D: %o", (patch, reason) => {
    const d = decideRenderMode({ ...good, ...patch });
    expect(d.mode).toBe("2d");
    expect(d.reason).toContain(reason);
  });

  it("unknown hints do not force 2D", () => {
    expect(decideRenderMode({ ...good, deviceMemoryGb: null, cores: null }).mode).toBe("3d");
  });

  it("an override wins over the heuristics in both directions", () => {
    expect(decideRenderMode(good, "2d").mode).toBe("2d");
    expect(decideRenderMode({ ...good, renderer: "SwiftShader", cores: 2 }, "3d").mode).toBe("3d");
  });

  it("no override turns on 3D without WebGL 2", () => {
    expect(decideRenderMode({ ...good, webgl2: false }, "3d").mode).toBe("2d");
  });

  it("parses ?render=", () => {
    expect(parseOverride("?render=2d")).toBe("2d");
    expect(parseOverride("?render=vr")).toBeNull();
    expect(parseOverride("")).toBeNull();
  });
});
