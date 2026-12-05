"""``ToolBackend`` over the backend's database and the deployed ``ml`` bundle.

Every tool opens its own short transaction. ``block_sender`` is the only tool that changes state,
and only by creating a ``pending`` approval (plus the alert's ``awaiting_approval`` status and an
audit row); the sender to block is derived from the alert's evidence packets, never from model text,
and configured drone/GCS endpoints can never become a target (threat T1).
"""

from __future__ import annotations

import asyncio
import ipaddress
import uuid
from functools import cached_property

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from agent.flood import FloodPolicy, longest_flood_run
from agent.tools.base import ToolContext, ToolError
from agent.tools.models import BundleModelProvider, ModelProvider, ModelUnavailableError
from agent.tools.report import default_title, render_report
from agent.tools.schemas import (
    AnomalyResult,
    BlockSenderArgs,
    BlockSenderResult,
    EndpointStats,
    GenerateReportArgs,
    GetRecentPacketsArgs,
    IncidentsResult,
    PacketsResult,
    ReportResult,
    RunAnomalyModelArgs,
    SearchIncidentsArgs,
    TrafficStatsArgs,
    TrafficStatsResult,
)
from app import approvals
from app import settings_registry as reg
from app.api.alerts import similar_incidents
from app.api.schemas import SenderTarget
from app.convert import (
    alert_contract,
    approval_out,
    dt,
    message_contract,
    report_out,
)
from app.db.models import Alert, Approval, Message, Report
from app.deps import AppState
from dronenet_common import WsMessage
from dronenet_common.features import (
    COMMAND_TYPES,
    FEATURES_VERSION,
    WINDOW_S,
    FeatureContext,
    to_vector,
    window_features,
)

MAX_ENDPOINTS = 20
REPORT_STATS_S = 60.0

# Traffic statistics over the raw hypertable (second resolution; the 1-minute aggregate is too
# coarse for a 60 s look-back). Constant SQL with bound parameters only.
_RANGE = (
    "FROM messages WHERE ts > :since AND ts <= :until "
    "AND (CAST(:drone AS smallint) IS NULL OR drone_id = CAST(:drone AS smallint)) "
)
STATS_BY_ENDPOINT = text(
    "SELECT host(src_ip) AS ip, src_port, "
    "array_agg(DISTINCT sys_id ORDER BY sys_id) AS sys_ids, count(*) AS n, "
    "count(*) FILTER (WHERE NOT signed AND msg_type = ANY(:cmds)) AS unsigned, "
    "date_part('epoch', min(ts))::float8 AS first_ts, "
    "date_part('epoch', max(ts))::float8 AS last_ts "
    + _RANGE
    + "GROUP BY src_ip, src_port ORDER BY n DESC, ip, src_port"
)
# Messages per endpoint per whole second of capture time (the flood measure, ADR-0016).
STATS_PER_SECOND = text(
    "SELECT host(src_ip) AS ip, src_port, floor(date_part('epoch', ts))::bigint AS sec, "
    "count(*) AS n " + _RANGE + "GROUP BY src_ip, src_port, sec"
)
STATS_BY_TYPE = text(
    "SELECT msg_type, count(*) AS n " + _RANGE + "GROUP BY msg_type ORDER BY n DESC, msg_type"
)
STATS_BY_DIRECTION = text(
    "SELECT direction, count(*) AS n " + _RANGE + "GROUP BY direction ORDER BY direction"
)


