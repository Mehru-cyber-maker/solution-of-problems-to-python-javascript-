"""Labels (FR-10): write a ``start``/``end`` pair to ``mav:labels`` around every attack phase.

The ``end`` label is written in a ``finally`` block, so Ctrl-C, a crash or a clean finish all
leave a matched pair - the dataset builder (Phase 3c) relies on this to bound each attack
interval. The label carries the attacker endpoint and target, which the builder uses to label
windows.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Protocol

from dronenet_common import AttackType, Label, streams

log = logging.getLogger("attacks.labels")


class StreamWriter(Protocol):
    def xadd(self, name: str, fields: dict[str, str], *, maxlen: int, approximate: bool) -> Any: ...


class LabelWriter:
    """Writes labels for one scenario run (one ``run_id``) to ``mav:labels``."""

    def __init__(self, redis: StreamWriter, scenario_id: str, *, clock: Any = time.time) -> None:
        self.redis = redis
        self.scenario_id = scenario_id
        self.run_id = str(uuid.uuid4())
        self.clock = clock

    def _write(
        self,
        phase: str,
        attack_type: AttackType,
        target_sys_id: int,
        attacker: dict[str, Any],
        params: dict[str, Any],
        first_malicious_offset_s: float | None = None,
    ) -> float:
        ts = self.clock()
        fields: dict[str, Any] = {
            "schema_version": 1,
            "label_id": str(uuid.uuid4()),
            "scenario_id": self.scenario_id,
            "run_id": self.run_id,
            "attack_type": attack_type.value,
            "phase": phase,
            "ts": ts,
            "target_sys_id": target_sys_id,
            "attacker": attacker,
            "params": params,
        }
        if first_malicious_offset_s is not None:
            fields["first_malicious_ts"] = ts + first_malicious_offset_s
        label = Label.model_validate(fields)
        self.redis.xadd(
            streams.LABELS,
            streams.encode_entry(label),
            maxlen=streams.MAXLEN[streams.LABELS],
            approximate=True,
        )
        return ts

    @contextmanager
    def phase(
        self,
        attack_type: AttackType,
        target_sys_id: int,
        attacker: dict[str, Any],
        params: dict[str, Any],
        *,
        first_malicious_offset_s: float | None = None,
    ) -> Iterator[None]:
        """Bracket an attack phase with start/end labels; the end is always written.

        ``first_malicious_offset_s``: when, after the start, the attack's signal begins (ADR-0017);
        the start label carries it as ``first_malicious_ts``. The phase's frames must be played
        from the moment this context is entered, so the planned time is the label time + offset.
        """
        self._write("start", attack_type, target_sys_id, attacker, params, first_malicious_offset_s)
        log.info(
            "attack phase start",
            extra={
                "run_id": self.run_id,
                "scenario_id": self.scenario_id,
                "attack_type": attack_type.value,
            },
        )
        try:
            yield
        finally:
            self._write("end", attack_type, target_sys_id, attacker, params)
            log.info(
                "attack phase end",
                extra={
                    "run_id": self.run_id,
                    "scenario_id": self.scenario_id,
                    "attack_type": attack_type.value,
                },
            )
