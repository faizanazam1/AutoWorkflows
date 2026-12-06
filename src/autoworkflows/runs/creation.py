"""Run creation (engine-design.md "Run creation").

One transaction, on the caller's connection: the Run row, one Step row per Node, and a NOTIFY.
Root Steps (no incoming Edges) are queued at once; the rest wait for their upstream Steps. The
Graph is validated again here, against the Node catalog the caller passes in.
"""

import json
import uuid
from typing import Any, Literal

from sqlalchemy import insert, select, text
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.domain.quotas import Quotas
from autoworkflows.domain.validation import NodeCatalog, validate_graph
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import runs, step_runs, workflow_versions, workflows
from autoworkflows.runs.events import append_events, run_status_event, step_status_event
from autoworkflows.runs.quotas import (
    RUNS_METRIC,
    STEPS_METRIC,
    QuotaExceeded,
    bump_daily,
    daily_count,
    next_daily_reset,
)

RunCreationCode = Literal["not_found", "workflow_archived", "not_published", "graph_invalid"]


class RunCreationError(Exception):
    """A Run cannot be created. The API layer maps `code` to a problem response."""

    def __init__(
        self,
        code: RunCreationCode,
        message: str,
        errors: list[dict[str, str]] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.errors = errors or []


async def create_run(
    conn: AsyncConnection,
    *,
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    trigger_kind: str,
    trigger_payload: dict[str, Any],
    catalog: NodeCatalog,
    quotas: Quotas,
    idempotency_key: str | None = None,
    version_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Create a Run of a Workflow Version and its Steps. Returns the Run id.

    The Workflow row is locked FOR SHARE, so an archive cannot land between the check and the
    insert. Manual Runs do not check `enabled`: it pauses automatic Triggers only.

    Daily quotas (raise QuotaExceeded, which rolls back with the caller's transaction): once
    today's Steps reach the limit, no new Run starts, whatever its kind. A Child Run counts
    Steps only, so it skips the Runs-per-day increment. The Run increment is taken here, in
    the same transaction as the Run row, so a refused Run leaves no count behind.
    """
    wf = (
        await conn.execute(
            select(
                workflows.c.archived_at,
                workflows.c.active_version_id,
                workflows.c.run_timeout_s,
            )
            .where(workflows.c.id == workflow_id)
            .with_for_update(read=True)
        )
    ).one_or_none()
    if wf is None:
        raise RunCreationError("not_found", "Workflow not found")
    if wf.archived_at is not None:
        raise RunCreationError("workflow_archived", "The workflow is archived")
    chosen = version_id if version_id is not None else wf.active_version_id
    if chosen is None:
        raise RunCreationError("not_published", "Publish the workflow before running it")

    version = (
        await conn.execute(
            select(workflow_versions.c.id, workflow_versions.c.graph).where(
                workflow_versions.c.id == chosen,
                workflow_versions.c.workflow_id == workflow_id,
                workflow_versions.c.kind == "published",
            )
        )
    ).one_or_none()
    if version is None:
        raise RunCreationError("not_found", "Workflow version not found")

    size = len(json.dumps(version.graph, separators=(",", ":")).encode("utf-8"))
    graph, errors = validate_graph(version.graph, catalog, raw_size_bytes=size)
    if graph is None or errors:
        raise RunCreationError(
            "graph_invalid",
            "The workflow version is invalid",
            [error.to_dict() for error in errors],
        )

    if await daily_count(conn, workspace_id, STEPS_METRIC) >= quotas.steps_per_day:
        reset = await next_daily_reset(conn)
        raise QuotaExceeded(
            "steps_per_day",
            quotas.steps_per_day,
            resets_at=reset.resets_at,
            retry_after_s=reset.retry_after_s,
        )
    if trigger_kind != "child":
        runs_today = await bump_daily(conn, workspace_id, RUNS_METRIC, 1)
        if runs_today > quotas.runs_per_day:
            reset = await next_daily_reset(conn)
            raise QuotaExceeded(
                "runs_per_day",
                quotas.runs_per_day,
                resets_at=reset.resets_at,
                retry_after_s=reset.retry_after_s,
            )

    # The database owns the clock (ADR-0008). One statement gives both instants so they agree.
    clock = (
        await conn.execute(
            text(
                "WITH t AS (SELECT app_now() AS now) "
                "SELECT now, now + make_interval(secs => :run_timeout_s) AS deadline FROM t"
            ),
            {"run_timeout_s": wf.run_timeout_s},
        )
    ).one()
    now, deadline = clock.now, clock.deadline

    run_id = new_id()
    await conn.execute(
        insert(runs).values(
            id=run_id,
            workspace_id=workspace_id,
            workflow_id=workflow_id,
            workflow_version_id=version.id,
            status="running",
            trigger_kind=trigger_kind,
            trigger_payload=trigger_payload,
            idempotency_key=idempotency_key,
            lineage_id=run_id,
            pending_steps=len(graph.nodes),
            deadline_at=deadline,
            created_at=now,
            started_at=now,
        )
    )

    incoming = {node.key: 0 for node in graph.nodes}
    for edge in graph.edges:
        incoming[edge.to] += 1
    step_rows: list[dict[str, Any]] = []
    for node in graph.nodes:
        is_root = incoming[node.key] == 0
        step_rows.append(
            {
                "id": new_id(),
                "workspace_id": workspace_id,
                "run_id": run_id,
                "node_key": node.key,
                "node_type": node.type,
                "type_version": node.type_version,
                "status": "queued" if is_root else "pending",
                "pending_deps": incoming[node.key],
                "available_at": now if is_root else None,
                "created_at": now,
                "updated_at": now,
            }
        )
    await conn.execute(insert(step_runs), step_rows)
    # The timeline starts with the Run, then each queued Root Step, in the same transaction.
    await append_events(
        conn,
        run_id,
        workspace_id,
        [run_status_event("running")]
        + [
            step_status_event(step_id=row["id"], node_key=row["node_key"], status="queued")
            for row in step_rows
            if row["status"] == "queued"
        ],
    )
    await conn.execute(text("SELECT pg_notify('step_ready', '')"))
    return run_id
