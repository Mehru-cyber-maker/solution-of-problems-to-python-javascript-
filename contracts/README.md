# Contracts — the source of truth for every data shape

| File | What it describes | Written by → read by |
|---|---|---|
| `defs.schema.json` | shared enums and formats (attack types, statuses, IDs, ports) | referenced by all |
| `mav_message.schema.json` | Redis `mav:messages` entry: one decoded MAVLink frame | sensor → ml, backend |
| `alert.schema.json` | Redis `mav:alerts` entry | ml inference / fast-path rules → backend, agent, web |
| `label.schema.json` | Redis `mav:labels` entry (attack `start`/`end`) | attacks → ml dataset builder |
| `control.schema.json` | Redis `mav:control` entry (`block_sender` / `unblock_sender`) | backend approval endpoint **only** → sensor |
| `detection_settings.schema.json` | Redis `mav:settings` entry: full snapshot of thresholds and fast-path rule switches (ADR-0008) | backend settings API **only** → ml inference |
| `agent_step.schema.json` | Redis `agent:steps` entry | agent → backend, web |
| `component.schema.json` | Drone Anatomy component catalogue entry | `common/.../components.yaml` → backend, web |
| `ws_frame.schema.json` | `/ws/live` batch frame (every 100 ms) | backend → web |

`examples/<name>.json` holds one valid example per contract. Pydantic models: `common/dronenet_common/models.py`.
Validate anything with:
```python
from dronenet_common.schemas import validate
validate("alert", data)   # raises jsonschema ValidationError
```
Rules: every entry has `"schema_version": 1`; `ts` is UTC epoch seconds (float); a message's ID is its Redis stream
entry ID. Change a contract only together with its model and example (CI checks parity); breaking changes bump
`schema_version` and need an ADR (see `docs/adr/0001-monorepo-and-contracts.md`).
