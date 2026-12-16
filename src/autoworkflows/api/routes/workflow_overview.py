"""The Workflows overview for the dashboard: one row per Workflow with its health, plus totals.

For each Workflow: the kinds of its Triggers, the last Run's status and time, and the success rate
of its Runs over the last 7 days. The stats are today's Runs and failures and the pending
Approvals. Test Runs and Child Runs are not counted: only Runs a Trigger or a person started on
a published Workflow say anything about its health. "Today" is the UTC day, by the database
clock.
"""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import and_, func, select, text

from autoworkflows.api.context import RequestContextDep
from autoworkflows.api.deps import EngineDep
from autoworkflows.api.pagination import DEFAULT_LIMIT, CursorParam, LimitParam
from autoworkflows.infra.schema import approvals, runs, step_runs, triggers, workflows
from autoworkflows.infra.tenancy import tenant_transaction

router = APIRouter(tags=["workflows"])

RunStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]
TriggerKind = Literal["webhook", "cron", "poll"]

# Runs that count toward a Workflow's health and the dashboard totals.
_COUNTED = and_(runs.c.parent_run_id.is_(None), runs.c.trigger_kind != "test")
_SEVEN_DAYS = func.make_interval(0, 0, 0, 7)


class WorkflowLastRun(BaseModel):
    id: uuid.UUID
    status: RunStatus
    at: datetime


class WorkflowOverviewItem(BaseModel):
    id: uuid.UUID
    name: str
    enabled: bool
    published: bool
    trigger_kinds: list[TriggerKind]
    last_run: WorkflowLastRun | None
    # Succeeded Runs divided by finished (succeeded or failed) Runs in the last 7 days, 0 to 1.
    # Null when none finished in that time.
    success_rate_7d: float | None
    runs_7d: int
    updated_at: datetime


class OverviewStats(BaseModel):
    runs_today: int
    failed_runs_today: int
    pending_approvals: int


class WorkflowOverview(BaseModel):
    items: list[WorkflowOverviewItem]
    next_cursor: uuid.UUID | None
    stats: OverviewStats


@router.get("/workflows/overview", response_model=WorkflowOverview)
async def workflows_overview(
    ctx: RequestContextDep,
    engine: EngineDep,
    cursor: CursorParam = None,
    limit: LimitParam = DEFAULT_LIMIT,
    q: Annotated[str | None, Query(max_length=100, description="name contains")] = None,
) -> dict[str, Any]:
    last = (
        select(runs.c.id, runs.c.status, runs.c.created_at)
        .where(runs.c.workflow_id == workflows.c.id, _COUNTED)
        .order_by(runs.c.id.desc())
        .limit(1)
        .lateral("last_run")
    )
    window = (
        select(
            func.count().filter(runs.c.status == "succeeded").label("succeeded"),
            func.count().filter(runs.c.status.in_(("succeeded", "failed"))).label("finished"),
            func.count().label("total"),
        )
        .where(
            runs.c.workflow_id == workflows.c.id,
            _COUNTED,
            runs.c.created_at >= func.app_now() - _SEVEN_DAYS,
        )
        .lateral("window")
    )
    query = (
        select(
            workflows.c.id,
            workflows.c.name,
            workflows.c.enabled,
            workflows.c.active_version_id.is_not(None).label("published"),
            workflows.c.updated_at,
            last.c.id.label("last_id"),
            last.c.status.label("last_status"),
            last.c.created_at.label("last_at"),
            window.c.succeeded,
            window.c.finished,
            window.c.total,
        )
        .select_from(
            workflows.outerjoin(last, text("true")).join(window, text("true")),
        )
        .where(workflows.c.archived_at.is_(None))
        .order_by(workflows.c.id.desc())
        .limit(limit + 1)
    )
    if cursor is not None:
        query = query.where(workflows.c.id < cursor)
    if q:
        query = query.where(workflows.c.name.icontains(q, autoescape=True))

    today = func.date_trunc("day", func.app_now().op("AT TIME ZONE")("UTC")).op("AT TIME ZONE")(
        "UTC"
    )
    stats_query = select(
        func.count().filter(runs.c.created_at >= today).label("runs_today"),
        func.count()
        .filter(and_(runs.c.created_at >= today, runs.c.status == "failed"))
        .label("failed_runs_today"),
    ).where(_COUNTED)
    pending_query = (
        select(func.count())
        .select_from(
            approvals.join(
                step_runs,
                and_(
                    step_runs.c.id == approvals.c.step_id,
                    step_runs.c.workspace_id == approvals.c.workspace_id,
                ),
            )
        )
        .where(approvals.c.status == "pending", step_runs.c.status == "waiting")
    )

    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        rows = (await conn.execute(query)).mappings().all()
        shown = rows[:limit]
        kinds_by_workflow: dict[uuid.UUID, set[str]] = {}
        if shown:
            kind_rows = await conn.execute(
                select(triggers.c.workflow_id, triggers.c.kind)
                .where(triggers.c.workflow_id.in_([row["id"] for row in shown]))
                .distinct()
            )
            for kind_row in kind_rows:
                kinds_by_workflow.setdefault(kind_row.workflow_id, set()).add(kind_row.kind)
        stats = (await conn.execute(stats_query)).one()
        pending = (await conn.execute(pending_query)).scalar_one()

    items: list[dict[str, Any]] = []
    for row in shown:
        finished = row["finished"]
        items.append(
            {
                "id": row["id"],
                "name": row["name"],
                "enabled": row["enabled"],
                "published": row["published"],
                "trigger_kinds": sorted(kinds_by_workflow.get(row["id"], ())),
                "last_run": (
                    None
                    if row["last_id"] is None
                    else {
                        "id": row["last_id"],
                        "status": row["last_status"],
                        "at": row["last_at"],
                    }
                ),
                "success_rate_7d": (row["succeeded"] / finished) if finished else None,
                "runs_7d": row["total"],
                "updated_at": row["updated_at"],
            }
        )
    return {
        "items": items,
        "next_cursor": shown[-1]["id"] if len(rows) > limit and shown else None,
        "stats": {
            "runs_today": stats.runs_today,
            "failed_runs_today": stats.failed_runs_today,
            "pending_approvals": pending,
        },
    }
