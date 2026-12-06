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
from autoworkflows.runs.replay import ReplayInsert, build_replay

# The deadline is the Workflow's timeout from now, and no later than `cap` when one is given (a
# Child Run's deadline is the earlier of its body's timeout and its parent's deadline, ticket 51).
_CLOCK_SQL = text(
    "WITH t AS (SELECT app_now() AS now) "
    "SELECT now, LEAST(now + make_interval(secs => :run_timeout_s), "
    "COALESCE(CAST(:cap AS timestamptz), CAST('infinity' AS timestamptz))) AS deadline FROM t"
)


@dataclass(frozen=True)
class RunClock:
    """`now` is the Run's start (or creation, for a queued Run) and `deadline` is `now` plus the
    Workflow's run timeout. Both come from one statement, so they agree."""

    now: datetime
    deadline: datetime


async def run_clock(
    conn: AsyncConnection, run_timeout_s: int, cap: datetime | None = None
) -> RunClock:
    row = (await conn.execute(_CLOCK_SQL, {"run_timeout_s": run_timeout_s, "cap": cap})).one()
    return RunClock(now=row.now, deadline=row.deadline)


async def lock_workflow(
    conn: AsyncConnection, workflow_id: uuid.UUID
) -> Row[Any, Any, Any, Any, Any] | None:
    """Lock the Workflow row FOR NO KEY UPDATE and read what admission needs. None if it does not
    exist.

    NO KEY UPDATE, not UPDATE: it excludes every other admission and every Workflow edit, but not
    the FOR KEY SHARE locks Postgres takes for foreign-key checks on rows that reference the
    Workflow. A transaction that already holds such a share lock (a finalize does) would otherwise
    have to upgrade it, and two finalizes of one Workflow upgrading together deadlock."""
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
            .with_for_update(key_share=True)
        )
    ).one_or_none()


