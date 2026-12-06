#!/usr/bin/env python3
"""Check docs/architecture.md against the repository (Phase 10, part of ``make check-docs``).

- the five required views each have a Mermaid diagram of the expected kind;
- every Mermaid block starts with a known diagram type, and no sequence-diagram line contains ``;``
  (Mermaid reads it as a statement break);
- every Redis stream named (``mav:*``, ``agent:*``) is defined in
  ``common/dronenet_common/streams.py``;
- every repository path in backticks exists;
- every ADR cited exists in ``docs/adr/``;
- every port in the ports table is in the CLAUDE.md ports table.

Usage: python scripts/check_architecture.py [path]   (exit code 1 on any problem)
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = {  # heading prefix -> diagram kinds accepted for that view
    "## 1. Context": ("flowchart",),
    "## 2. Containers": ("flowchart",),
    "## 3. Data flow": ("flowchart",),
    "## 4. Alert → approval → block": ("sequenceDiagram",),
    "## 5. Deployment": ("flowchart",),
}
KINDS = ("flowchart", "graph", "sequenceDiagram", "stateDiagram-v2", "classDiagram", "erDiagram")
STREAM = re.compile(r"\b((?:mav|agent):[a-z_]+)\b")
PATH = re.compile(r"`((?:[a-z_]+/)+[A-Za-z0-9_.\-]*)`")
ADR = re.compile(r"ADR-(\d{4})")
PORT_ROW = re.compile(r"^\|\s*((?:UDP\s+)?\d[\d\s/]*)\|")


def sections(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    current = ""
    for line in text.splitlines(keepends=True):
        if line.startswith("## "):
            current = line.strip()
            out[current] = ""
        elif current:
            out[current] += line
    return out


def mermaid_blocks(text: str) -> list[str]:
    return re.findall(r"```mermaid\n(.*?)```", text, flags=re.S)


def defined_streams() -> set[str]:
    src = (ROOT / "common" / "dronenet_common" / "streams.py").read_text(encoding="utf-8")
    return set(re.findall(r'"((?:mav|agent):[a-z_]+)"', src))


def claude_ports() -> set[str]:
    text = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    table = text.split("## Ports", 1)[1].split("\n## ", 1)[0]
    return set(re.findall(r"\b(\d{4,5})\b", table))


def check(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    errors: list[str] = []

    secs = sections(text)
    for prefix, kinds in REQUIRED.items():
        body = next((b for h, b in secs.items() if h.startswith(prefix)), None)
        if body is None:
            errors.append(f"missing section '{prefix}'")
            continue
        found = [b.split(None, 1)[0] for b in mermaid_blocks(body)]
        if not any(k in kinds for k in found):
            errors.append(f"'{prefix}' has no {' or '.join(kinds)} diagram (found {found})")

    for i, block in enumerate(mermaid_blocks(text), 1):
        kind = block.split(None, 1)[0] if block.strip() else ""
        if kind not in KINDS:
            errors.append(f"mermaid block {i}: unknown diagram type {kind!r}")
        if kind == "sequenceDiagram":
            for line in block.splitlines():
                if ";" in line:
                    errors.append(f"mermaid block {i}: ';' ends a statement early: {line.strip()}")

    streams = defined_streams()
    for name in sorted(set(STREAM.findall(text))):
        if name not in streams:
            errors.append(f"stream {name} is not defined in common/dronenet_common/streams.py")

    for rel in sorted(set(PATH.findall(text))):
        if not (ROOT / rel).exists():
            errors.append(f"path `{rel}` does not exist")

    adrs = {p.name[:4] for p in (ROOT / "docs" / "adr").glob("[0-9][0-9][0-9][0-9]-*.md")}
    for num in sorted(set(ADR.findall(text))):
        if num not in adrs:
            errors.append(f"ADR-{num} does not exist in docs/adr/")

    allowed = claude_ports()
    in_table = False
    for line in text.splitlines():
        if line.startswith("| Port |"):
            in_table = True
            continue
        if in_table and not line.startswith("|"):
            break
        m = PORT_ROW.match(line) if in_table else None
        if m:
            for port in re.findall(r"\d{4,5}", m.group(1)):
                if port not in allowed:
                    errors.append(f"port {port} is not in the CLAUDE.md ports table")
    return errors


def main(argv: list[str]) -> int:
    path = Path(argv[1]) if len(argv) > 1 else ROOT / "docs" / "architecture.md"
    errors = check(path)
    for e in errors:
        print(f"{path.name}: {e}")
    if not errors:
        print(f"{path.name}: ok ({len(mermaid_blocks(path.read_text(encoding='utf-8')))} diagrams)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