class DbToolBackend:
    def __init__(
        self,
        state: AppState,
        *,
        models: ModelProvider | None = None,
        feature_context: FeatureContext | None = None,
        flood: FloodPolicy | None = None,
    ) -> None:
        self.state = state
        self.flood = flood or FloodPolicy()
        self.models: ModelProvider = (
            models or state.model_provider or BundleModelProvider(state.cfg.ml_model_dir)
        )
        self._ctx = feature_context

    @cached_property
    def feature_context(self) -> FeatureContext:
        """The legitimate drones and GCS (sensor env vars), as the inference service sees them."""
        if self._ctx is not None:
            return self._ctx
        from ml.config import MlConfig

        return MlConfig.from_env().feature_context()

    @property
    def protected_endpoints(self) -> frozenset[tuple[str, int]]:
        return self.feature_context.known_endpoints

    @cached_property
    def env_thresholds(self) -> dict[str, float | None]:
        """``ML_XGB_THRESHOLD`` / ``ML_IFOREST_THRESHOLD``: the inference service's own fallback."""
        from ml.config import MlConfig

        cfg = MlConfig.from_env()
        return {"xgb": cfg.xgb_threshold, "iforest": cfg.iforest_threshold}

    # ── helpers ─────────────────────────────────────────────────────────────────
    def _now(self) -> float:
        return float(self.state.clock())

    async def _alert(self, db: AsyncSession, alert_id: uuid.UUID, *, lock: bool = False) -> Alert:
        row = await db.get(Alert, alert_id, with_for_update=lock)
        if row is None:
            raise ToolError(f"alert {alert_id} not found")
        return row

    async def _evidence(self, db: AsyncSession, ids: list[str]) -> list[Message]:
        """The stored evidence messages, in the order the alert cites them."""
        return await approvals.evidence_messages(db, ids)

    # ── read-only tools ─────────────────────────────────────────────────────────
    async def get_recent_packets(
        self, args: GetRecentPacketsArgs, ctx: ToolContext
    ) -> PacketsResult:
        until = args.until if args.until is not None else self._now()
        since = until - args.seconds
        if args.msg_ids:
            stmt = select(Message).where(Message.msg_id.in_(args.msg_ids))
        else:
            stmt = select(Message).where(Message.ts > dt(since), Message.ts <= dt(until))
        if args.drone_id is not None:
            stmt = stmt.where(Message.drone_id == args.drone_id)
        if args.sys_id is not None:
            stmt = stmt.where(Message.sys_id == args.sys_id)
        if args.src_ip is not None:
            try:
                stmt = stmt.where(Message.src_ip == str(ipaddress.ip_address(args.src_ip)))
            except ValueError as exc:
                raise ToolError(f"invalid src_ip {args.src_ip!r}") from exc
        if args.src_port is not None:
            stmt = stmt.where(Message.src_port == args.src_port)
        if args.msg_type is not None:
            stmt = stmt.where(Message.msg_type == args.msg_type)
        if args.direction is not None:
            stmt = stmt.where(Message.direction == args.direction.value)
        stmt = stmt.order_by(Message.ts.desc(), Message.msg_id.desc()).limit(args.limit + 1)
        async with self.state.sessions() as db:
            rows = list((await db.execute(stmt)).scalars())
        truncated = len(rows) > args.limit
        messages = [message_contract(r) for r in reversed(rows[: args.limit])]
        if args.msg_ids and messages:
            since, until = messages[0].msg.ts, messages[-1].msg.ts
        return PacketsResult(
            since=since,
            until=until,
            count=len(messages),
            truncated=truncated,
            messages=messages,
        )

    async def get_traffic_stats(
        self, args: TrafficStatsArgs, ctx: ToolContext
    ) -> TrafficStatsResult:
        until = args.until if args.until is not None else self._now()
        since = until - args.seconds
        params = {
            "since": dt(since),
            "until": dt(until),
            "drone": args.drone_id,
            "cmds": sorted(COMMAND_TYPES),
        }
        async with self.state.sessions() as db:
            endpoints = (await db.execute(STATS_BY_ENDPOINT, params)).all()
            by_type = (await db.execute(STATS_BY_TYPE, params)).all()
            by_direction = (await db.execute(STATS_BY_DIRECTION, params)).all()
            seconds = (await db.execute(STATS_PER_SECOND, params)).all()
        total = sum(int(r.n) for r in by_type)
        protected = self.protected_endpoints
        per_second: dict[tuple[str, int], dict[int, int]] = {}
        for r in seconds:
            per_second.setdefault((r.ip, r.src_port), {})[int(r.sec)] = int(r.n)
        return TrafficStatsResult(
            since=since,
            until=until,
            drone_id=args.drone_id,
            total_messages=total,
            rate_per_s=round(total / args.seconds, 3),
            unsigned_commands=sum(int(r.unsigned) for r in endpoints),
            by_type={r.msg_type: int(r.n) for r in by_type},
            by_direction={r.direction: int(r.n) for r in by_direction},
            endpoints=[
                EndpointStats(
                    src_ip=r.ip,
                    src_port=r.src_port,
                    sys_ids=list(r.sys_ids),
                    messages=int(r.n),
                    unsigned_commands=int(r.unsigned),
                    known=(r.ip, r.src_port) in protected,
                    first_ts=r.first_ts,
                    last_ts=r.last_ts,
                    peak_per_s=max(per_second.get((r.ip, r.src_port), {}).values(), default=0),
                    flood_s=longest_flood_run(
                        per_second.get((r.ip, r.src_port), {}), self.flood.rate_per_s
                    ),
                )
                for r in endpoints[:MAX_ENDPOINTS]
            ],
            flood_rate_per_s=self.flood.rate_per_s,
            flood_sustained_s=self.flood.sustained_s,
        )

    async def run_anomaly_model(self, args: RunAnomalyModelArgs, ctx: ToolContext) -> AnomalyResult:
        async with self.state.sessions() as db:
            if args.alert_id is not None:
                alert = await self._alert(db, args.alert_id)
                drone_id, end = alert.drone_id, alert.ts.timestamp()
            else:
                assert args.drone_id is not None  # noqa: S101 - guaranteed by the args validator
                drone_id = args.drone_id
                end = args.window_end if args.window_end is not None else self._now()
            start = round(end - WINDOW_S, 9)
            rows = (
                await db.execute(
                    select(Message)
                    .where(
                        Message.drone_id == drone_id,
                        Message.ts > dt(start),
                        Message.ts <= dt(end),
                    )
                    .order_by(Message.ts, Message.msg_id)
                )
            ).scalars()
            msgs = [message_contract(r).msg for r in rows]
            detection = await reg.read(db, reg.DETECTION_KEYS)
        # Same precedence as the inference service: admin settings, then ML_* env, then bundle.
        overrides = {
            "xgb": detection["detection.xgb_threshold"],
            "iforest": detection["detection.iforest_threshold"],
        }
        per_type = reg.attack_thresholds(detection)
        env = self.env_thresholds
        try:
            loaded = await asyncio.to_thread(self.models.get)
        except ModelUnavailableError as exc:
            raise ToolError(f"anomaly model unavailable: {exc}") from exc
        ctx_features = self.feature_context

        def score() -> AnomalyResult:
            from ml.bundle import attack_class, decide

            bundle = loaded.bundle
            features = window_features(msgs, ctx_features, drone_id)
            x = np.array([to_vector(features)], dtype=np.float64)
            proba, anomaly = bundle.predict(x)
            thresholds = {
                k: float(next(x for x in (v, env.get(k), bundle.thresholds[k]) if x is not None))
                for k, v in overrides.items()
            }
            decision = decide(proba[0], float(anomaly[0]), thresholds, per_type) if msgs else None
            cls = decision.class_index if decision else attack_class(proba[0])
            return AnomalyResult(
                drone_id=drone_id,
                window_start=start,
                window_end=end,
                n_messages=len(msgs),
                features=features,
                probabilities={
                    c: round(float(p), 6) for c, p in zip(bundle.classes, proba[0], strict=True)
                },
                anomaly_score=round(float(anomaly[0]), 6),
                thresholds=thresholds,
                attack_thresholds=per_type,
                threshold_source={
                    k: (
                        "settings"
                        if v is not None
                        else "environment" if env.get(k) is not None else "bundle"
                    )
                    for k, v in overrides.items()
                },
                decision=decision.attack_type if decision else None,
                decision_source=decision.source if decision else None,  # type: ignore[arg-type]
                score=round(decision.score, 6) if decision else None,
                shap_top_features=[
                    (str(f), float(v)) for f, v in loaded.explainer.top_features(x[0], cls)
                ],
                model_version=bundle.model_version,
                iforest_version=bundle.iforest_version,
                features_version=FEATURES_VERSION,
            )

        return await asyncio.to_thread(score)

    async def search_similar_incidents(
        self, args: SearchIncidentsArgs, ctx: ToolContext
    ) -> IncidentsResult:
        async with self.state.sessions() as db:
            parts = [args.query] if args.query else []
            if args.alert_id is not None:
                a = await self._alert(db, args.alert_id)
                parts.append(
                    f"{a.attack_type} drone {a.drone_id} "
                    + " ".join(str(f[0]) for f in a.shap_top_features or [])
                    + " "
                    + " ".join(a.affected_components or [])
                )
            query = " ".join(parts).strip()
            matches = await similar_incidents(db, self.state, query, args.k)
        return IncidentsResult(query=query, matches=matches)

    # ── the one state-changing tool: a pending approval, nothing more ───────────
    async def block_sender(self, args: BlockSenderArgs, ctx: ToolContext) -> BlockSenderResult:
        """A pending approval for the evidence sender (``app.approvals.request_block``, shared with
        the analyst endpoint); an admin decides it, and only that decision writes mav:control."""
        if self._ctx is not None and self.state.feature_context is None:
            self.state.feature_context = self._ctx
        async with self.state.sessions() as db, db.begin():
            try:
                req = await approvals.request_block(
                    db,
                    self.state,
                    alert_id=args.alert_id,
                    requested_by=ctx.actor,
                    actor=ctx.actor,
                    reason=args.reason,
                    now=self._now(),
                    run_id=ctx.run_id,
                )
            except LookupError as exc:
                raise ToolError(str(exc)) from exc
            out = approval_out(req.approval) if req.approval is not None else None
        return BlockSenderResult(
            outcome=req.outcome,
            detail=req.detail,
            target=SenderTarget(**req.target) if req.target else None,
            target_evidence=req.target_evidence,
            approval=out,
        )

    # ── reports ─────────────────────────────────────────────────────────────────
    async def generate_report(self, args: GenerateReportArgs, ctx: ToolContext) -> ReportResult:
        now = self._now()
        async with self.state.sessions() as db:
            row = await self._alert(db, args.alert_id)
            alert = alert_contract(row)
            evidence: list[WsMessage] = [
                message_contract(r) for r in await self._evidence(db, list(row.evidence_msg_ids))
            ]
            approvals = [
                approval_out(a)
                for a in (
                    await db.execute(
                        select(Approval)
                        .where(Approval.alert_id == row.alert_id)
                        .order_by(Approval.created_at, Approval.id)
                    )
                ).scalars()
            ]
        stats = await self.get_traffic_stats(
            TrafficStatsArgs(drone_id=alert.drone_id, seconds=REPORT_STATS_S, until=alert.ts), ctx
        )
        title = args.title or default_title(alert)
        body = render_report(
            title=title,
            alert=alert,
            evidence=evidence,
            stats=stats,
            approvals=approvals,
            decision=args.decision,
            analysis=args.analysis,
            generated_at=now,
            actor=ctx.actor,
            investigation=args.investigation,
        )
        report = Report(
            id=uuid.uuid4(),
            alert_id=alert.alert_id,
            run_id=ctx.run_id,
            title=title[:200],
            format="markdown",
            body=body,
            data={
                "decision": args.decision,
                "attack_type": alert.attack_type.value,
                "evidence_msg_ids": [e.id for e in evidence],
                "approval_ids": [str(a.id) for a in approvals],
                "traffic": {
                    "since": stats.since,
                    "until": stats.until,
                    "total_messages": stats.total_messages,
                },
                "has_analysis": bool(args.analysis.strip()),
                "investigation": (
                    args.investigation.model_dump(mode="json") if args.investigation else None
                ),
            },
            created_by=ctx.actor,
            created_at=dt(now),
        )
        async with self.state.sessions() as db, db.begin():
            db.add(report)
        return ReportResult(report=report_out(report), alert=alert)
