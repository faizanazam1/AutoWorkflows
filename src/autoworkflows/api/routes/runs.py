"""Manual Runs and their Steps (spec "Running, observing and recovering").

Starting a Run needs the editor role. Reading needs any role. A manual Run does not require the
Workflow to be enabled: `enabled` pauses automatic Triggers only. Archived Workflows and
unpublished ones are refused by run creation itself.

An idempotency key is unique per Workflow. A repeat with the same key returns the Run it made
the first time, with 200 instead of 201, and writes nothing.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.api.context import EditorContextDep, RequestContextDep
from autoworkflows.api.deps import EngineDep
from autoworkflows.api.pagination import DEFAULT_LIMIT, CursorParam, LimitParam, page
from autoworkflows.api.problems import ProblemError, quota_problem
from autoworkflows.infra.schema import runs, step_attempts, step_runs
from autoworkflows.infra.tenancy import tenant_transaction
from autoworkflows.nodes.registry import RegistryCatalog
from autoworkflows.runs import ConcurrencyLimitReached, RunCreationError, create_run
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
    runs.c.created_at,
    runs.c.started_at,
    runs.c.deadline_at,
    runs.c.finished_at,
    runs.c.pending_steps,
)

_STEP_COLUMNS = (
    step_runs.c.id,
    step_runs.c.node_key,
    step_runs.c.node_type,
    step_runs.c.status,
    step_runs.c.attempt,
    step_runs.c.input,
    step_runs.c.output,
    step_runs.c.error,
    step_runs.c.emitted_port,
    step_runs.c.handled,
    step_runs.c.edge_states,
    step_runs.c.started_at,
    step_runs.c.finished_at,
)


class RunStart(BaseModel):
    payload: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: IdempotencyKey | None = None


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
                    idempotency_key=key,
                )
        except RunCreationError as exc:
            raise _creation_problem(exc) from exc
        except QuotaExceeded as exc:
            raise quota_problem(exc) from exc
        except ConcurrencyLimitReached as exc:
            raise _concurrency_problem(exc) from exc
        except IntegrityError:
            # Only the idempotency key can collide with a fresh id, so a violation is a repeat.
            existing = await _run_by_key(conn, workflow_id, key) if key is not None else None
            if existing is None:
                raise
            response.status_code = 200
            return existing
        status = (await conn.execute(select(runs.c.status).where(runs.c.id == run_id))).scalar_one()
    return {"id": run_id, "status": status}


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


@router.get("/workflows/{workflow_id}/runs")
async def list_workflow_runs(
    workflow_id: uuid.UUID,
    ctx: RequestContextDep,
    engine: EngineDep,
    cursor: CursorParam = None,
    limit: LimitParam = DEFAULT_LIMIT,
) -> dict[str, Any]:
    query = (
        select(*_RUN_COLUMNS)
        .where(runs.c.workflow_id == workflow_id)
        .order_by(runs.c.id.desc())
        .limit(limit + 1)
    )
    if cursor is not None:
        query = query.where(runs.c.id < cursor)
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        rows = [dict(row) for row in (await conn.execute(query)).mappings().all()]
    return page(rows, limit, lambda row: row["id"])
