"""The Dead-letter queue (spec "Cancellation, Replay and Re-run", stories 32-36; ticket 21).

An item is an Unhandled failure: a Step that failed with no `error` Edge, in a failed Run that
has not been replayed yet (no Run has replay_of_run_id pointing at it). Any role may read it.
It is a plain query inside the tenant transaction, so Row-Level Security limits it to the
caller's Workspace. Newest first, by Step id.
"""

from typing import Any

from fastapi import APIRouter
from sqlalchemy import and_, exists, select

from autoworkflows.api.context import RequestContextDep
from autoworkflows.api.deps import EngineDep
from autoworkflows.api.pagination import DEFAULT_LIMIT, CursorParam, LimitParam, page
from autoworkflows.infra.schema import runs, step_runs, workflows
from autoworkflows.infra.tenancy import tenant_transaction

router = APIRouter(tags=["dead-letter"])

_replays = runs.alias("replays")


@router.get("/dead-letter")
async def list_dead_letter(
    ctx: RequestContextDep,
    engine: EngineDep,
    cursor: CursorParam = None,
    limit: LimitParam = DEFAULT_LIMIT,
) -> dict[str, Any]:
    replayed = exists().where(
        and_(
            _replays.c.replay_of_run_id == runs.c.id,
            _replays.c.workspace_id == runs.c.workspace_id,
        )
    )
    query = (
        select(
            step_runs.c.id.label("step_id"),
            runs.c.id.label("run_id"),
            runs.c.workflow_id,
            workflows.c.name.label("workflow_name"),
            step_runs.c.node_key,
            step_runs.c.node_type,
            step_runs.c.error,
            step_runs.c.attempt,
            step_runs.c.finished_at.label("failed_at"),
            runs.c.created_at.label("run_created_at"),
        )
        .select_from(
            step_runs.join(
                runs,
                and_(
                    runs.c.id == step_runs.c.run_id, runs.c.workspace_id == step_runs.c.workspace_id
                ),
            ).join(
                workflows,
                and_(
                    workflows.c.id == runs.c.workflow_id,
                    workflows.c.workspace_id == runs.c.workspace_id,
                ),
            )
        )
        .where(
            runs.c.status == "failed",
            step_runs.c.status == "failed",
            step_runs.c.handled.is_(False),
            ~replayed,
        )
        .order_by(step_runs.c.id.desc())
        .limit(limit + 1)
    )
    if cursor is not None:
        query = query.where(step_runs.c.id < cursor)
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        rows = [dict(row) for row in (await conn.execute(query)).mappings().all()]
    return page(rows, limit, lambda row: row["step_id"])
