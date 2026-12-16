"""The `prune` Job: retention (spec "Data limits and storage").

One run of prune does, in order:
1. Measures the database (the space guard) and takes the retention from the level: 7 days, or
   2 days above 70 % of the budget.
2. Deletes finished root Runs older than that, in batches of `batch_size`, each batch in its own
   transaction. Their Steps, attempts and events go by cascade. A Run is a root when it has no
   parent Run; its child Runs go with it.
3. Deletes finished Jobs (`succeeded` or `failed`) whose `finished_at` is older than
   `FINISHED_JOB_MAX_AGE`, in batches the same way. Queued and running Jobs are never deleted.

Every batch renews the Job's lease, so a long prune is not recovered while it works.
"""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.sql.elements import TextClause

from autoworkflows.engine.jobs import JobContext

# A finished Job is kept this long, then pruned. Jobs are the queue's record, not user data.
FINISHED_JOB_MAX_AGE = timedelta(days=7)
FINISHED_RUN_STATUSES = ("succeeded", "failed", "cancelled")
FINISHED_STEP_STATUSES = ("succeeded", "failed", "skipped", "upstream_failed", "cancelled")

_DELETE_FINISHED_ROOTS_SQL = text(
    """
    DELETE FROM runs WHERE id IN (
      SELECT id FROM runs
      WHERE parent_run_id IS NULL
        AND status IN ('succeeded', 'failed', 'cancelled')
        AND finished_at < app_now() - make_interval(days => :days)
      ORDER BY finished_at, id
      LIMIT :batch_size
    )
    """
)


_DELETE_FINISHED_JOBS_SQL = text(
    """
    DELETE FROM jobs WHERE id IN (
      SELECT id FROM jobs
      WHERE status IN ('succeeded', 'failed')
        AND finished_at < app_now() - make_interval(secs => :secs)
      ORDER BY finished_at, id
      LIMIT :batch_size
    )
    """
)


async def prune(ctx: JobContext) -> None:
    async with ctx.engine.begin() as conn:
        state = await ctx.space.refresh(conn)
    await _delete_finished_roots(ctx, state.retention_days)
    await _delete_finished_jobs(ctx)
    await prune_poll_seen_keys(
        ctx.engine,
        max_age=SEEN_MAX_AGE,
        keep_per_trigger=SEEN_KEEP_PER_TRIGGER,
        batch_size=ctx.batch_size,
        renew=ctx.renew,
    )


# Polling seen-set keys (ticket 54): kept for 30 days or the newest 10,000 per Trigger.
SEEN_MAX_AGE = timedelta(days=30)
SEEN_KEEP_PER_TRIGGER = 10_000

_DELETE_OLD_SEEN_SQL = text(
    """
    DELETE FROM poll_seen_keys WHERE (trigger_id, key_hash) IN (
      SELECT trigger_id, key_hash FROM poll_seen_keys
      WHERE first_seen_at < app_now() - make_interval(secs => :secs)
      LIMIT :batch_size
    )
    """
)

_DELETE_BEYOND_CAP_SQL = text(
    """
    DELETE FROM poll_seen_keys WHERE (trigger_id, key_hash) IN (
      SELECT trigger_id, key_hash FROM (
        SELECT trigger_id, key_hash,
               row_number() OVER (PARTITION BY trigger_id
                                  ORDER BY first_seen_at DESC, key_hash) AS rank
        FROM poll_seen_keys
      ) ranked
      WHERE rank > :keep
      LIMIT :batch_size
    )
    """
)


async def prune_poll_seen_keys(
    engine: AsyncEngine,
    *,
    max_age: timedelta,
    keep_per_trigger: int,
    batch_size: int,
    renew: Callable[[], Awaitable[None]] | None = None,
) -> int:
    """Delete seen-set keys older than `max_age`, then those beyond the newest `keep_per_trigger`
    of their Trigger. Batches of `batch_size`, each in its own transaction. Returns how many."""
    removed = 0
    passes: tuple[tuple[TextClause, dict[str, Any]], ...] = (
        (_DELETE_OLD_SEEN_SQL, {"secs": max_age.total_seconds()}),
        (_DELETE_BEYOND_CAP_SQL, {"keep": keep_per_trigger}),
    )
    for statement, params in passes:
        while True:
            async with engine.begin() as conn:
                result = await conn.execute(statement, {**params, "batch_size": batch_size})
            removed += result.rowcount
            if result.rowcount < batch_size:
                break
            if renew is not None:
                await renew()
    return removed


async def _delete_finished_roots(ctx: JobContext, days: int) -> None:
    while True:
        async with ctx.engine.begin() as conn:
            result = await conn.execute(
                _DELETE_FINISHED_ROOTS_SQL, {"days": days, "batch_size": ctx.batch_size}
            )
        if result.rowcount < ctx.batch_size:
            return
        await ctx.renew()


async def _delete_finished_jobs(ctx: JobContext) -> None:
    while True:
        async with ctx.engine.begin() as conn:
            result = await conn.execute(
                _DELETE_FINISHED_JOBS_SQL,
                {"secs": FINISHED_JOB_MAX_AGE.total_seconds(), "batch_size": ctx.batch_size},
            )
        if result.rowcount < ctx.batch_size:
            return
        await ctx.renew()
