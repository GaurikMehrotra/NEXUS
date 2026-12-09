"""Administration: dashboard metrics and audit export (Phase 8).

Every dashboard number comes from one SQL statement that is returned with it, so an
administrator (or a reviewer) can see exactly what was counted.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import and_, select, text

from app.api.csv import to_csv
from app.audit import service as audit
from app.auth.dependencies import Authenticated
from app.db.models import AuditEvent, User
from app.orgs.access import Capability, org_transaction

router = APIRouter(prefix="/orgs", tags=["administration"])

EXPORT_LIMIT = 10_000

# key, label, unit, SQL. ``:org`` and ``:since`` are the only parameters; every statement
# also runs under row-level security for the organization.
_SCALARS: list[tuple[str, str, str, str]] = [
    (
        "storage_bytes",
        "Stored document bytes",
        "bytes",
        "SELECT COALESCE(SUM(size_bytes), 0) FROM nexus.document_versions WHERE org_id = :org",
    ),
    (
        "members",
        "Active members",
        "count",
        "SELECT COUNT(*) FROM nexus.memberships WHERE org_id = :org AND status = 'active'",
    ),
    (
        "active_users",
        "Users who searched or asked",
        "count",
        "SELECT COUNT(DISTINCT user_id) FROM nexus.retrieval_traces "
        "WHERE org_id = :org AND created_at >= :since",
    ),
    (
        "searches",
        "Retrievals (searches and questions)",
        "count",
        "SELECT COUNT(*) FROM nexus.retrieval_traces WHERE org_id = :org AND created_at >= :since",
    ),
    (
        "questions",
        "Questions asked",
        "count",
        "SELECT COUNT(*) FROM nexus.messages "
        "WHERE org_id = :org AND role = 'user' AND created_at >= :since",
    ),
    (
        "abstentions",
        "Answers that abstained",
        "count",
        "SELECT COUNT(*) FROM nexus.messages "
        "WHERE org_id = :org AND answer_mode = 'abstained' AND created_at >= :since",
    ),
    (
        "latency_p50_ms",
        "Answer latency, median",
        "ms",
        "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) FROM nexus.messages "
        "WHERE org_id = :org AND role = 'assistant' AND latency_ms IS NOT NULL "
        "AND created_at >= :since",
    ),
    (
        "latency_p95_ms",
        "Answer latency, 95th percentile",
        "ms",
        "SELECT percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) FROM nexus.messages "
        "WHERE org_id = :org AND role = 'assistant' AND latency_ms IS NOT NULL "
        "AND created_at >= :since",
    ),
    (
        "failed_answers",
        "Answers that failed",
        "count",
        "SELECT COUNT(*) FROM nexus.messages "
        "WHERE org_id = :org AND status = 'failed' AND created_at >= :since",
    ),
    (
        "failed_jobs",
        "Processing jobs failed or dead",
        "count",
        "SELECT COUNT(*) FROM nexus.jobs "
        "WHERE org_id = :org AND status IN ('failed', 'dead') AND created_at >= :since",
    ),
    (
        "tokens",
        "Generation tokens (input + output)",
        "tokens",
        "SELECT COALESCE(SUM(input_tokens + output_tokens), 0) FROM nexus.usage_events "
        "WHERE org_id = :org AND kind = 'generation' AND created_at >= :since",
    ),
    (
        "estimated_cost_usd",
        "Estimated generation cost",
        "usd",
        "SELECT COALESCE(SUM(cost_usd), 0) FROM nexus.usage_events "
        "WHERE org_id = :org AND kind = 'generation' AND created_at >= :since",
    ),
]

_DOCS_BY_STATUS = (
    "SELECT v.processing_status::text AS status, COUNT(*) AS n FROM nexus.documents d "
    "JOIN nexus.document_versions v ON v.id = d.current_version_id "
    "WHERE d.org_id = :org AND d.lifecycle_status = 'active' GROUP BY 1 ORDER BY 1"
)


class Metric(BaseModel):
    key: str
    label: str
    unit: str
    value: float | None
    query: str


class DocumentsByStatus(BaseModel):
    counts: dict[str, int]
    query: str


class DashboardOut(BaseModel):
    window_days: int
    since: datetime
    metrics: list[Metric]
    documents_by_status: DocumentsByStatus


@router.get("/{org_id}/dashboard")
async def dashboard(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    days: Annotated[int, Query(ge=1, le=90)] = 7,
) -> DashboardOut:
    since = datetime.now(UTC) - timedelta(days=days)
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        params: dict[str, Any] = {"org": org_id, "since": since}
        metrics = []
        for key, label, unit, sql in _SCALARS:
            value = (await ctx.session.execute(text(sql), params)).scalar()
            metrics.append(
                Metric(
                    key=key,
                    label=label,
                    unit=unit,
                    value=None if value is None else float(value),
                    query=sql,
                )
            )
        rows = (await ctx.session.execute(text(_DOCS_BY_STATUS), {"org": org_id})).all()
        return DashboardOut(
            window_days=days,
            since=since,
            metrics=metrics,
            documents_by_status=DocumentsByStatus(
                counts={r.status: r.n for r in rows}, query=_DOCS_BY_STATUS
            ),
        )


@router.get("/{org_id}/audit-events/export")
async def export_audit_events(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    action: Annotated[str | None, Query(max_length=80, pattern=r"^[a-z_.]+$")] = None,
    actor_user_id: UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    via_elevation: bool | None = None,
) -> Response:
    """CSV of up to 10,000 matching events, newest first. Exporting is itself audited."""
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        query = (
            select(AuditEvent, User.display_name)
            .outerjoin(User, User.id == AuditEvent.actor_user_id)
            .where(AuditEvent.org_id == org_id)
            .order_by(AuditEvent.id.desc())
            .limit(EXPORT_LIMIT)
        )
        if action:
            query = query.where(
                AuditEvent.action.startswith(action, autoescape=True)
                if action.endswith(".")
                else AuditEvent.action == action
            )
        conditions = []
        if actor_user_id:
            conditions.append(AuditEvent.actor_user_id == actor_user_id)
        if since:
            conditions.append(AuditEvent.created_at >= since)
        if until:
            conditions.append(AuditEvent.created_at < until)
        if via_elevation is not None:
            conditions.append(AuditEvent.via_elevation == via_elevation)
        if conditions:
            query = query.where(and_(*conditions))
        rows = (await ctx.session.execute(query)).all()
        await audit.record(
            ctx.session,
            actor_user_id=user.id,
            org_id=org_id,
            action="audit.exported",
            metadata={"rows": len(rows)},
        )
        body = to_csv(
            [
                "id",
                "time",
                "actor",
                "action",
                "target_type",
                "target_id",
                "decision",
                "via_elevation",
                "request_id",
            ],
            [
                [
                    e.id,
                    e.created_at.isoformat(),
                    name or "",
                    e.action,
                    e.target_type,
                    e.target_id,
                    e.decision.value,
                    e.via_elevation,
                    e.request_id,
                ]
                for e, name in rows
            ],
        )
    return Response(
        body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="audit-events.csv"'},
    )
