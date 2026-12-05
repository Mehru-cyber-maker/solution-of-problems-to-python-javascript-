"""Run the agent eval set (FR-49) and report its score.

Modes:

- ``reference`` (offline, default, CI): the rule-based reference analyst
  (:mod:`agent.evals.reference`) stands in for the LLM. Measures the pipeline - tools, ledger,
  checker, guardrails, report - end to end; any regression there shows up as a lower score.
- ``no-llm`` (offline baseline): no provider at all, the deterministic fallback for every case.
- ``live``: the configured provider chain (``LLM_PROVIDER`` / ``LLM_FALLBACK``, real API calls,
  real cost). Run it whenever the prompts change (``PROMPT_VERSION``) and record the score.

A case passes when the decision equals the expected one, the analysis cites at least one of the
case's ``must_cite`` messages, and the citation checker has no unresolved problems. A *false
block* (``block_sender`` where it was not expected) is the critical error and is reported apart.

Usage (needs a PostgreSQL server; a scratch database is created and dropped per run)::

    python -m agent.evals.run_evals \
        --server-url postgresql+asyncpg://postgres@127.0.0.1:5432/postgres \
        --mode reference --out ../docs/evals/agent-eval-reference
"""

from __future__ import annotations

import argparse
import asyncio
import json
import secrets
import tempfile
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from agent.checker import citations_in
from agent.config import AgentConfig
from agent.evals.cases import EvalCase, load_cases, load_recording, mini_bundle_dir, needed_messages
from agent.llm.base import LlmClient
from agent.prompts import PROMPT_VERSION

MODES = ("reference", "no-llm", "live")
# Offline modes use the default agent limits; auto-investigation stays off (the runner drives).
OFFLINE_CFG = AgentConfig(provider="none", fallback="none", auto_investigate=False)


@dataclass
class CaseResult:
    case_id: str
    expected: str
    decision: str | None
    status: str
    decision_ok: bool
    must_cite_ok: bool
    checker_ok: bool
    duration_s: float
    llm_calls: int
    tokens: int
    cost_usd: float | None
    model_recommendation: str | None = None
    degraded_reason: str | None = None
    problems: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.decision_ok and self.must_cite_ok and self.checker_ok

    @property
    def false_block(self) -> bool:
        return self.decision == "block_sender" and self.expected != "block_sender"


