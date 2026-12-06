"""Ending a Run before its Steps finish: cancellation now, timeouts later (ticket 26; spec
"Cancellation, Replay and Re-run").

`end_run` is one transaction on the caller's connection, under the Run lock:
  - the Run becomes `status` (with `failure_reason`), `pending_steps = 0`, `finished_at = app_now()`
  - every non-terminal Step (pending, queued, running, waiting) becomes `cancelled`, loses its
    lease, and gets `finished_at`; its open Attempt rows close as `cancelled`
  - the Run and Step events are appended, and the Workflow's freed slot admits queued Runs
  - every open Child Run gets a `cancel_run` Job (children.py). The Jobs run later, each locking
    only its own Child, and ending a Child enqueues its own Children's Jobs in turn

Lock order (engine-design.md "Lock order"): the Run row, then the Workflow row, then each queued
Run that is admitted. A Run that is already terminal is left alone.

Steps and Attempts of an ended Run are always `cancelled`, whatever the Run's status: a timed-out
Run's in-flight Steps are cancelled too, and the Run's own `failure_reason` says why it ended.

It does not fire the Error workflow. A caller that ends a Run as `failed` decides that itself.
"""

import uuid
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import literal_column, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.infra.schema import APP_NOW, runs, step_attempts, step_runs
from autoworkflows.runs.admission import admit_queued, lock_workflow
from autoworkflows.runs.children import enqueue_child_cancellations, wake_parent
from autoworkflows.runs.events import append_events, run_status_event, step_status_event

# The statuses a Run can be ended as here. `succeeded` is only ever reached by finishing Steps.
EndStatus = Literal["cancelled", "failed"]

# A Step that has not finished: every one of these becomes `cancelled` when its Run ends.
_NON_TERMINAL_STEPS = ("pending", "queued", "running", "waiting")


@dataclass(frozen=True)
class EndedRun:
    """`prior_status` is the Run's status before this call. `ended` is False when the Run was
    already terminal, in which case nothing changed."""

    prior_status: str
    ended: bool


async def end_run(
    conn: AsyncConnection,
    *,
    run_id: uuid.UUID,
    status: EndStatus,
    failure_reason: str | None = None,
) -> EndedRun | None:
    """End the Run as `status` (see the module docstring). None when no such Run is visible."""
    row = (
        await conn.execute(
            select(runs.c.workspace_id, runs.c.workflow_id, runs.c.status, runs.c.parent_run_id)
            .where(runs.c.id == run_id)
            .with_for_update()
        )
    ).one_or_none()
    if row is None:
        return None
    if row.status not in ("queued", "running"):
        return EndedRun(prior_status=row.status, ended=False)

    # A Root Run locks its Workflow before it writes (Run -> Workflow, engine-design.md "Lock
    # order"). Locking it after the writes let two Runs of one Workflow that end together each hold
    # the Workflow lock while waiting for rows the other had written (a deadlock, found by
    # tests/engine/test_run_timeouts.py). A Child Run locks it after waking its parent, below.
    is_root = row.parent_run_id is None
    workflow = await lock_workflow(conn, row.workflow_id) if is_root else None
    # Steps first (their Attempts too), then the Run, then the timeline in that order.
    step_rows = (
        await conn.execute(
            update(step_runs)
            .where(
                step_runs.c.run_id == run_id,
                step_runs.c.status.in_(_NON_TERMINAL_STEPS),
            )
            .values(
                status="cancelled",
                lease_id=None,
                lease_expires_at=None,
                finished_at=APP_NOW,
                updated_at=APP_NOW,
                # A Step that was running gives its Workspace slot back later, in the scheduler
                # (engine/fairness.py), so this transaction never writes the Workspace row.
                pending_slot_release=literal_column("step_runs.status = 'running'"),
            )
            .returning(step_runs.c.id, step_runs.c.node_key)
        )
    ).all()
    await conn.execute(
        update(step_attempts)
        .where(step_attempts.c.run_id == run_id, step_attempts.c.finished_at.is_(None))
        .values(finished_at=APP_NOW, outcome="cancelled")
    )
    await conn.execute(
        update(runs)
        .where(runs.c.id == run_id)
        .values(
            status=status,
            failure_reason=failure_reason,
            pending_steps=0,
            finished_at=APP_NOW,
        )
    )
    events = [
        step_status_event(step_id=step.id, node_key=step.node_key, status="cancelled")
        for step in step_rows
    ]
    events.append(run_status_event(status, failure_reason))
    await append_events(conn, run_id, row.workspace_id, events)
    # Its open Child Runs end too, through cancel_run Jobs (ticket 53). The Jobs are only
    # committed with this transaction, so none of them runs before this Run has ended.
    await enqueue_child_cancellations(conn, parent_run_id=run_id)

    # A Child Run that ends wakes its parent Step (child -> parent, ticket 51). It comes before the
    # Child's Workflow lock, so the order stays child Run -> parent Run -> Workflow.
    await wake_parent(conn, child_run_id=run_id)
    if not is_root:
        workflow = await lock_workflow(conn, row.workflow_id)

    # The ended Run may have held a slot of its Workflow: admit the oldest queued Runs that fit.
    if workflow is not None:
        await admit_queued(
            conn,
            workspace_id=row.workspace_id,
            workflow_id=row.workflow_id,
            max_concurrent_runs=workflow.max_concurrent_runs,
            run_timeout_s=workflow.run_timeout_s,
        )
    return EndedRun(prior_status=row.status, ended=True)
