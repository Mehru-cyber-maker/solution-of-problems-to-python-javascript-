"""Evidence ledger (FR-44): every fact the agent may cite, with a citation ID.

Each tool result the agent sees is registered as a *source* with a reference ``R<n>``; the alert
itself is the source ``alert``; every packet in a result is also citable as ``msg:<stream id>``.
The checker (:mod:`agent.checker`) resolves citations and numbers against this ledger only, so a
claim can never be supported by something the model was not shown.
"""

from __future__ import annotations

import ipaddress
import math
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from agent.untrusted import sanitize, wrap

ALERT_REF = "alert"


def _walk(value: Any) -> Iterator[Any]:
    yield value
    if isinstance(value, dict):
        for v in value.values():
            yield from _walk(v)
    elif isinstance(value, list | tuple):
        for v in value:
            yield from _walk(v)


def _is_ip(s: str) -> bool:
    try:
        ipaddress.ip_address(s)
    except ValueError:
        return False
    return True


@dataclass
class Source:
    ref: str
    tool: str
    args: dict[str, Any]
    data: Any  # JSON-safe, sanitised: exactly what the model was shown
    msg_ids: list[str] = field(default_factory=list)
    numbers: set[float] = field(default_factory=set)
    ips: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        for v in _walk({"args": self.args, "result": self.data}):  # both are shown to the model
            if isinstance(v, bool):
                continue
            if isinstance(v, int | float) and math.isfinite(v):
                self.numbers.add(float(v))
            elif isinstance(v, list | dict):
                self.numbers.add(float(len(v)))  # "3 endpoints", "12 messages"
            elif isinstance(v, str) and _is_ip(v):
                self.ips.add(v)

    def render(self) -> str:
        return wrap(self.ref, self.tool, {"args": self.args, "result": self.data})


def _packets(data: Any) -> list[dict[str, Any]]:
    msgs = data.get("messages") if isinstance(data, dict) else None
    return [m for m in msgs or [] if isinstance(m, dict) and "id" in m]


class Ledger:
    def __init__(self) -> None:
        self.sources: dict[str, Source] = {}
        self.msg_index: dict[str, str] = {}  # msg id -> ref of a source that contains it
        self._n = 0

    def add(self, tool: str, args: dict[str, Any] | BaseModel, result: Any) -> Source:
        if isinstance(args, BaseModel):
            args = args.model_dump(mode="json", exclude_none=True)
        data = result.model_dump(mode="json") if isinstance(result, BaseModel) else result
        if tool == "alert":
            ref = ALERT_REF
        else:
            self._n += 1
            ref = f"R{self._n}"
        src = Source(ref=ref, tool=tool, args=dict(args), data=sanitize(data))
        for m in _packets(src.data):
            src.msg_ids.append(str(m["id"]))
            self.msg_index.setdefault(str(m["id"]), ref)
        self.sources[ref] = src
        return src

    def add_alert(self, alert: BaseModel) -> Source:
        return self.add("alert", {}, alert)

    # ── lookup ──────────────────────────────────────────────────────────────────
    def resolve(self, citation: str) -> Source | None:
        c = citation.strip()
        if c.startswith("msg:"):
            ref = self.msg_index.get(c[4:])
            return self.sources.get(ref) if ref else None
        return self.sources.get(c)

    def message(self, msg_id: str) -> dict[str, Any] | None:
        src = self.resolve(f"msg:{msg_id}")
        if src is None:
            return None
        return next((m for m in _packets(src.data) if str(m["id"]) == msg_id), None)

    def numbers(self, refs: Iterable[str] | None = None) -> set[float]:
        sources = self.sources.values() if refs is None else self._sources(refs)
        out: set[float] = set()
        for s in sources:
            out |= s.numbers
        return out

    def ips(self) -> set[str]:
        out: set[str] = set()
        for s in self.sources.values():
            out |= s.ips
        return out

    def _sources(self, citations: Iterable[str]) -> list[Source]:
        found = [self.resolve(c) for c in citations]
        return [s for s in found if s is not None]

    def cited_numbers(self, citations: Iterable[str]) -> set[float]:
        """Numbers a claim citing ``citations`` may use: the cited sources (a cited message brings
        its own fields only) plus the alert."""
        out: set[float] = (
            set(self.sources[ALERT_REF].numbers) if ALERT_REF in self.sources else set()
        )
        for c in citations:
            c = c.strip()
            if c.startswith("msg:"):
                m = self.message(c[4:])
                if m is not None:
                    out |= Source("_", "_", {}, m).numbers
            else:
                src = self.resolve(c)
                if src is not None:
                    out |= src.numbers
        return out

    def render(self, refs: Iterable[str] | None = None) -> str:
        chosen = self.sources.values() if refs is None else self._sources(refs)
        return "\n\n".join(s.render() for s in chosen)

    def summary(self) -> list[dict[str, Any]]:
        return [
            {"ref": s.ref, "tool": s.tool, "args": s.args, "messages": len(s.msg_ids)}
            for s in self.sources.values()
        ]
