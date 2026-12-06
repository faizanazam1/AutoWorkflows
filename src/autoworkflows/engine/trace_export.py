"""Exports Attempt and Root Run spans after their transactions commit (ticket 18).

Called by runtime.run_claimed_step only after complete_step has committed, so a span never
describes a change that was rolled back. The timing comes from the database (app_now()), so the
spans use the same clock as the rest of the engine. A failure here is logged and dropped: the
Step is already complete, and tracing must not turn that into a worker error.
"""

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.engine.queue import ClaimedStep
from autoworkflows.infra.schema import runs, step_attempts
from autoworkflows.infra.tracing import AttemptRecord, RunRecord, RunTracing

logger = logging.getLogger("autoworkflows.engine.trace")


async def export_attempt(engine: AsyncEngine, tracing: RunTracing, claimed: ClaimedStep) -> None:
    """Emit the span of the Attempt this claim just completed."""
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
        logger.exception("could not export the attempt span of step %s", claimed.id)


async def export_run(engine: AsyncEngine, tracing: RunTracing, run_id: uuid.UUID) -> None:
    """Emit the Root Run span. Call only for the transaction that finalized the Run."""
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
        logger.exception("could not export the root span of run %s", run_id)
