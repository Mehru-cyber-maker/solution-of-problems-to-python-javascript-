"""The ``decide`` node's guardrails (FR-41, FR-45, NFR-15): code has the last word.

The model recommends; this function decides what Sentinel actually does with the recommendation.
None of these checks read model text, so instructions injected into packets cannot pass them:

- ``block_sender`` stands only if the alert is an attack, its score reaches the threshold, the
  alert's evidence packets include a sender that is not a configured drone or GCS endpoint, and the
  citation checker has no unresolved problems. Otherwise it becomes ``monitor``.
- For a ``flooding`` alert, ``block_sender`` also needs one of those outside senders to be a
  *sustained* flooder, as measured by the traffic statistics (ADR-0016, ``agent.flood``): a short
  burst stays ``monitor``.
- ``dismiss`` stands only if every evidence packet comes from a configured endpoint (there is no
  outside sender to explain); otherwise it becomes ``monitor``. Dismissing stays a human action:
  the recommendation changes no alert status.
- Without a model analysis (outage, budget, refusal) the decision is always ``monitor``.

``monitor`` is always allowed: it changes nothing.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

DEFAULT_THRESHOLD = 0.5


@dataclass(frozen=True)
class Sender:
    src_ip: str
    src_port: int
    sys_id: int

    def __str__(self) -> str:
        return f"{self.src_ip}:{self.src_port} (sys_id {self.sys_id})"


@dataclass
class Decision:
    action: str
    model_recommendation: str | None
    guardrails: list[str] = field(default_factory=list)
    suspects: list[Sender] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "model_recommendation": self.model_recommendation,
            "guardrails": self.guardrails,
            "suspects": [s.__dict__ for s in self.suspects],
        }


def suspects_in(
    evidence: Iterable[dict[str, Any]], protected: frozenset[tuple[str, int]]
) -> list[Sender]:
    """Senders in the evidence packets that are not configured drone/GCS endpoints."""
    seen: dict[Sender, None] = {}
    for item in evidence:
        m = item.get("msg", item)
        endpoint = (str(m.get("src_ip")), int(m.get("src_port", -1)))
        if endpoint not in protected:
            seen.setdefault(Sender(endpoint[0], endpoint[1], int(m.get("sys_id", -1))), None)
    return list(seen)


def decide(
    *,
    attack_type: str,
    score: float,
    recommendation: str | None,
    checker_ok: bool,
    evidence: list[dict[str, Any]],
    protected: frozenset[tuple[str, int]],
    threshold: float | None,
    degraded_reason: str | None = None,
    sustained_flooders: frozenset[tuple[str, int]] | None = None,
) -> Decision:
    suspects = suspects_in(evidence, protected)
    d = Decision(action="monitor", model_recommendation=recommendation, suspects=suspects)
    if degraded_reason is not None or recommendation is None:
        d.guardrails.append(
            "No model analysis "
            f"({degraded_reason or 'none produced'}): "
            "the deterministic fallback recommends monitor."
        )
        return d
    if recommendation == "monitor":
        return d
    thr = DEFAULT_THRESHOLD if threshold is None else threshold
    if recommendation == "block_sender":
        refusals = []
        if attack_type == "normal":
            refusals.append("the alert is not classified as an attack")
        if score < thr:
            refusals.append(f"the alert score {score:.3f} is below the threshold {thr:.3f}")
        if not suspects:
            refusals.append("every evidence packet comes from a configured drone or GCS endpoint")
        if not checker_ok:
            refusals.append("the analysis has unresolved citation-checker problems")
        if attack_type == "flooding" and suspects:
            sustained = sustained_flooders or frozenset()
            if not any((s.src_ip, s.src_port) in sustained for s in suspects):
                refusals.append(
                    "no outside sender in the evidence kept up the flood rate long enough: a "
                    "short burst stays monitor (ADR-0016)"
                    if sustained_flooders is not None
                    else "no traffic statistics show a sustained flood (ADR-0016)"
                )
        if refusals:
            d.guardrails.append("block_sender downgraded to monitor: " + "; ".join(refusals) + ".")
            return d
        d.action = "block_sender"
        return d
    if recommendation == "dismiss":
        if suspects:
            d.guardrails.append(
                "dismiss downgraded to monitor: the evidence includes a sender that is not a "
                "configured endpoint (" + ", ".join(map(str, suspects[:3])) + ")."
            )
            return d
        d.action = "dismiss"
        return d
    d.guardrails.append(f"unknown recommendation {recommendation!r}: monitor instead.")
    return d
