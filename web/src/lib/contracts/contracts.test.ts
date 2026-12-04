import { execFileSync } from "node:child_process";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { contractErrors, example, type ContractName } from "@/test/contracts";

import type { AgentStep, Alert, Component, MavMessage, WsFrame } from "./types";

describe("contract types", () => {
  it("types.ts is generated from the current schemas", () => {
    const web = join(__dirname, "..", "..", "..");
    expect(() =>
      execFileSync(process.execPath, ["scripts/gen-contracts.mjs", "--check"], {
        cwd: web,
        stdio: "pipe",
      }),
    ).not.toThrow();
  });

  it.each<ContractName>(["ws_frame", "mav_message", "alert", "agent_step", "component"])(
    "the %s example validates",
    (name) => {
      expect(contractErrors(name, example(name))).toEqual([]);
    },
  );

  it("the examples type-check against the generated types", () => {
    // Compile-time check: assigning the examples to the generated types must not need a cast to `any`.
    const frame = example("ws_frame") as WsFrame;
    const msg: MavMessage | undefined = frame.messages[0]?.msg;
    const alert = example("alert") as Alert;
    const step = example("agent_step") as AgentStep;
    const component = example("component") as Component;
    expect([
      msg?.schema_version,
      alert.schema_version,
      step.schema_version,
      component.schema_version,
    ]).toEqual([1, 1, 1, 1]);
  });

  it("rejects a frame that breaks the contract", () => {
    expect(
      contractErrors("ws_frame", {
        type: "batch",
        seq: -1,
        messages: [],
        alerts: [],
        agent_steps: [],
      }),
    ).not.toEqual([]);
  });
});