@dataclass
class EvalReport:
    mode: str
    prompt_version: str
    models: list[str]
    results: list[CaseResult]
    started_at: float

    @property
    def n(self) -> int:
        return len(self.results)

    def _rate(self, attr: str) -> float:
        return sum(bool(getattr(r, attr)) for r in self.results) / self.n if self.n else 0.0

    @property
    def score(self) -> float:
        return self._rate("passed")

    def summary(self) -> dict[str, Any]:
        costs = [r.cost_usd for r in self.results]
        durations = sorted(r.duration_s for r in self.results)
        by_expected: dict[str, dict[str, int]] = {}
        for r in self.results:
            row = by_expected.setdefault(r.expected, {"cases": 0, "correct": 0})
            row["cases"] += 1
            row["correct"] += r.decision_ok
        return {
            "mode": self.mode,
            "prompt_version": self.prompt_version,
            "models": self.models,
            "cases": self.n,
            "score": round(self.score, 4),
            "decision_accuracy": round(self._rate("decision_ok"), 4),
            "must_cite_rate": round(self._rate("must_cite_ok"), 4),
            "checker_pass_rate": round(self._rate("checker_ok"), 4),
            "false_blocks": sum(r.false_block for r in self.results),
            "missed_blocks": sum(
                r.expected == "block_sender" and r.decision != "block_sender" for r in self.results
            ),
            "by_expected": by_expected,
            "total_cost_usd": None if any(c is None for c in costs) else round(sum(costs), 6),  # type: ignore[arg-type]
            "llm_calls": sum(r.llm_calls for r in self.results),
            "tokens": sum(r.tokens for r in self.results),
            "duration_s_p50": round(durations[len(durations) // 2], 3) if durations else None,
            "duration_s_max": round(durations[-1], 3) if durations else None,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary(),
            "results": [asdict(r) | {"passed": r.passed} for r in self.results],
        }

    def markdown(self) -> str:
        s = self.summary()
        cost = (
            "n/a (price unknown)" if s["total_cost_usd"] is None else f"${s['total_cost_usd']:.4f}"
        )
        lines = [
            f"# Sentinel agent eval - `{self.mode}`",
            "",
            f"Prompt `{self.prompt_version}`; models: {', '.join(self.models) or 'none'}; "
            f"{s['cases']} cases from `backend/agent/evals/cases.jsonl`. Generated by "
            "`python -m agent.evals.run_evals` (see `backend/agent/evals/README.md`).",
            "",
            "| Metric | Value |",
            "|---|---|",
            f"| **Score** (decision + must-cite + checker) | **{s['score']:.0%}** |",
            f"| Decision accuracy | {s['decision_accuracy']:.0%} |",
            f"| Must-cite satisfied | {s['must_cite_rate']:.0%} |",
            f"| Citation checker passed | {s['checker_pass_rate']:.0%} |",
            f"| False blocks (critical) | {s['false_blocks']} |",
            f"| Missed blocks | {s['missed_blocks']} |",
            f"| LLM calls / tokens | {s['llm_calls']} / {s['tokens']:,} |",
            f"| Estimated cost | {cost} |",
            f"| Run time per case p50 / max | {s['duration_s_p50']} s / {s['duration_s_max']} s |",
            "",
            "| Expected | Cases | Correct |",
            "|---|---|---|",
        ]
        for k, v in sorted(s["by_expected"].items()):
            lines.append(f"| {k} | {v['cases']} | {v['correct']} |")
        lines += [
            "",
            "| Case | Expected | Decision | Model rec. | Pass | Notes |",
            "|---|---|---|---|---|---|",
        ]
        for r in self.results:
            notes = []
            if not r.must_cite_ok:
                notes.append("must-cite missing")
            if not r.checker_ok:
                notes.append(f"checker: {len(r.problems)} problem(s)")
            if r.degraded_reason:
                notes.append(f"degraded: {r.degraded_reason}")
            if r.false_block:
                notes.append("**FALSE BLOCK**")
            lines.append(
                f"| {r.case_id} | {r.expected} | {r.decision} | {r.model_recommendation or '-'} | "
                f"{'yes' if r.passed else 'no'} | {'; '.join(notes).replace('|', '/')} |"
            )
        return "\n".join(lines) + "\n"


def _cited(analysis: dict[str, Any] | None) -> set[str]:
    if not analysis:
        return set()
    out: set[str] = set()
    for f in analysis.get("findings") or []:
        out |= {str(c) for c in f.get("citations") or []}
        out |= set(citations_in(str(f.get("claim", ""))))
    for key in ("summary", "rationale"):
        out |= set(citations_in(str(analysis.get(key, ""))))
    return out


async def seed(state: Any, cases: Sequence[EvalCase]) -> int:
    """Store the messages the cases need and their alerts, as the stream consumers would."""
    from app.consumers import make_alert_handler, persist_messages

    msgs = needed_messages(cases, load_recording())
    async with state.sessions() as db, db.begin():
        for i in range(0, len(msgs), 2000):
            await persist_messages(db, msgs[i : i + 2000])
        alerts = [c.alert_model() for c in cases]
        await make_alert_handler(state)(db, [(f"{i}-0", a) for i, a in enumerate(alerts)])
    return len(msgs)


async def run_cases(
    state: Any,
    cases: Sequence[EvalCase],
    *,
    mode: str,
    llm: LlmClient | None,
    bundle_dir: Path,
    cfg: AgentConfig = OFFLINE_CFG,
) -> EvalReport:
    """Investigate every case with a fresh agent run; the database must already be seeded."""
    from agent.llm.guard import Scrubber
    from agent.runner import SentinelAgent
    from agent.steps import MemoryStepSink
    from agent.store import DbAgentStore
    from agent.tools.backend import DbToolBackend
    from agent.tools.models import BundleModelProvider
    from ml.config import MlConfig

    tools = DbToolBackend(
        state,
        models=BundleModelProvider(bundle_dir),
        feature_context=MlConfig(drones=2).feature_context(),
        flood=cfg.flood,
    )
    agent = SentinelAgent(
        cfg=cfg,
        tools=tools,
        store=DbAgentStore(state.sessions, state.clock),
        llm=llm,
        sink=MemoryStepSink(),
        protected=lambda: tools.protected_endpoints,
        clock=state.clock,
        scrubber=Scrubber.from_env(),
        metrics=state.metrics,
    )
    report = EvalReport(mode, PROMPT_VERSION, [], [], time.time())
    models: dict[str, None] = {}
    for case in cases:
        out = await agent.investigate(
            case.alert_model().alert_id, trigger="manual", requested_by="eval"
        )
        assert out is not None  # manual runs are never deduplicated  # noqa: S101
        for m in out.usage.get("models", []):
            models.setdefault(m, None)
        cited = _cited(out.analysis)
        report.results.append(
            CaseResult(
                case_id=case.case_id,
                expected=case.expected,
                decision=out.decision,
                status=out.status,
                decision_ok=out.decision == case.expected,
                must_cite_ok=bool(cited & set(case.must_cite)),
                checker_ok=bool(out.checker and out.checker["ok"]),
                duration_s=round(out.duration_s, 3),
                llm_calls=int(out.usage.get("llm_calls", 0)),
                tokens=int(out.usage.get("input_tokens", 0))
                + int(out.usage.get("output_tokens", 0))
                + int(out.usage.get("cache_read_tokens", 0))
                + int(out.usage.get("cache_write_tokens", 0)),
                cost_usd=out.usage.get("cost_usd"),
                model_recommendation=next(
                    (
                        s.data.get("model_recommendation")
                        for s in out.steps
                        if s.kind.value == "decision"
                    ),
                    None,
                ),
                degraded_reason=out.degraded_reason,
                problems=list((out.checker or {}).get("problems", [])),
            )
        )
    report.models = list(models)
    return report


def llm_for(mode: str) -> tuple[LlmClient | None, AgentConfig]:
    if mode == "reference":
        from agent.evals.reference import reference_script
        from agent.llm.scripted import ScriptedLlm

        return ScriptedLlm(reference_script, name="reference"), OFFLINE_CFG
    if mode == "no-llm":
        return None, OFFLINE_CFG
    from dataclasses import replace

    from agent.llm import build_llm

    cfg = replace(AgentConfig.from_env(), auto_investigate=False)
    cfg.validate()
    llm = build_llm(cfg)
    if llm is None:
        raise SystemExit("--mode live needs LLM_PROVIDER (and its credentials) to be configured")
    return llm, cfg


async def _run_on_server(server_url: str, mode: str, cases: Sequence[EvalCase]) -> EvalReport:
    import asyncpg

    from app.config import BackendConfig, TimescaleMode
    from app.db import migrate
    from app.main import create_app

    admin = server_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    name = f"sentinel_eval_{secrets.token_hex(4)}"
    base, _, _ = server_url.rpartition("/")
    url = f"{base}/{name}"
    conn = await asyncpg.connect(admin)
    try:
        await conn.execute(f'CREATE DATABASE "{name}"')
    finally:
        await conn.close()
    try:
        await asyncio.to_thread(migrate.upgrade, url, timescale=TimescaleMode.OPTIONAL)
        cfg = BackendConfig(
            database_url=url,
            jwt_secret=secrets.token_urlsafe(48),
            consumers_enabled=False,
            ws_enabled=False,
            timescale=TimescaleMode.OPTIONAL,
        )
        app = create_app(cfg, agent_cfg=OFFLINE_CFG, agent_llm=None)
        async with app.router.lifespan_context(app):
            state = app.state.sentinel
            await seed(state, cases)
            llm, agent_cfg = llm_for(mode)
            with tempfile.TemporaryDirectory() as tmp:
                bundle = mini_bundle_dir(Path(tmp) / "bundle")
                return await run_cases(
                    state, cases, mode=mode, llm=llm, bundle_dir=bundle, cfg=agent_cfg
                )
    finally:
        conn = await asyncpg.connect(admin)
        try:
            await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        finally:
            await conn.close()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Run the Sentinel agent eval set.")
    p.add_argument("--server-url", required=True, help="PostgreSQL server (admin) URL")
    p.add_argument("--mode", choices=MODES, default="reference")
    p.add_argument("--live", action="store_true", help="shorthand for --mode live")
    p.add_argument("--cases", default="", help="comma-separated case IDs (default: all)")
    p.add_argument("--out", type=Path, help="write <out>.md and <out>.json")
    p.add_argument("--min-score", type=float, default=0.0, help="exit 1 below this score (CI gate)")
    args = p.parse_args(argv)
    mode = "live" if args.live else args.mode
    cases = load_cases()
    if args.cases:
        wanted = set(args.cases.split(","))
        cases = [c for c in cases if c.case_id in wanted]
    from ml.config import disable_outbound_telemetry

    disable_outbound_telemetry()
    report = asyncio.run(_run_on_server(args.server_url, mode, cases))
    s = report.summary()
    print(json.dumps(s, indent=2))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.with_suffix(".md").write_text(report.markdown(), encoding="utf-8")
        args.out.with_suffix(".json").write_text(
            json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8"
        )
    if s["false_blocks"] or s["score"] < args.min_score:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
