/** Test-only: validates data against the JSON Schemas in ../contracts (the source of truth). */
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import Ajv2020 from "ajv/dist/2020";
import addFormats from "ajv-formats";

const dir = join(__dirname, "..", "..", "..", "contracts");
const ajv = new Ajv2020({ allErrors: true, strict: false });
addFormats(ajv);
for (const file of readdirSync(dir).filter((f) => f.endsWith(".schema.json"))) {
  ajv.addSchema(JSON.parse(readFileSync(join(dir, file), "utf8")) as object, file);
}

export type ContractName =
  | "ws_frame"
  | "mav_message"
  | "alert"
  | "agent_step"
  | "control"
  | "label"
  | "component"
  | "detection_settings";

/** Returns the validation errors as text; an empty list means the value matches the contract. */
export function contractErrors(name: ContractName, value: unknown): string[] {
  const validate = ajv.getSchema(`${name}.schema.json`);
  if (!validate) throw new Error(`unknown contract ${name}`);
  return validate(value)
    ? []
    : (validate.errors ?? []).map((e) => `${e.instancePath || "/"} ${e.message ?? ""}`);
}

export function example(name: ContractName): unknown {
  return JSON.parse(readFileSync(join(dir, "examples", `${name}.json`), "utf8")) as unknown;
}
