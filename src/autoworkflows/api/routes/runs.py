"""Manual Runs and their Steps (spec "Running, observing and recovering").

Starting a Run needs the editor role. Reading needs any role. A manual Run does not require the
Workflow to be enabled: `enabled` pauses automatic Triggers only. Archived Workflows and
unpublished ones are refused by run creation itself.

An idempotency key is unique per Workflow. A repeat with the same key returns the Run it made
the first time, with 200 instead of 201, and writes nothing.
"""

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from autoworkflows.api.context import EditorContextDep, RequestContextDep
from autoworkflows.api.deps import EngineDep
from autoworkflows.api.pagination import DEFAULT_LIMIT, CursorParam, LimitParam, page
from autoworkflows.api.problems import ProblemError, quota_problem
from autoworkflows.infra import metrics
from autoworkflows.infra.audit import diff_summary, write_audit
from autoworkflows.infra.schema import runs, step_attempts, step_runs, workflows
from autoworkflows.infra.tenancy import tenant_transaction
from autoworkflows.nodes.registry import RegistryCatalog
from autoworkflows.runs import (
    ConcurrencyLimitReached,
    ReplayRefused,
    ReplayRequest,
    RunCreationError,
    StorageFull,
    create_run,
    end_run,
    load_source_run,
)
from autoworkflows.runs.quotas import QuotaExceeded

router = APIRouter(tags=["runs"])

IdempotencyKey = Annotated[str, Field(min_length=1, max_length=200)]

_RUN_COLUMNS = (
    runs.c.id,
    runs.c.workflow_id,
    runs.c.workflow_version_id,
    runs.c.status,
    runs.c.failure_reason,
    runs.c.trigger_kind,
    runs.c.trigger_payload,
    runs.c.lineage_id,
    runs.c.replay_of_run_id,
    runs.c.rerun_of_run_id,
    runs.c.replay_points,
    runs.c.created_at,
    runs.c.started_at,
    runs.c.deadline_at,
    runs.c.finished_at,
    runs.c.pending_steps,
    runs.c.output,
    # A Child Run's place in its parent (ticket 51): the parent Run, its Sub-workflow or Loop Step,
    # the item index, and the depth (0 for a root Run).
    runs.c.parent_run_id,
    runs.c.parent_step_id,
    runs.c.item_index,
    runs.c.depth,
)

_STEP_COLUMNS = (
    step_runs.c.id,
    step_runs.c.node_key,
    step_runs.c.node_type,
    step_runs.c.status,
    step_runs.c.attempt,
    step_runs.c.deferrals,
    step_runs.c.input,
    step_runs.c.output,
    step_runs.c.error,
    step_runs.c.emitted_port,
    step_runs.c.handled,
    step_runs.c.edge_states,
    step_runs.c.reused_from_step_id,
    step_runs.c.started_at,
    step_runs.c.finished_at,
)


class RunStart(BaseModel):
    payload: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: IdempotencyKey | None = None


class ReplayBody(BaseModel):
    """Where a Replay starts. Omitted, the Replay starts from every failed, cancelled or
    upstream-failed Step of the Run."""

    from_node_key: str | None = Field(default=None, min_length=1, max_length=200)


def _creation_problem(exc: RunCreationError) -> ProblemError:
    if exc.code == "not_found":
        return ProblemError(404, "not_found", "Workflow not found")
    if exc.code == "workflow_archived":
        return ProblemError(409, "workflow_archived", "The workflow is archived")
    if exc.code == "not_published":
        return ProblemError(409, "not_published", "Publish the workflow before running it")
    return ProblemError(
        422,
        "graph_invalid",
        "The workflow version is invalid",
        errors=exc.errors,
    )


def _storage_problem(exc: StorageFull) -> ProblemError:
    return ProblemError(503, "storage_full", "The database is full", exc.message)


def _concurrency_problem(exc: ConcurrencyLimitReached) -> ProblemError:
    return ProblemError(429, "concurrency_limit", "Concurrency limit reached", exc.message)


