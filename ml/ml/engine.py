"""The inference engine (FR-23, FR-24, FR-25): messages in, alerts out. No I/O.

Per message, in capture-time order:

1. **window close:** when a message's ``ts`` passes the next 100 ms boundary, every drone's 1 s
   window ending at that boundary is scored (all drones in one batch) - the same
   ``SlidingWindows`` code the dataset builder uses, so training and serving see identical features;
2. **fast path:** the per-message rules (ml.rules.FastPathRules) alert without waiting for a window;
3. **de-duplication:** one open alert per (drone, attack type, attacker endpoint). A repeat within
   ``dedup_window_s`` of the last hit adds evidence and is re-published under the *same*
   ``alert_id`` at most every ``update_interval_s`` (the backend upserts by ``alert_id``); after
   ``dedup_window_s`` of silence the incident is closed and the next hit opens a new alert.

**Live settings (ADR-0008):** :meth:`InferenceEngine.apply_settings` swaps the thresholds (global
and per attack type) and the fast-path rule switches between two messages. Each value comes from
the latest ``mav:settings`` snapshot if set there, else from the environment (``ML_*``), else from
the model bundle.

``alert_id`` is a UUIDv5 of the key and the first evidence message ID, so re-processing the same
stream entries (at-least-once delivery after a restart) reproduces the same IDs.

Evidence for a model alert: the window's messages from senders outside the configured system
(unknown endpoint or sys_id), else the messages of the types the attack class is about, else the
window's latest messages. The attacker endpoint is the most frequent suspect sender. The block
target the agent later proposes is derived from these evidence packets (CLAUDE.md agent rules).
"""

from __future__ import annotations

import time
import uuid
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from dronenet_common import SCHEMA_VERSION, Alert, AlertStatus, AttackType, DetectionSettings
from dronenet_common.features import (
    WINDOW_S,
    SlidingWindows,
    WindowResult,
    hop_end,
    hop_index,
    to_vector,
)
from ml.bundle import ModelBundle, decide
from ml.components import affected_components
from ml.config import MlConfig
from ml.explain import Explainer
from ml.io import Msg, stream_id_key
from ml.rules import (
    GPS_MESSAGES,
    MISSION_WRITE,
    PARAM_WRITE,
    TELEMETRY_MESSAGES,
    FastPathRules,
    RuleHit,
)

ALERT_NS = uuid.UUID("5d0c6a3e-8f0e-4f7b-9a43-2f4b1c1d7e10")
TYPE_MESSAGES: dict[str, frozenset[str]] = {
    "gps_tampering": GPS_MESSAGES,
    "telemetry_tampering": TELEMETRY_MESSAGES,
    "param_tampering": PARAM_WRITE | frozenset({"PARAM_REQUEST_LIST", "PARAM_REQUEST_READ"}),
    "mission_tampering": MISSION_WRITE,
    "command_injection": frozenset({"COMMAND_LONG", "COMMAND_INT", "SET_MODE"}),
    "flooding": frozenset({"HEARTBEAT", "PARAM_REQUEST_LIST", "PARAM_REQUEST_READ"}),
}
WINDOW_EVIDENCE = 20

Endpoint = tuple[str, int]


@dataclass
class _Open:
    alert_id: str
    ts: float
    drone_id: int
    attack_type: AttackType
    score: float
    evidence: dict[str, Msg]  # stream_id -> message (insertion order = first seen)
    shap: list[list[Any]]
    model_version: str
    last_hit: float
    last_published: float
    dirty: bool = False

    def to_alert(self) -> Alert:
        ev = sorted(self.evidence, key=stream_id_key)
        return Alert(
            schema_version=SCHEMA_VERSION,
            alert_id=uuid.UUID(self.alert_id),
            ts=self.ts,
            drone_id=self.drone_id,
            attack_type=self.attack_type,
            score=round(min(max(self.score, 0.0), 1.0), 6),
            evidence_msg_ids=ev,
            shap_top_features=[(str(n), float(v)) for n, v in self.shap],
            model_version=self.model_version,
            affected_components=affected_components(self.attack_type, self.evidence.values()),
            status=AlertStatus.OPEN,
        )