async def running_count(conn: AsyncConnection, workflow_id: uuid.UUID) -> int:
    """Root Runs of the Workflow in status 'running': the slots `max_concurrent_runs` caps. Child
    Runs (spec "Body Workflows") ignore the cap, so they hold no slot. Read under the Workflow
    lock, so it is exact."""
    count = (
        await conn.execute(
            select(func.count())
            .select_from(runs)
            .where(
                runs.c.workflow_id == workflow_id,
                runs.c.status == "running",
                runs.c.parent_run_id.is_(None),
            )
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
    replay: ReplayInsert | None = None,
) -> list[NewEvent]:
    """Insert one Step per Node. Root Steps (no incoming Edges) are queued and due now; the rest
    wait for their upstream Steps. Returns the events of the Steps that are not pending yet, in
    graph order: the `queued` Root Steps for a new Run.

    With `replay`, the Steps follow its plan (ticket 28): copied Steps are inserted terminal with
    the original output and Edge states, and the rest are queued, pending, or resolved as skipped
    or upstream_failed. The plan is made from the original Run, so it is the same whenever it is
    written, including by Admission."""
    incoming = {node.key: 0 for node in graph.nodes}
    for edge in graph.edges:
        incoming[edge.to] += 1
    rows: list[dict[str, Any]] = []
    for node in graph.nodes:
        is_root = incoming[node.key] == 0
        # Every row has the same keys: the insert below is one executemany.
        row: dict[str, Any] = {
            "id": new_id(),
            "workspace_id": workspace_id,
            "run_id": run_id,
            "node_key": node.key,
            "node_type": node.type,
            "type_version": node.type_version,
            "status": "queued" if is_root else "pending",
            "pending_deps": incoming[node.key],
            "edge_states": {},
            "attempt": 0,
            "available_at": now if is_root else None,
            "finished_at": None,
            "output": None,
            "emitted_port": None,
            "handled": None,
            "error": None,
            "reused_from_step_id": None,
            "created_at": now,
            "updated_at": now,
        }
        if replay is not None:
            _apply_replay(row, replay, node.key, now)
        rows.append(row)
    await conn.execute(insert(step_runs), rows)
    return [
        step_status_event(
            step_id=row["id"],
            node_key=row["node_key"],
            status=row["status"],
            handled=True if row["status"] == "failed" and row.get("handled") else None,
        )
        for row in rows
        if row["status"] != "pending"
    ]


def _apply_replay(row: dict[str, Any], replay: ReplayInsert, node_key: str, now: datetime) -> None:
    """Make `row` the Step the Replay plan gives it (see insert_steps)."""
    step = replay.plan.nodes[node_key]
    if step.kind == "reused":
        source = replay.source[node_key]
        row.update(
            status=source.status,
            pending_deps=0,
            edge_states=step.edge_states,
            output=source.output,
            emitted_port=source.emitted_port,
            handled=source.handled,
            error=source.error,
            attempt=0,
            available_at=None,
            finished_at=now,
            reused_from_step_id=source.executed_step_id,
        )
    elif step.kind == "pending":
        row.update(
            status="pending",
            pending_deps=step.pending_deps,
            edge_states=step.edge_states,
            available_at=None,
        )
    else:
        row.update(
            status=step.kind,
            pending_deps=0,
            edge_states=step.edge_states,
            available_at=now if step.kind == "queued" else None,
            finished_at=None if step.kind == "queued" else now,
        )


def pending_count(graph: Graph, replay: ReplayInsert | None) -> int:
    """Steps that are not terminal once inserted: every Node for a new Run, and for a Replay the
    Steps the plan leaves queued or pending."""
    return len(graph.nodes) if replay is None else replay.plan.pending_steps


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
                select(
                    runs.c.id,
                    runs.c.workflow_version_id,
                    runs.c.replay_of_run_id,
                    runs.c.replay_points,
                )
                .where(runs.c.workflow_id == workflow_id, runs.c.status == "queued")
                .order_by(runs.c.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
        ).one_or_none()
        if head is None:
            break
        takes_slot = await _admit(
            conn,
            workspace_id=workspace_id,
            run_id=head.id,
            version_id=head.workflow_version_id,
            run_timeout_s=run_timeout_s,
            replay_of_run_id=head.replay_of_run_id,
            replay_points=head.replay_points,
        )
        if takes_slot:
            running += 1
    return running


async def _admit(
    conn: AsyncConnection,
    *,
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
    version_id: uuid.UUID,
    run_timeout_s: int,
    replay_of_run_id: uuid.UUID | None,
    replay_points: list[str] | None,
) -> bool:
    """Start a queued Run: insert its Steps (a Replay's follow its plan), set it running and start
    its deadline. Returns whether it took a slot. A Replay whose plan leaves nothing to run
    finishes at once and takes none."""
    clock = await run_clock(conn, run_timeout_s)
    graph_json = (
        await conn.execute(
            select(workflow_versions.c.graph).where(workflow_versions.c.id == version_id)
        )
    ).scalar_one()
    # The version is immutable and was validated when the Run was created.
    graph = Graph.model_validate(graph_json)
    replay: ReplayInsert | None = None
    if replay_of_run_id is not None:
        replay = await build_replay(
            conn, graph=graph, source_run_id=replay_of_run_id, points=replay_points
        )
    step_events = await insert_steps(
        conn, run_id=run_id, workspace_id=workspace_id, graph=graph, now=clock.now, replay=replay
    )
    pending = pending_count(graph, replay)
    await conn.execute(
        update(runs)
        .where(runs.c.id == run_id)
        .values(
            status="running" if pending > 0 else "succeeded",
            started_at=clock.now,
            deadline_at=clock.deadline,
            pending_steps=pending,
            finished_at=None if pending > 0 else clock.now,
        )
    )
    if pending > 0:
        await append_events(conn, run_id, workspace_id, [run_status_event("running"), *step_events])
    else:
        await append_events(
            conn,
            run_id,
            workspace_id,
            [run_status_event("running"), *step_events, run_status_event("succeeded")],
        )
    await conn.execute(text("SELECT pg_notify('step_ready', '')"))
    return pending > 0