async def _run_by_key(
    conn: AsyncConnection, workflow_id: uuid.UUID, key: str
) -> dict[str, Any] | None:
    row = (
        (
            await conn.execute(
                select(runs.c.id, runs.c.status).where(
                    runs.c.workflow_id == workflow_id, runs.c.idempotency_key == key
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    return None if row is None else dict(row)


@router.post("/workflows/{workflow_id}/runs", status_code=201)
async def start_run(
    workflow_id: uuid.UUID,
    body: RunStart,
    request: Request,
    response: Response,
    ctx: EditorContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    catalog = RegistryCatalog(request.app.state.node_registry)
    quotas = request.app.state.settings.quotas()
    key = body.idempotency_key
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        if key is not None:
            existing = await _run_by_key(conn, workflow_id, key)
            if existing is not None:
                response.status_code = 200
                return existing
        try:
            # A savepoint, so a lost race on the idempotency key can be looked up afterwards.
            async with conn.begin_nested():
                run_id = await create_run(
                    conn,
                    workspace_id=ctx.workspace_id,
                    workflow_id=workflow_id,
                    trigger_kind="manual",
                    trigger_payload=body.payload,
                    catalog=catalog,
                    quotas=quotas,
                    space=request.app.state.space,
                    idempotency_key=key,
                )
        except RunCreationError as exc:
            raise _creation_problem(exc) from exc
        except QuotaExceeded as exc:
            raise quota_problem(exc) from exc
        except ConcurrencyLimitReached as exc:
            raise _concurrency_problem(exc) from exc
        except StorageFull as exc:
            raise _storage_problem(exc) from exc
        except IntegrityError:
            # Only the idempotency key can collide with a fresh id, so a violation is a repeat.
            existing = await _run_by_key(conn, workflow_id, key) if key is not None else None
            if existing is None:
                raise
            response.status_code = 200
            return existing
        status = (await conn.execute(select(runs.c.status).where(runs.c.id == run_id))).scalar_one()
    return {"id": run_id, "status": status}


def _replay_problem(exc: ReplayRefused) -> ProblemError:
    if exc.code == "not_found":
        return ProblemError(404, "not_found", "Run not found")
    if exc.code == "unknown_node":
        return ProblemError(
            422,
            "unknown_node",
            "The replay starts from a node that is not in the workflow version",
            errors=exc.errors,
        )
    if exc.code == "run_not_finished":
        return ProblemError(409, "run_not_finished", "The run has not finished", exc.message)
    if exc.code == "run_not_replayable":
        return ProblemError(409, "run_not_replayable", "The run cannot be replayed", exc.message)
    return ProblemError(409, "nothing_to_replay", "Nothing to replay", exc.message)


async def _start_from_run(
    *,
    run_id: uuid.UUID,
    action: Literal["replay", "rerun"],
    replay_points: tuple[str, ...] | None,
    ctx: EditorContextDep,
    request: Request,
    engine: AsyncEngine,
) -> dict[str, Any]:
    """Make a Replay or a Re-run of a finished Run, and audit it. One transaction."""
    catalog = RegistryCatalog(request.app.state.node_registry)
    quotas = request.app.state.settings.quotas()
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        try:
            source = await load_source_run(conn, run_id, replay=action == "replay")
            new_id = await create_run(
                conn,
                workspace_id=ctx.workspace_id,
                workflow_id=source.workflow_id,
                trigger_kind=action,
                trigger_payload=source.trigger_payload,
                catalog=catalog,
                quotas=quotas,
                space=request.app.state.space,
                replay=ReplayRequest(source=source, points=replay_points)
                if action == "replay"
                else None,
                rerun_of_run_id=source.id if action == "rerun" else None,
            )
        except ReplayRefused as exc:
            raise _replay_problem(exc) from exc
        except RunCreationError as exc:
            raise _creation_problem(exc) from exc
        except QuotaExceeded as exc:
            raise quota_problem(exc) from exc
        except ConcurrencyLimitReached as exc:
            raise _concurrency_problem(exc) from exc
        except StorageFull as exc:
            raise _storage_problem(exc) from exc
        await write_audit(
            conn,
            workspace_id=ctx.workspace_id,
            actor_user_id=ctx.user_id,
            actor_api_key_id=ctx.api_key_id,
            action=f"run.{'replayed' if action == 'replay' else 'rerun'}",
            target_type="run",
            target_id=str(new_id),
            diff={"source_run_id": str(run_id), "run_id": str(new_id)},
        )
        row = (
            (await conn.execute(select(*_RUN_COLUMNS).where(runs.c.id == new_id))).mappings().one()
        )
    return dict(row)


@router.post("/runs/{run_id}/replay", status_code=201)
async def replay_run(
    run_id: uuid.UUID,
    request: Request,
    ctx: EditorContextDep,
    engine: EngineDep,
    body: ReplayBody | None = None,
) -> dict[str, Any]:
    """Replay a failed or cancelled Run (spec "Cancellation, Replay and Re-run"). The new Run
    is on the same Workflow Version and Lineage. Steps not downstream of the replay point are
    copied from the original Run and do not run again. Returns the new Run, 201. A queued Run
    (over the concurrency cap) comes back `queued`."""
    points = None
    if body is not None and body.from_node_key is not None:
        points = (body.from_node_key,)
    return await _start_from_run(
        run_id=run_id,
        action="replay",
        replay_points=points,
        ctx=ctx,
        request=request,
        engine=engine,
    )


@router.post("/runs/{run_id}/rerun", status_code=201)
async def rerun_run(
    run_id: uuid.UUID,
    request: Request,
    ctx: EditorContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    """Re-run a finished Run: a fresh Run with the original payload on the Workflow's current
    active Version, in a new Lineage. It reuses nothing. Returns the new Run, 201."""
    return await _start_from_run(
        run_id=run_id,
        action="rerun",
        replay_points=None,
        ctx=ctx,
        request=request,
        engine=engine,
    )


@router.post("/runs/{run_id}/cancel")
async def cancel_run(
    run_id: uuid.UUID,
    ctx: EditorContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    """Cancel a queued or running Run at once (spec "Cancellation, Replay and Re-run"). The Run and
    its unfinished Steps become `cancelled` in this request; a worker running one of them stops it
    at its next heartbeat. A Run that is already cancelled answers 200 with the Run and changes
    nothing. Any other finished Run answers 409 `run_finished`."""
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        ended = await end_run(conn, run_id=run_id, status="cancelled")
        if ended is None:
            raise ProblemError(404, "not_found", "Run not found")
        if not ended.ended and ended.prior_status != "cancelled":
            raise ProblemError(
                409,
                "run_finished",
                "The run has already finished",
                f"The run is {ended.prior_status}, so it cannot be cancelled",
            )
        if ended.ended:
            await write_audit(
                conn,
                workspace_id=ctx.workspace_id,
                actor_user_id=ctx.user_id,
                actor_api_key_id=ctx.api_key_id,
                action="run.cancelled",
                target_type="run",
                target_id=str(run_id),
                diff=diff_summary({"status": ended.prior_status}, {"status": "cancelled"}),
            )
        row = (
            (await conn.execute(select(*_RUN_COLUMNS).where(runs.c.id == run_id))).mappings().one()
        )
    if ended.ended:
        metrics.run_finished("cancelled")
    return dict(row)


@router.get("/runs/{run_id}")
async def get_run(
    run_id: uuid.UUID,
    ctx: RequestContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        row = (
            (await conn.execute(select(*_RUN_COLUMNS).where(runs.c.id == run_id)))
            .mappings()
            .one_or_none()
        )
    if row is None:
        raise ProblemError(404, "not_found", "Run not found")
    return dict(row)


@router.get("/runs/{run_id}/steps")
async def list_run_steps(
    run_id: uuid.UUID,
    ctx: RequestContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    """Every Step of the Run, in creation order. A Run has at most 100 Nodes, so no paging yet."""
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        exists = (await conn.execute(select(runs.c.id).where(runs.c.id == run_id))).one_or_none()
        if exists is None:
            raise ProblemError(404, "not_found", "Run not found")
        rows = [
            dict(row)
            for row in (
                await conn.execute(
                    select(*_STEP_COLUMNS)
                    .where(step_runs.c.run_id == run_id)
                    .order_by(step_runs.c.created_at, step_runs.c.id)
                )
            )
            .mappings()
            .all()
        ]
    return {"items": rows, "next_cursor": None}


_ATTEMPT_COLUMNS = (
    step_attempts.c.attempt_no,
    step_attempts.c.started_at,
    step_attempts.c.finished_at,
    step_attempts.c.outcome,
    step_attempts.c.error_class,
    step_attempts.c.message,
)


@router.get("/runs/{run_id}/steps/{step_id}/attempts")
async def list_step_attempts(
    run_id: uuid.UUID,
    step_id: uuid.UUID,
    ctx: RequestContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    """Every Attempt of the Step, in order, with its timings, outcome and error class. An Attempt
    that was retried ends `retry_scheduled`. A Step has at most its Node's Attempt limit, so no
    paging yet."""
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        exists = (
            await conn.execute(
                select(step_runs.c.id).where(
                    step_runs.c.id == step_id, step_runs.c.run_id == run_id
                )
            )
        ).one_or_none()
        if exists is None:
            raise ProblemError(404, "not_found", "Step not found")
        rows = [
            dict(row)
            for row in (
                await conn.execute(
                    select(*_ATTEMPT_COLUMNS)
                    .where(step_attempts.c.step_id == step_id)
                    .order_by(step_attempts.c.attempt_no)
                )
            )
            .mappings()
            .all()
        ]
    return {"items": rows, "next_cursor": None}


RunStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]

TriggerKind = Literal[
    "manual", "webhook", "cron", "poll", "error_workflow", "child", "test", "replay", "rerun"
]


@router.get("/workflows/{workflow_id}/runs")
async def list_workflow_runs(
    workflow_id: uuid.UUID,
    ctx: RequestContextDep,
    engine: EngineDep,
    cursor: CursorParam = None,
    limit: LimitParam = DEFAULT_LIMIT,
    trigger_kind: TriggerKind | None = None,
) -> dict[str, Any]:
    """Runs of a Workflow, newest first. Test Runs are included; `trigger_kind=test` lists only
    them."""
    query = (
        select(*_RUN_COLUMNS)
        .where(runs.c.workflow_id == workflow_id)
        .order_by(runs.c.id.desc())
        .limit(limit + 1)
    )
    if trigger_kind is not None:
        query = query.where(runs.c.trigger_kind == trigger_kind)
    if cursor is not None:
        query = query.where(runs.c.id < cursor)
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        rows = [dict(row) for row in (await conn.execute(query)).mappings().all()]
    return page(rows, limit, lambda row: row["id"])


@router.get("/runs")
async def list_runs(
    ctx: RequestContextDep,
    engine: EngineDep,
    cursor: CursorParam = None,
    limit: LimitParam = DEFAULT_LIMIT,
    status: RunStatus | None = None,
    workflow_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Runs of every Workflow in the Workspace, newest first, each with its Workflow's name. Test
    Runs are included. `status` and `workflow_id` narrow the list."""
    query = (
        select(*_RUN_COLUMNS, workflows.c.name.label("workflow_name"))
        .select_from(runs.join(workflows, workflows.c.id == runs.c.workflow_id))
        .order_by(runs.c.id.desc())
        .limit(limit + 1)
    )
    if status is not None:
        query = query.where(runs.c.status == status)
    if workflow_id is not None:
        query = query.where(runs.c.workflow_id == workflow_id)
    if cursor is not None:
        query = query.where(runs.c.id < cursor)
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        rows = [dict(row) for row in (await conn.execute(query)).mappings().all()]
    return page(rows, limit, lambda row: row["id"])
