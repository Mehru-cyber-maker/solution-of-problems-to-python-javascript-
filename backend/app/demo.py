"""Drone Anatomy "Run demo" (ADR-0015): play one *catalogued* attack scenario against the local
simulation, as ``python -m attacks run scenarios/<file>.yaml`` in a child process.

Guard rails (CLAUDE.md "Safety and scope"):

* only when ``DEMO_MODE=true``, only for admins (the router), only scenario IDs the component
  catalogue lists for a *simulated* threat - there is no parameter the caller can set;
* the scenario file must resolve inside ``<DEMO_REPO_ROOT>/scenarios``;
* the attack simulator applies its own localhost guard and rate/duration caps to every run;
* one run at a time (a second request gets 409); a run that outlives ``DEMO_TIMEOUT_S`` is stopped
  with SIGINT (the simulator's kill switch writes its ``end`` labels), then killed;
* start and finish are written to the audit log;
* the child gets an allow-listed environment: no database URL, JWT secret or other backend secret.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import uuid
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import audit
from app.config import BackendConfig

log = logging.getLogger("backend.demo")

ENV_ALLOW = ("PATH", "HOME", "LANG", "LC_ALL", "PYTHONPATH", "VIRTUAL_ENV", "TZ")
ENV_PREFIXES = ("ATTACK_", "SENSOR_")
STOP_GRACE_S = 10.0


class DemoBusyError(RuntimeError):
    """A demo run is already in progress."""


class ScenarioUnavailableError(RuntimeError):
    """The catalogued scenario file is missing or outside the scenarios directory."""


@dataclass
class DemoRun:
    run_id: uuid.UUID
    scenario_id: str
    scenario: str
    requested_by: str
    started_at: float
    status: str = "running"  # running | completed | failed | timeout
    finished_at: float | None = None
    exit_code: int | None = None
    stderr_tail: deque[str] = field(default_factory=lambda: deque(maxlen=20))

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "scenario_id": self.scenario_id,
            "scenario": self.scenario,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "exit_code": self.exit_code,
            "requested_by": self.requested_by,
        }


def child_env(cfg: BackendConfig, env: Mapping[str, str] | None = None) -> dict[str, str]:
    """The child's environment: allow-listed names, simulator settings, and its own Redis URL."""
    src = os.environ if env is None else env
    out = {k: v for k, v in src.items() if k in ENV_ALLOW or k.startswith(ENV_PREFIXES)}
    if cfg.demo_redis_url:
        out["REDIS_URL"] = cfg.demo_redis_url
    return out


def resolve_scenario(cfg: BackendConfig, scenario: str) -> Path:
    root = Path(cfg.demo_repo_root).resolve()
    base = (root / "scenarios").resolve()
    path = (root / scenario).resolve()
    if not path.is_relative_to(base) or path.suffix != ".yaml" or not path.is_file():
        raise ScenarioUnavailableError(scenario)
    return path


class DemoRunner:
    """Holds the one current (or last) demo run."""

    def __init__(
        self,
        cfg: BackendConfig,
        sessions: async_sessionmaker[AsyncSession],
        clock: Callable[[], float],
        *,
        argv: Callable[[Path], list[str]] | None = None,
    ) -> None:
        self.cfg = cfg
        self.sessions = sessions
        self.clock = clock
        self.argv = argv or (lambda p: [cfg.demo_python, "-m", "attacks", "run", str(p)])
        self.current: DemoRun | None = None
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None

    @property
    def busy(self) -> bool:
        return self.current is not None and self.current.status == "running"

    async def start(
        self,
        scenario_id: str,
        scenario: str,
        *,
        actor: str,
        actor_id: uuid.UUID | None,
        reason: str,
        ip: str | None,
        audit_data: dict[str, Any],
    ) -> DemoRun:
        async with self._lock:
            if self.busy:
                raise DemoBusyError(scenario_id)
            path = resolve_scenario(self.cfg, scenario)
            run = DemoRun(uuid.uuid4(), scenario_id, scenario, actor, float(self.clock()))
            proc = await asyncio.create_subprocess_exec(
                *self.argv(path),
                cwd=str(Path(self.cfg.demo_repo_root).resolve()),
                env=child_env(self.cfg),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,  # a signal to the backend does not reach the child
            )
            self.current = run
            async with self.sessions() as db, db.begin():
                await audit.record(
                    db,
                    actor=actor,
                    actor_id=actor_id,
                    action="demo.run",
                    target_type="scenario",
                    target_id=scenario_id,
                    reason=reason,
                    ip=ip,
                    data={"run_id": str(run.run_id), "scenario": scenario, **audit_data},
                )
            self._task = asyncio.create_task(self._watch(run, proc, actor, actor_id))
            return run

    async def _drain(self, run: DemoRun, proc: asyncio.subprocess.Process) -> None:
        if proc.stderr is None:
            return
        async for line in proc.stderr:
            run.stderr_tail.append(line.decode("utf-8", "replace").rstrip()[:500])

    async def _watch(
        self,
        run: DemoRun,
        proc: asyncio.subprocess.Process,
        actor: str,
        actor_id: uuid.UUID | None,
    ) -> None:
        drain = asyncio.create_task(self._drain(run, proc))
        timed_out = False
        try:
            await asyncio.wait_for(proc.wait(), timeout=self.cfg.demo_timeout_s)
        except TimeoutError:
            timed_out = True
            await self._stop(proc)
        finally:
            if proc.returncode is None:  # cancelled (shutdown): never leave a child running
                await self._stop(proc)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(drain, timeout=2)
        run.exit_code = proc.returncode
        run.finished_at = float(self.clock())
        run.status = "timeout" if timed_out else ("completed" if run.exit_code == 0 else "failed")
        if run.status != "completed":
            log.warning(
                "demo run did not complete",
                extra={
                    "run_id": str(run.run_id),
                    "status": run.status,
                    "tail": list(run.stderr_tail),
                },
            )
        try:
            async with self.sessions() as db, db.begin():
                await audit.record(
                    db,
                    actor=actor,
                    actor_id=actor_id,
                    action="demo.finish",
                    target_type="scenario",
                    target_id=run.scenario_id,
                    data={
                        "run_id": str(run.run_id),
                        "status": run.status,
                        "exit_code": run.exit_code,
                        "duration_s": round(run.finished_at - run.started_at, 3),
                    },
                )
        except Exception:  # the run is over either way; the start is already audited
            log.exception("demo finish not audited", extra={"run_id": str(run.run_id)})

    @staticmethod
    async def _stop(proc: asyncio.subprocess.Process) -> None:
        with contextlib.suppress(ProcessLookupError):
            proc.send_signal(signal.SIGINT)  # the simulator's kill switch writes end labels
        try:
            await asyncio.wait_for(proc.wait(), timeout=STOP_GRACE_S)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()

    async def aclose(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
