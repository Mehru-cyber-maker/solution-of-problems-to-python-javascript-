/** Test-only: validates values against the component schemas of the backend's OpenAPI document. */
import { readFileSync } from "node:fs";
import { join } from "node:path";

import Ajv2020 from "ajv/dist/2020";
import addFormats from "ajv-formats";

const doc = JSON.parse(
  readFileSync(join(__dirname, "..", "lib", "api", "openapi.json"), "utf8"),
) as { components: { schemas: Record<string, object> } };

const ajv = new Ajv2020({ allErrors: true, strict: false });
addFormats(ajv);
ajv.addSchema({ $id: "openapi", components: doc.components });

/** Errors as text; an empty list means `value` matches `#/components/schemas/<name>`. */
export function openapiErrors(name: string, value: unknown): string[] {
  const validate = ajv.getSchema(`openapi#/components/schemas/${name}`);
  if (!validate) throw new Error(`unknown schema ${name}`);
  return validate(value)
    ? []
    : (validate.errors ?? []).map((e) => `${e.instancePath || "/"} ${e.message ?? ""}`);
}