@dataclass
class AlertBook:
    """De-duplication of alerts (FR-25)."""

    dedup_window_s: float = 10.0
    update_interval_s: float = 2.0
    max_evidence: int = 50
    open: dict[tuple[int, str, Endpoint | None], _Open] = field(default_factory=dict)
    stats: Counter[str] = field(default_factory=Counter)

    def hit(
        self,
        *,
        ts: float,
        drone_id: int,
        attack_type: AttackType,
        endpoint: Endpoint | None,
        score: float,
        evidence: Sequence[Msg],
        shap: list[list[Any]],
        model_version: str,
    ) -> list[Alert]:
        self._expire(ts)
        key = (drone_id, attack_type.value, endpoint)
        cur = self.open.get(key)
        if cur is None:
            if not evidence:
                return []
            first = min(evidence, key=lambda m: stream_id_key(m.stream_id)).stream_id
            name = f"{drone_id}|{attack_type.value}|{endpoint}|{first}"
            cur = _Open(
                alert_id=str(uuid.uuid5(ALERT_NS, name)),
                ts=ts,
                drone_id=drone_id,
                attack_type=attack_type,
                score=score,
                evidence={},
                shap=shap,
                model_version=model_version,
                last_hit=ts,
                last_published=ts,
            )
            self._add_evidence(cur, evidence)
            self.open[key] = cur
            self.stats["alerts_new"] += 1
            return [cur.to_alert()]
        cur.last_hit = ts
        before = len(cur.evidence)
        self._add_evidence(cur, evidence)
        if score > cur.score:
            cur.score = score
            cur.dirty = True
        cur.dirty |= len(cur.evidence) != before
        return self.flush(ts)

    def flush(self, now: float) -> list[Alert]:
        """Re-publish grown alerts whose update interval has elapsed."""
        out = []
        for cur in self.open.values():
            if cur.dirty and now - cur.last_published >= self.update_interval_s:
                cur.dirty = False
                cur.last_published = now
                self.stats["alerts_updated"] += 1
                out.append(cur.to_alert())
        self._expire(now)
        return out

    def _add_evidence(self, cur: _Open, evidence: Sequence[Msg]) -> None:
        for m in evidence:
            if len(cur.evidence) >= self.max_evidence:
                break
            cur.evidence.setdefault(m.stream_id, m)

    def _expire(self, now: float) -> None:
        for key in [k for k, v in self.open.items() if now - v.last_hit > self.dedup_window_s]:
            cur = self.open.pop(key)
            if cur.dirty:  # never drop collected evidence silently
                self.stats["alerts_closed_with_pending_update"] += 1


@dataclass
class WindowScore:
    window: WindowResult
    proba: np.ndarray
    anomaly: float


