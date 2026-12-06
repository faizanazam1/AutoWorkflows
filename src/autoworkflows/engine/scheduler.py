"""The scheduler loop's tick: Run timeouts (ticket 27, ADR-0004, engine-design.md "Run timeouts"),
and cron Triggers (ticket 36, triggers/cron.py).

Every worker process runs this every second. There is no singleton and no advisory lock: two
loops may run at once, and they stay out of each other's way with row locks.

One tick ends up to `MAX_RUNS_PER_TICK` overdue Runs. Each is taken in its own transaction:
  1. `SELECT ... FROM runs WHERE status = 'running' AND deadline_at <= app_now()
     ORDER BY deadline_at, id LIMIT 1 FOR UPDATE SKIP LOCKED` takes the Run's row lock (the Run
     lock is the first lock of every Run transaction, so the order is Run, then Workflow). A Run
     another loop holds is skipped, and that loop ends it.
  2. `end_run(..., status="failed", failure_reason="timeout")` ends it in the cancel transaction:
     its Steps are cancelled, and a Workflow slot is admitted to queued Runs. end_run re-checks the
     status under the lock, so a Run is never ended twice.
  3. A timed-out Root Run starts its Workspace's error workflow in the same transaction
     (`fire_error_workflow`, as complete_step does for a failed Run). fire_error_workflow ignores
     Child Runs itself.

A Run's deadline is fixed when it starts (or is admitted), so the row lock taken in step 1 is the
only thing the decision depends on.
"""

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.engine import fairness
from autoworkflows.infra import metrics
from autoworkflows.infra.schema import APP_NOW, runs
from autoworkflows.runs.end import end_run
from autoworkflows.runs.error_workflow import ErrorWorkflowContext, fire_error_workflow
from autoworkflows.runs.events import append_events
from autoworkflows.triggers import cron, poll

logger = logging.getLogger("autoworkflows.engine.scheduler")

# Bounded work per tick, so one busy tick cannot hold the loop for long.
MAX_RUNS_PER_TICK = 50
TIMEOUT_FAILURE_REASON = "timeout"

_OVERDUE_RUN_SQL = (
    select(runs.c.id, runs.c.workspace_id)
    .where(runs.c.status == "running", runs.c.deadline_at <= APP_NOW)
    .order_by(runs.c.deadline_at, runs.c.id)
    .limit(1)
    .with_for_update(skip_locked=True)
)


async def scheduler_tick(
    engine: AsyncEngine,
    *,
    error_workflow: ErrorWorkflowContext,
    max_runs: int = MAX_RUNS_PER_TICK,
) -> int:
    """End up to `max_runs` overdue Runs, one transaction each, then fire the due cron Triggers
    (ticket 36). Returns how many Runs were ended; cron fires are not counted."""
    ended = 0
    for _ in range(max_runs):
        if not await _end_next_overdue(engine, error_workflow=error_workflow):
            break
        ended += 1
    # Running slots (ticket 41, engine/fairness.py): released for Steps cancelled while running,
    # and recounted once a minute.
    await fairness.release_pending_slots(engine)
    await fairness.recount_slots(engine)
    # Cron fires need the same Run-creation dependencies as the error Workflow's Run.
    await cron.cron_tick(
        engine,
        cron.CronContext(
            catalog=error_workflow.catalog,
            quotas=error_workflow.quotas,
            space=error_workflow.space,
        ),
    )
    # Polling Triggers enqueue their poll Jobs (ticket 54). The Jobs make the requests.
    await poll.poll_tick(engine)
    return ended


async def _end_next_overdue(engine: AsyncEngine, *, error_workflow: ErrorWorkflowContext) -> bool:
    """End the oldest overdue Run this loop can lock. False when there is none to end."""
    async with engine.begin() as conn:
        row = (await conn.execute(_OVERDUE_RUN_SQL)).one_or_none()
        if row is None:
            return False
        outcome = await end_run(
            conn, run_id=row.id, status="failed", failure_reason=TIMEOUT_FAILURE_REASON
        )
        if outcome is None or not outcome.ended:
            # Unreachable while the row lock is held (the Run was running when it was selected),
            # but a no-op is the right answer if it ever happens.
            return False
        logger.info("run %s timed out", row.id)
        refusal = await fire_error_workflow(
            conn,
            workspace_id=row.workspace_id,
            run_id=row.id,
            context=error_workflow,
        )
        if refusal is not None:
            await append_events(conn, row.id, row.workspace_id, [refusal])
    metrics.run_finished("failed")
    return True
