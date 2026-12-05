#!/usr/bin/env python3
"""Check docs/requirements.md against the Phase 2 acceptance criteria.

- every FR/NFR defined in §6/§7 has a MoSCoW priority;
- IDs are numbered without gaps or duplicates;
- every FR/NFR appears exactly once in the traceability matrix (§12) with the same priority,
  an owner phase and a planned test;
- every success metric (§9) has a numeric target.

Usage: python scripts/check_requirements.py [path]   (exit code 1 on any problem)
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

PRIORITIES = {"M", "S", "C", "W"}
ROW = re.compile(r"^\|\s*((?:FR|NFR)-\d+)\s*\|(.*)$")
METRIC = re.compile(r"^\|\s*(M-\d+)\s*\|(.*)$")


def cells(rest: str) -> list[str]:
    return [c.strip() for c in rest.rstrip().rstrip("|").split("|")]


def section(text: str, start: str, end: str) -> list[str]:
    lines = text.splitlines()
    begin = next(i for i, line in enumerate(lines) if line.startswith(start))
    stop = next((i for i in range(begin + 1, len(lines)) if lines[i].startswith(end)), len(lines))
    return lines[begin:stop]


def check(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    errors: list[str] = []

    defined: dict[str, str] = {}
    for line in section(text, "## 6.", "## 8."):
        m = ROW.match(line)
        if not m:
            continue
        rid, cols = m.group(1), cells(m.group(2))
        prio = cols[-1]
        if rid in defined:
            errors.append(f"{rid}: defined twice")
        if prio not in PRIORITIES:
            errors.append(f"{rid}: priority {prio!r} is not one of M/S/C/W")
        defined[rid] = prio

    for prefix in ("FR", "NFR"):
        nums = sorted(int(r.split("-")[1]) for r in defined if r.startswith(prefix + "-"))
        if nums != list(range(1, len(nums) + 1)):
            errors.append(f"{prefix} IDs are not numbered 1..{len(nums)} without gaps: {nums}")

    traced: dict[str, list[str]] = {}
    for line in section(text, "## 12.", "## 13."):
        m = ROW.match(line)
        if not m:
            continue
        rid, cols = m.group(1), cells(m.group(2))
        if rid in traced:
            errors.append(f"{rid}: appears twice in the traceability matrix")
        traced[rid] = cols

    for rid, prio in defined.items():
        if rid not in traced:
            errors.append(f"{rid}: missing from the traceability matrix")
            continue
        t_prio, phase, test = (traced[rid] + ["", "", ""])[:3]
        if t_prio != prio:
            errors.append(f"{rid}: priority {prio} in definition but {t_prio} in matrix")
        if not phase or phase in {"—", "-"}:
            errors.append(f"{rid}: no owner phase")
        if not test or test in {"—", "-"}:
            errors.append(f"{rid}: no planned test")
    for rid in traced.keys() - defined.keys():
        errors.append(f"{rid}: in the traceability matrix but never defined")

    metrics = 0
    for line in section(text, "## 9.", "## 10."):
        m = METRIC.match(line)
        if not m:
            continue
        metrics += 1
        target = cells(m.group(2))[1]
        if not re.search(r"\d", target):
            errors.append(f"{m.group(1)}: target {target!r} has no number")
    if metrics == 0:
        errors.append("no success metrics found in §9")

    if not errors:
        n_fr = sum(r.startswith("FR-") for r in defined)
        n_nfr = sum(r.startswith("NFR-") for r in defined)
        print(f"OK: {n_fr} FR, {n_nfr} NFR, {metrics} metrics — all traced to a phase and a test")
    return errors


def main(argv: list[str]) -> int:
    default = Path(__file__).resolve().parents[1] / "docs" / "requirements.md"
    path = Path(argv[1]) if len(argv) > 1 else default
    errors = check(path)
    for e in errors:
        print(f"ERROR: {e}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
