"""Admission: when a Run may start (spec "Versions, Admission and Workflow settings", ticket 30).

A Workflow may cap its running Runs with `max_concurrent_runs` (NULL is unlimited). Over the cap,
`on_limit: queue` keeps the new Run as one `queued` row with no Steps, and `drop` refuses it.
Admission decisions are taken under the Workflow row lock, so two starts cannot both take the
last slot.

Lock order (engine-design.md "Lock order"): a transaction that finishes a Run locks the Run row
first, then the Workflow row, then each queued Run it admits. Run creation, and changing the
Workflow's cap, lock the Workflow row only. A queued Run's row is therefore only ever locked after
the Workflow row, so no cycle is possible.

Admitting a Run inserts its Steps, sets it running, and starts its deadline. The clock starts at
Admission, not at creation (ADR-0008: the database owns the clock).
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, insert, select, text, update
from sqlalchemy.engine import Row
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.domain.graph import Graph
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import runs, step_runs, workflow_versions, workflows
from autoworkflows.runs.events import NewEvent, append_events, run_status_event, step_status_event

_CLOCK_SQL = text(
    "WITH t AS (SELECT app_now() AS now) "
    "SELECT now, now + make_interval(secs => :run_timeout_s) AS deadline FROM t"
)


@dataclass(frozen=True)
class RunClock:
    """`now` is the Run's start (or creation, for a queued Run) and `deadline` is `now` plus the
    Workflow's run timeout. Both come from one statement, so they agree."""

    now: datetime
    deadline: datetime


async def run_clock(conn: AsyncConnection, run_timeout_s: int) -> RunClock:
    row = (await conn.execute(_CLOCK_SQL, {"run_timeout_s": run_timeout_s})).one()
    return RunClock(now=row.now, deadline=row.deadline)


async def lock_workflow(
    conn: AsyncConnection, workflow_id: uuid.UUID
) -> Row[Any, Any, Any, Any, Any] | None:
    """Lock the Workflow row FOR UPDATE and read what admission needs. None if it does not exist."""
    return (
        await conn.execute(
            select(
                workflows.c.archived_at,
                workflows.c.active_version_id,
                workflows.c.max_concurrent_runs,
                workflows.c.on_limit,
                workflows.c.run_timeout_s,
            )
            .where(workflows.c.id == workflow_id)
            .with_for_update()
        )
    ).one_or_none()


async def running_count(conn: AsyncConnection, workflow_id: uuid.UUID) -> int:
    """Runs of the Workflow in status 'running'. Read under the Workflow lock, so it is exact."""
    count = (
        await conn.execute(
            select(func.count())
            .select_from(runs)
            .where(runs.c.workflow_id == workflow_id, runs.c.status == "running")
        )
    ).scalar_one()
    return int(count)


async def insert_steps(
    conn: AsyncConnection,
    *,
    run_id: uuid.UUID,
    workspace_id: uuid.UUID,
    graph: Graph,
    now: datetime,
) -> list[NewEvent]:
    """Insert one Step per Node. Root Steps (no incoming Edges) are queued and due now; the rest
    wait for their upstream Steps. Returns the `queued` events of the Root Steps, in order."""
    incoming = {node.key: 0 for node in graph.nodes}
    for edge in graph.edges:
        incoming[edge.to] += 1
    rows: list[dict[str, Any]] = []
    for node in graph.nodes:
        is_root = incoming[node.key] == 0
        rows.append(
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
    await conn.execute(insert(step_runs), rows)
    return [
        step_status_event(step_id=row["id"], node_key=row["node_key"], status="queued")
        for row in rows
        if row["status"] == "queued"
    ]


async def admit_queued(
    conn: AsyncConnection,
    *,
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    max_concurrent_runs: int | None,
    run_timeout_s: int,
) -> int:
    """Admit the oldest queued Runs of the Workflow while a slot is free. Returns the number of
    Runs running afterwards.

    The caller holds the Workflow row lock (see `lock_workflow`). Each admitted Run is locked FOR
    UPDATE after it.
    """
    running = await running_count(conn, workflow_id)
    while max_concurrent_runs is None or running < max_concurrent_runs:
        head = (
            await conn.execute(
                select(runs.c.id, runs.c.workflow_version_id)
                .where(runs.c.workflow_id == workflow_id, runs.c.status == "queued")
                .order_by(runs.c.id)
                .limit(1)
                .with_for_update()
            )
        ).one_or_none()
        if head is None:
            break
        await _admit(
            conn,
            workspace_id=workspace_id,
            run_id=head.id,
            version_id=head.workflow_version_id,
            run_timeout_s=run_timeout_s,
        )
        running += 1
    return running


async def _admit(
    conn: AsyncConnection,
    *,
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
    version_id: uuid.UUID,
    run_timeout_s: int,
) -> None:
    clock = await run_clock(conn, run_timeout_s)
    graph_json = (
        await conn.execute(
            select(workflow_versions.c.graph).where(workflow_versions.c.id == version_id)
        )
    ).scalar_one()
    # The version is immutable and was validated when the Run was created.
    graph = Graph.model_validate(graph_json)
    step_events = await insert_steps(
        conn, run_id=run_id, workspace_id=workspace_id, graph=graph, now=clock.now
    )
    await conn.execute(
        update(runs)
        .where(runs.c.id == run_id)
        .values(
            status="running",
            started_at=clock.now,
            deadline_at=clock.deadline,
            pending_steps=len(graph.nodes),
        )
    )
    await append_events(conn, run_id, workspace_id, [run_status_event("running"), *step_events])
    await conn.execute(text("SELECT pg_notify('step_ready', '')"))
