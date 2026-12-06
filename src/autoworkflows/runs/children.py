"""Child Runs: start them under a parent Step, and resume the Step when they finish (ticket 51,
ADR-0009, spec "Body Workflows" and "Durable waits, Loops and Sub-workflows").

Spawning runs in the parent's completion transaction, which holds the parent Run lock. The Child
Runs are new rows, so no other transaction holds them; the creation takes the Body Workflow's
Workflow row, which is ordered after the parent Run (Run -> Workflow).

Waking runs in the child's finalizing transaction, which holds the child Run lock. It takes the
parent Run lock next (child -> parent, ADR-0002), and then the parent Step. It runs before the
child's own Workflow admission, so the order is child Run -> parent Run -> Workflow everywhere.

A Step waits for all of its children. Each child that finishes checks its siblings under the parent
lock, so the last one to finish sees the others committed and resumes the Step.
"""

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.domain.quotas import Quotas
from autoworkflows.domain.validation import NodeCatalog
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import APP_NOW, jobs, runs, step_runs, workflow_versions
from autoworkflows.infra.storage import SpaceGuard
from autoworkflows.runs.creation import ChildLink, RunCreationError, create_run
from autoworkflows.runs.events import append_events, step_status_event

# Run statuses that are still in progress: a sibling in one of these keeps the parent waiting.
_OPEN_RUN_STATUSES = ("queued", "running")

# The system Job that ends a Child Run when its parent ends (engine/cancel_run.py runs it).
CANCEL_RUN_KIND = "cancel_run"


async def enqueue_child_cancellations(conn: AsyncConnection, *, parent_run_id: uuid.UUID) -> int:
    """Called by end_run for the Run it is ending, under that Run's lock. Enqueues one
    `cancel_run` Job per Child Run of it that is still open, and returns how many.

    The Children are not locked here: that would take child locks after the parent's, the wrong
    way round (ADR-0002). Each Job locks only its own child. dedupe_key makes a repeated enqueue
    a no-op. The Job of a grandchild is enqueued when its child ends, the same way."""
    children = (
        await conn.execute(
            select(runs.c.id, runs.c.workspace_id).where(
                runs.c.parent_run_id == parent_run_id,
                runs.c.status.in_(_OPEN_RUN_STATUSES),
            )
        )
    ).all()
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
            ),
        )
        child_ids.append(run_id)
    return child_ids


async def wake_parent(conn: AsyncConnection, *, child_run_id: uuid.UUID) -> bool:
    """Called by the transaction that finalized Child Run `child_run_id`, which holds its lock.

    A Root Run is left alone. For a Child Run, lock the parent Run, then its Step. When the Step
    is still waiting and no sibling is open, queue it with `children_done` and the results of every
    child in item order. Returns True when the Step was queued (the caller notifies workers).
    Nothing is touched when the parent has ended or the Step is no longer waiting."""
    child = (
        await conn.execute(
            select(runs.c.parent_run_id, runs.c.parent_step_id).where(runs.c.id == child_run_id)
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
    step = (
        await conn.execute(
            select(step_runs.c.node_key, step_runs.c.status)
            .where(step_runs.c.id == child.parent_step_id)
            .with_for_update()
        )
    ).one_or_none()
    if step is None or step.status != "waiting":
        return False

    open_children = (
        await conn.execute(
            select(func.count())
            .select_from(runs)
            .where(
                runs.c.parent_step_id == child.parent_step_id,
                runs.c.status.in_(_OPEN_RUN_STATUSES),
            )
        )
    ).scalar_one()
    if open_children:
        return False

    rows = (
        await conn.execute(
            select(
                runs.c.id,
                runs.c.item_index,
                runs.c.status,
                runs.c.output,
                runs.c.failure_reason,
            )
            .where(runs.c.parent_step_id == child.parent_step_id)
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

    await conn.execute(
        update(step_runs)
        .where(step_runs.c.id == child.parent_step_id)
        .values(
            status="queued",
            available_at=APP_NOW,
            resume={"reason": "children_done", "payload": {"results": results}},
            updated_at=APP_NOW,
        )
    )
    await append_events(
        conn,
        child.parent_run_id,
        parent.workspace_id,
        [step_status_event(step_id=child.parent_step_id, node_key=step.node_key, status="queued")],
    )
    return True
