"""Child Runs: start them under a parent Step, and resume the Step when they finish (ticket 51 and
52, ADR-0009, spec "Body Workflows" and "Durable waits, Loops and Sub-workflows").

Spawning runs in the parent's completion transaction, which holds the parent Run lock, and in the
`loop_refill` Job (engine/loop_refill.py), which takes it too. The Child Runs are new rows, so no
other transaction holds them; the creation takes the Body Workflow's Workflow row, which is ordered
after the parent Run (Run -> Workflow).

Waking runs in the child's finalizing transaction, which holds the child Run lock. It takes the
parent Run lock next (child -> parent, ADR-0002), and then the parent Step. It runs before the
child's own Workflow admission, so the order is child Run -> parent Run -> Workflow everywhere.

A Sub-workflow Step waits for all of its children, and the last one to finish queues it. A Loop
Step waits for its children one window at a time: each finishing child queues a `loop_refill` Job,
which starts the next children under the parent lock, and the last child queues the Step.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.domain.quotas import Quotas
from autoworkflows.domain.validation import NodeCatalog
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import APP_NOW, jobs, runs, step_runs, workflow_versions
from autoworkflows.infra.storage import SpaceGuard
from autoworkflows.runs.creation import (
    ChildLink,
    ConcurrencyLimitReached,
    RunCreationError,
    StorageFull,
    create_run,
)
from autoworkflows.runs.events import append_events, step_status_event
from autoworkflows.runs.quotas import QuotaExceeded

# Run statuses that are still in progress: a sibling in one of these keeps the parent waiting.
_OPEN_RUN_STATUSES = ("queued", "running")

# The system Job that ends a Child Run when its parent ends (engine/cancel_run.py runs it).
CANCEL_RUN_KIND = "cancel_run"
# The system Job that starts the next children of a Loop Step (engine/loop_refill.py runs it).
LOOP_REFILL_KIND = "loop_refill"
# The node type of a Loop Step. Its children are windowed, not waited for all at once.
LOOP_NODE_TYPE = "loop"


def child_lineage(parent_lineage: uuid.UUID, item_index: int) -> uuid.UUID:
    """The Lineage of a Child Run: derived from its parent's Lineage and its index. A Replay of
    the parent keeps the parent's Lineage, so each child gets the same key as in the original
    Run, and two siblings never share one (their Steps' Idempotency-Keys differ)."""
    return uuid.uuid5(parent_lineage, str(item_index))


@dataclass(frozen=True)
class _StepRow:
    node_key: str
    status: str
    node_type: str
    state: Any


async def enqueue_child_cancellations(conn: AsyncConnection, *, parent_run_id: uuid.UUID) -> int:
    """Called by end_run for the Run it is ending, under that Run's lock. Enqueues one
    `cancel_run` Job per Child Run of it that is still open, and returns how many.

    The Children are not locked here: that would take child locks after the parent's, the wrong
    way round (ADR-0002). Each Job locks only its own child. dedupe_key makes a repeated enqueue
    a no-op. The Job of a grandchild is enqueued when its child ends, the same way."""
    return await _enqueue_cancellations(
        conn,
        select(runs.c.id, runs.c.workspace_id).where(
            runs.c.parent_run_id == parent_run_id,
            runs.c.status.in_(_OPEN_RUN_STATUSES),
        ),
    )


async def enqueue_step_child_cancellations(
    conn: AsyncConnection, *, parent_step_id: uuid.UUID
) -> int:
    """The same, for the open Child Runs of one parent Step: a Loop that fails fast cancels the
    children it has in flight, and leaves the rest of its Run alone (ticket 52)."""
    return await _enqueue_cancellations(
        conn,
        select(runs.c.id, runs.c.workspace_id).where(
            runs.c.parent_step_id == parent_step_id,
            runs.c.status.in_(_OPEN_RUN_STATUSES),
        ),
    )


async def _enqueue_cancellations(conn: AsyncConnection, children_query: Any) -> int:
    children = (await conn.execute(children_query)).all()
    if not children:
        return 0
    await conn.execute(
        pg_insert(jobs)
        .values(
            [
                {
                    "id": new_id(),
                    "kind": CANCEL_RUN_KIND,
                    "payload": {"run_id": str(child.id)},
                    "status": "queued",
                    "available_at": APP_NOW,
                    "attempt": 0,
                    "dedupe_key": f"{CANCEL_RUN_KIND}:{child.id}",
                    "workspace_id": child.workspace_id,
                    "created_at": APP_NOW,
                }
                for child in children
            ]
        )
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
    )
    return len(children)


async def spawn_child_runs(
    conn: AsyncConnection,
    *,
    parent_run_id: uuid.UUID,
    parent_step_id: uuid.UUID,
    node_key: str,
    children: Sequence[dict[str, Any]],
    catalog: NodeCatalog,
    quotas: Quotas,
    space: SpaceGuard,
) -> list[uuid.UUID]:
    """Create one Child Run per entry of `children` (`{item, index, input}`) on the Body Workflow
    version the parent pinned for `node_key`. Returns the Child Run ids, in order.

    Raises the refusals of Run creation (RunCreationError, QuotaExceeded, StorageFull): the caller
    rolls its savepoint back, and the parent Step fails. The parent's deadline caps each child."""
    parent = (
        await conn.execute(
            select(
                runs.c.workspace_id,
                runs.c.workflow_version_id,
                runs.c.depth,
                runs.c.deadline_at,
                runs.c.lineage_id,
            ).where(runs.c.id == parent_run_id)
        )
    ).one()
    body_versions = (
        await conn.execute(
            select(workflow_versions.c.body_versions).where(
                workflow_versions.c.id == parent.workflow_version_id
            )
        )
    ).scalar_one()
    pinned = (body_versions or {}).get(node_key)
    if pinned is None:
        raise RunCreationError("not_found", f"no Body Workflow is pinned for node {node_key!r}")
    body = (
        await conn.execute(
            select(workflow_versions.c.workflow_id).where(
                workflow_versions.c.id == uuid.UUID(pinned)
            )
        )
    ).scalar_one()

    child_ids: list[uuid.UUID] = []
    for child in children:
        run_id = await create_run(
            conn,
            workspace_id=parent.workspace_id,
            workflow_id=body,
            trigger_kind="child",
            trigger_payload={
                "item": child.get("item"),
                "index": child["index"],
                "input": child.get("input"),
            },
            catalog=catalog,
            quotas=quotas,
            space=space,
            version_id=uuid.UUID(pinned),
            child=ChildLink(
                parent_run_id=parent_run_id,
                parent_step_id=parent_step_id,
                item_index=child["index"],
                depth=parent.depth + 1,
                deadline_cap=parent.deadline_at,
                lineage_id=child_lineage(parent.lineage_id, child["index"]),
            ),
        )
        child_ids.append(run_id)
    return child_ids


async def wake_parent(conn: AsyncConnection, *, child_run_id: uuid.UUID) -> bool:
    """Called by the transaction that finalized Child Run `child_run_id`, which holds its lock.

    A Root Run is left alone. For a Child Run, lock the parent Run, then its Step. A Sub-workflow
    Step is queued with `children_done` and the results of every child, once no sibling is open.
    A Loop Step is handled by `_wake_loop`. Returns True when the Step was queued (the caller
    notifies workers). Nothing is touched when the parent has ended or the Step is not waiting."""
    child = (
        await conn.execute(
            select(
                runs.c.parent_run_id,
                runs.c.parent_step_id,
                runs.c.status,
            ).where(runs.c.id == child_run_id)
        )
    ).one()
    if child.parent_run_id is None or child.parent_step_id is None:
        return False

    parent = (
        await conn.execute(
            select(runs.c.workspace_id, runs.c.status)
            .where(runs.c.id == child.parent_run_id)
            .with_for_update()
        )
    ).one_or_none()
    if parent is None or parent.status != "running":
        return False
    step = await _lock_step(conn, child.parent_step_id)
    if step is None or step.status != "waiting":
        return False

    if step.node_type == LOOP_NODE_TYPE:
        return await _wake_loop(
            conn,
            run_id=child.parent_run_id,
            workspace_id=parent.workspace_id,
            step_id=child.parent_step_id,
            step=step,
            child_run_id=child_run_id,
            child_failed=child.status != "succeeded",
        )

    open_children = await _open_children(conn, child.parent_step_id)
    if open_children:
        return False
    results = await _results(conn, child.parent_step_id)
    await _queue_children_done(
        conn,
        run_id=child.parent_run_id,
        workspace_id=parent.workspace_id,
        step_id=child.parent_step_id,
        node_key=step.node_key,
        payload={"results": results},
    )
    return True


async def refill_loop_step(
    conn: AsyncConnection,
    *,
    parent_run_id: uuid.UUID,
    parent_step_id: uuid.UUID,
    catalog: NodeCatalog,
    quotas: Quotas,
    space: SpaceGuard,
) -> int:
    """Start the next children of a Loop Step (ticket 52). Returns how many it started.

    Locks the parent Run, then the Step, and counts under those locks: the room is the
    concurrency K minus the children still open, and no more than the items not yet started. So
    the window is never exceeded, and a Job that runs late or twice starts nothing it should not.
    A refusal to create a child cancels the open children and queues the Step with the refusal,
    which fails it as child_refused."""
    run = (
        await conn.execute(
            select(runs.c.workspace_id, runs.c.status)
            .where(runs.c.id == parent_run_id)
            .with_for_update()
        )
    ).one_or_none()
    if run is None or run.status != "running":
        return 0
    step = await _lock_step(conn, parent_step_id)
    if step is None or step.status != "waiting" or step.node_type != LOOP_NODE_TYPE:
        return 0

    state: dict[str, Any] = step.state or {}
    items: list[Any] = state["items"]
    started = await _started_children(conn, parent_step_id)
    room = min(
        int(state["concurrency"]) - await _open_children(conn, parent_step_id), len(items) - started
    )
    if room <= 0:
        return 0
    children = [
        {"item": items[index], "index": index, "input": state.get("input")}
        for index in range(started, started + room)
    ]
    try:
        async with conn.begin_nested():
            await spawn_child_runs(
                conn,
                parent_run_id=parent_run_id,
                parent_step_id=parent_step_id,
                node_key=step.node_key,
                children=children,
                catalog=catalog,
                quotas=quotas,
                space=space,
            )
    except (RunCreationError, QuotaExceeded, StorageFull, ConcurrencyLimitReached) as exc:
        message = exc.title() if isinstance(exc, QuotaExceeded) else exc.message
        await _refuse_loop(
            conn,
            run_id=parent_run_id,
            workspace_id=run.workspace_id,
            step_id=parent_step_id,
            step=step,
            reason=message,
        )
        return 0
    return room


async def enqueue_loop_refill(
    conn: AsyncConnection,
    *,
    workspace_id: uuid.UUID,
    parent_run_id: uuid.UUID,
    parent_step_id: uuid.UUID,
    child_run_id: uuid.UUID,
) -> None:
    """Queue the refill of a Loop Step after one of its children finished. The dedupe key is per
    finished child, so every finish gets its own Job, and a repeated enqueue is a no-op."""
    await conn.execute(
        pg_insert(jobs)
        .values(
            id=new_id(),
            kind=LOOP_REFILL_KIND,
            payload={"run_id": str(parent_run_id), "step_id": str(parent_step_id)},
            status="queued",
            available_at=APP_NOW,
            attempt=0,
            dedupe_key=f"{LOOP_REFILL_KIND}:{child_run_id}",
            workspace_id=workspace_id,
            created_at=APP_NOW,
        )
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
    )


async def _wake_loop(
    conn: AsyncConnection,
    *,
    run_id: uuid.UUID,
    workspace_id: uuid.UUID,
    step_id: uuid.UUID,
    step: _StepRow,
    child_run_id: uuid.UUID,
    child_failed: bool,
) -> bool:
    """A child of a waiting Loop Step finished (ticket 52). Under the parent locks:
    - fail_fast and this child failed: cancel the open children and queue the Step now, so it
      fails with the results so far. Nothing else starts.
    - some items not started yet: queue their refill Job (it starts them under the same locks).
    - every item started and none open: queue the Step, which aggregates.
    - otherwise a sibling is still open, and the last one to finish queues the Step."""
    state: dict[str, Any] = step.state or {}
    total = len(state.get("items") or [])
    if child_failed and state.get("mode") == "fail_fast":
        await enqueue_step_child_cancellations(conn, parent_step_id=step_id)
        results = await _results(conn, step_id)
        await _queue_children_done(
            conn,
            run_id=run_id,
            workspace_id=workspace_id,
            step_id=step_id,
            node_key=step.node_key,
            payload={"results": results},
        )
        return True
    if await _started_children(conn, step_id) < total:
        await enqueue_loop_refill(
            conn,
            workspace_id=workspace_id,
            parent_run_id=run_id,
            parent_step_id=step_id,
            child_run_id=child_run_id,
        )
        return False
    if await _open_children(conn, step_id):
        return False
    results = await _results(conn, step_id)
    await _queue_children_done(
        conn,
        run_id=run_id,
        workspace_id=workspace_id,
        step_id=step_id,
        node_key=step.node_key,
        payload={"results": results},
    )
    return True


async def _refuse_loop(
    conn: AsyncConnection,
    *,
    run_id: uuid.UUID,
    workspace_id: uuid.UUID,
    step_id: uuid.UUID,
    step: _StepRow,
    reason: str,
) -> None:
    """The Loop could not start its next child: its open children are cancelled, and the Step is
    queued with the refusal (the executor fails it as child_refused)."""
    await enqueue_step_child_cancellations(conn, parent_step_id=step_id)
    results = await _results(conn, step_id)
    await _queue_children_done(
        conn,
        run_id=run_id,
        workspace_id=workspace_id,
        step_id=step_id,
        node_key=step.node_key,
        payload={"results": results, "refused": reason},
    )


async def _lock_step(conn: AsyncConnection, step_id: uuid.UUID) -> _StepRow | None:
    row = (
        await conn.execute(
            select(
                step_runs.c.node_key,
                step_runs.c.status,
                step_runs.c.node_type,
                step_runs.c.state,
            )
            .where(step_runs.c.id == step_id)
            .with_for_update()
        )
    ).one_or_none()
    if row is None:
        return None
    return _StepRow(
        node_key=row.node_key, status=row.status, node_type=row.node_type, state=row.state
    )


async def _started_children(conn: AsyncConnection, step_id: uuid.UUID) -> int:
    count: int = (
        await conn.execute(
            select(func.count()).select_from(runs).where(runs.c.parent_step_id == step_id)
        )
    ).scalar_one()
    return count


async def _open_children(conn: AsyncConnection, step_id: uuid.UUID) -> int:
    count: int = (
        await conn.execute(
            select(func.count())
            .select_from(runs)
            .where(runs.c.parent_step_id == step_id, runs.c.status.in_(_OPEN_RUN_STATUSES))
        )
    ).scalar_one()
    return count


async def _results(conn: AsyncConnection, step_id: uuid.UUID) -> list[dict[str, Any]]:
    """The finished children of a Step, in item order, as the Step's executor reads them."""
    rows = (
        await conn.execute(
            select(
                runs.c.id,
                runs.c.item_index,
                runs.c.status,
                runs.c.output,
                runs.c.failure_reason,
            )
            .where(
                runs.c.parent_step_id == step_id,
                runs.c.status.notin_(_OPEN_RUN_STATUSES),
            )
            .order_by(runs.c.item_index)
        )
    ).all()
    results: list[dict[str, Any]] = []
    for row in rows:
        if row.status == "succeeded":
            results.append({"index": row.item_index, "ok": True, "output": row.output})
        else:
            results.append(
                {
                    "index": row.item_index,
                    "ok": False,
                    "error": {
                        "error_class": row.failure_reason or row.status,
                        "message": f"child Run {row.id} ended as {row.status}",
                    },
                }
            )
    return results


async def _queue_children_done(
    conn: AsyncConnection,
    *,
    run_id: uuid.UUID,
    workspace_id: uuid.UUID,
    step_id: uuid.UUID,
    node_key: str,
    payload: dict[str, Any],
) -> None:
    """Queue a waiting Step to resume with `children_done` and `payload`. The caller holds the
    parent Run and Step locks."""
    await conn.execute(
        update(step_runs)
        .where(step_runs.c.id == step_id)
        .values(
            status="queued",
            available_at=APP_NOW,
            resume={"reason": "children_done", "payload": payload},
            updated_at=APP_NOW,
        )
    )
    await append_events(
        conn,
        run_id,
        workspace_id,
        [step_status_event(step_id=step_id, node_key=node_key, status="queued")],
    )