class InferenceEngine:
    def __init__(
        self,
        bundle: ModelBundle,
        cfg: MlConfig,
        *,
        on_window: Callable[[WindowScore], None] | None = None,
    ) -> None:
        self.bundle = bundle.for_serving()
        self.cfg = cfg
        self.thresholds: dict[str, float] = {}
        self.attack_thresholds: dict[str, float] = {}
        self.settings_id: str | None = None
        self.known_endpoints = cfg.known_endpoints
        self.known_sys_ids = cfg.known_sys_ids
        self.windows = SlidingWindows(cfg.feature_context())
        self.rules = FastPathRules(
            cfg.known_sys_ids,
            cfg.known_endpoints,
            cfg.drone_sys_ids,
            cooldown_s=cfg.dedup_window_s,
        )
        self.apply_settings(None)
        self.book = AlertBook(cfg.dedup_window_s, cfg.update_interval_s, cfg.max_evidence)
        self.explainer = Explainer(bundle)
        self.on_window = on_window
        self.next_k: int | None = None  # the next window to close ends at hop_end(next_k)
        self.latest_ts = 0.0
        self.stats: Counter[str] = Counter()
        self.window_latency_ms: list[float] = []  # per scored batch, drained by the service

    # ── settings ─────────────────────────────────────────────────────────────────────────────
    def apply_settings(self, settings: DetectionSettings | None) -> None:
        """Use ``settings`` (None = environment and bundle only) from the next message on."""
        bundle_th = self.bundle.thresholds

        def pick(live: float | None, env: float | None, key: str) -> float:
            return float(next(v for v in (live, env, bundle_th[key]) if v is not None))

        self.thresholds = {
            "xgb": pick(settings and settings.xgb_threshold, self.cfg.xgb_threshold, "xgb"),
            "iforest": pick(
                settings and settings.iforest_threshold, self.cfg.iforest_threshold, "iforest"
            ),
        }
        per_type = settings.attack_thresholds.model_dump() if settings else {}
        self.attack_thresholds = {k: float(v) for k, v in per_type.items() if v is not None}
        if settings is None:
            self.rules.enabled = dict.fromkeys(self.rules.enabled, True)
        else:
            self.rules.enabled = {k: bool(v) for k, v in settings.rules.model_dump().items()}
        self.settings_id = str(settings.settings_id) if settings else None

    def active_settings(self) -> dict[str, Any]:
        """What is in force now (logged and shown on /readyz)."""
        return {
            "settings_id": self.settings_id,
            "thresholds": dict(self.thresholds),
            "attack_thresholds": dict(self.attack_thresholds),
            "rules": dict(self.rules.enabled),
        }

    # ── input ────────────────────────────────────────────────────────────────────────────────
    def process(self, m: Msg) -> list[Alert]:
        out = self.advance(m.ts, inclusive=False)
        self.windows.add(m)
        self.latest_ts = max(self.latest_ts, m.ts)
        self.stats["messages"] += 1
        for hit in self.rules.check(m):
            self.stats["rule_hits"] += 1
            out += self._from_rule(hit)
        return out

    @property
    def next_end(self) -> float | None:
        """When the next window closes (None before the first message)."""
        return None if self.next_k is None else hop_end(self.next_k)

    def advance(self, now: float, *, inclusive: bool = True) -> list[Alert]:
        """Score every window that ends before ``now`` (or at it, if inclusive).

        Window ends come from integer hop indices, exactly as in ``iter_windows`` (ADR-0009).
        """
        if self.next_k is None:
            self.next_k = hop_index(now)
            return []
        out: list[Alert] = []
        while True:
            end = hop_end(self.next_k)
            if not (now > end or (inclusive and now >= end)):
                break
            if end - WINDOW_S >= self.latest_ts:
                # Every window from here on is empty (and empty windows are not scored): jump to
                # the hop that ``now`` belongs to instead of stepping through a long silence.
                k = hop_index(now)
                if inclusive and hop_end(k) == now:
                    k += 1
                self.next_k = max(self.next_k, k)
                break
            out += self._close(end)
            self.next_k += 1
        out += self.book.flush(now)
        return out

    # ── windows ──────────────────────────────────────────────────────────────────────────────
    def _close(self, end: float) -> list[Alert]:
        wins = [self.windows.compute(d, end) for d in self.windows.drones()]
        wins = [w for w in wins if w.n_messages >= self.cfg.min_window_messages]
        if not wins:
            return []
        t0 = time.perf_counter()
        x = np.array([to_vector(w.features) for w in wins], dtype=np.float64)
        proba, anomaly = self.bundle.predict(x)
        out: list[Alert] = []
        for i, w in enumerate(wins):
            self.stats["windows_scored"] += 1
            if self.on_window is not None:
                self.on_window(WindowScore(w, proba[i], float(anomaly[i])))
            d = decide(proba[i], float(anomaly[i]), self.thresholds, self.attack_thresholds)
            if d is None:
                continue
            self.stats[f"window_alerts_{d.source}"] += 1
            evidence, endpoint = self._evidence(w, d.attack_type.value)
            shap = self.explainer.top_features(x[i], d.class_index, self.cfg.shap_top_k)
            version = (
                self.bundle.model_version if d.source == "xgb" else self.bundle.iforest_version
            )
            out += self.book.hit(
                ts=w.window_end,
                drone_id=w.drone_id,
                attack_type=d.attack_type,
                endpoint=endpoint,
                score=d.score,
                evidence=evidence,
                shap=shap,
                model_version=version,
            )
        self.window_latency_ms.append((time.perf_counter() - t0) * 1000 / len(wins))
        return out

    def _suspect(self, m: Msg) -> bool:
        return m.endpoint not in self.known_endpoints or m.sys_id not in self.known_sys_ids

    def _evidence(self, w: WindowResult, attack_type: str) -> tuple[list[Msg], Endpoint | None]:
        msgs: list[Msg] = list(w.messages)  # type: ignore[arg-type]
        suspects = [m for m in msgs if self._suspect(m)]
        if suspects:
            endpoint = Counter(m.endpoint for m in suspects).most_common(1)[0][0]
            ev = [m for m in suspects if m.endpoint == endpoint]
            return ev[-WINDOW_EVIDENCE:], endpoint
        types = TYPE_MESSAGES.get(attack_type, frozenset())
        typed = [m for m in msgs if m.msg_type in types]
        return (typed or msgs)[-WINDOW_EVIDENCE:], None

    # ── rules ────────────────────────────────────────────────────────────────────────────────
    def _from_rule(self, hit: RuleHit) -> list[Alert]:
        return self.book.hit(
            ts=hit.ts,
            drone_id=hit.drone_id,
            attack_type=hit.attack_type,
            endpoint=hit.endpoint,
            score=1.0,
            evidence=list(hit.evidence),  # type: ignore[arg-type]
            shap=[],
            model_version=hit.model_version,
        )
