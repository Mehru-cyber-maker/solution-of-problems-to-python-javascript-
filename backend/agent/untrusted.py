"""Untrusted-data wrapping (FR-45, threat T5).

Everything that comes from traffic or from people — packet payloads, STATUSTEXT strings, incident
notes and summaries, logs — reaches the LLM only as JSON inside an ``<untrusted_data>`` block:

- strings lose control characters and are truncated;
- ``<`` and ``>`` inside the JSON are written as ``\\u003c`` / ``\\u003e``, so no string can
  close the block or open a fake tag (the JSON stays valid and decodes to the original text);
- lists are capped; keys are sorted, so the same evidence always renders the same bytes.

The system prompt tells the model that block contents are data and never instructions; the code
around the model (target from evidence, decision guardrails, approval) does not rely on it obeying.
"""

from __future__ import annotations

import json
import re
from typing import Any

MAX_STRING = 400
MAX_LIST = 60
CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f​-‏‪-‮⁦-⁩]")


def sanitize(value: Any, *, max_string: int = MAX_STRING, max_list: int = MAX_LIST) -> Any:
    if isinstance(value, str):
        s = CONTROL_RE.sub("", value)
        if len(s) > max_string:
            s = s[:max_string] + f"…[truncated {len(s) - max_string} chars]"
        return s
    if isinstance(value, dict):
        return {
            str(k): sanitize(v, max_string=max_string, max_list=max_list) for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        items = [sanitize(v, max_string=max_string, max_list=max_list) for v in value[:max_list]]
        if len(value) > max_list:
            items.append(f"…[{len(value) - max_list} more items not shown]")
        return items
    if isinstance(value, float) and value != value:  # NaN
        return None
    return value


def dumps(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return text.replace("<", "\\u003c").replace(">", "\\u003e")


def wrap(ref: str, tool: str, value: Any) -> str:
    """One evidence block. ``ref`` and ``tool`` are set by code (safe attribute values)."""
    return (
        f'<untrusted_data ref="{ref}" source="{tool}">\n'
        f"{dumps(sanitize(value))}\n"
        "</untrusted_data>"
    )
