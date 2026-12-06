"""Records an Attempt or a finished Run after its transaction commits: its metrics (ticket 56) and,
when a tracer is configured, its spans (ticket 18).

Called by runtime.run_claimed_step only after the completion transaction has committed, so an
observation never describes a change that was rolled back. The timing comes from the database
(app_now()), so spans and durations use the same clock as the rest of the engine. A failure here
is logged and dropped: the Step is already complete, and observability must not turn that into a
worker error.
"""

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.engine.queue import ClaimedStep
from autoworkflows.infra import metrics
from autoworkflows.infra.schema import runs, step_attempts
from autoworkflows.infra.tracing import AttemptRecord, RunRecord, RunTracing

logger = logging.getLogger("autoworkflows.engine.trace")


async def observe_attempt(
    engine: AsyncEngine, tracing: RunTracing | None, claimed: ClaimedStep
) -> None:
    """Record the Attempt this claim completed (its `attempt` number): its metrics, and its span
    when `tracing` is set. A recovered Attempt is observed with its own number."""
    try:
        async with engine.connect() as conn:
            row = (
                await conn.execute(
                    select(
                        step_attempts.c.started_at,
                        step_attempts.c.finished_at,
                        step_attempts.c.outcome,
                        step_attempts.c.error_class,
                    ).where(
                        step_attempts.c.step_id == claimed.id,
                        step_attempts.c.attempt_no == claimed.attempt,
                    )
                )
            ).one()
        if row.finished_at is None or row.outcome is None:
            return
        metrics.attempt_finished(
            node_type=claimed.node_type,
            outcome=row.outcome,
            error_class=row.error_class,
            duration_s=(row.finished_at - row.started_at).total_seconds(),
        )
        if tracing is None:
            return
        tracing.attempt(
            AttemptRecord(
                run_id=claimed.run_id,
                step_id=claimed.id,
                node_key=claimed.node_key,
                node_type=claimed.node_type,
                attempt=claimed.attempt,
                started_at=row.started_at,
                finished_at=row.finished_at,
                outcome=row.outcome,
                error_class=row.error_class,
            )
        )
    except Exception:
        logger.exception("could not record the attempt %s of step %s", claimed.attempt, claimed.id)


async def observe_run(engine: AsyncEngine, tracing: RunTracing | None, run_id: uuid.UUID) -> None:
    """Record a finished Run: `runs_finished_total`, and its Root Run span when `tracing` is set.
    Call only for the transaction that finalized the Run."""
    try:
        async with engine.connect() as conn:
            row = (
                await conn.execute(
                    select(
                        runs.c.status,
                        runs.c.failure_reason,
                        runs.c.created_at,
                        runs.c.finished_at,
                    ).where(runs.c.id == run_id)
                )
            ).one()
        if row.finished_at is None:
            return
        metrics.run_finished(row.status)
        if tracing is None:
            return
        tracing.root(
            RunRecord(
                run_id=run_id,
                status=row.status,
                failure_reason=row.failure_reason,
                created_at=row.created_at,
                finished_at=row.finished_at,
            )
        )
    except Exception:
        logger.exception("could not record run %s", run_id)
