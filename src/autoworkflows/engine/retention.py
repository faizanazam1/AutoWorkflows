"""The `prune` Job: retention and Guest Workspace cleanup (spec "Data limits and storage").

One run of prune does, in order:
1. Measures the database (the space guard) and takes the retention from the level: 7 days, or
   2 days above 70 % of the budget.
2. Deletes finished root Runs older than that, in batches of `batch_size`, each batch in its own
   transaction. Their Steps, attempts and events go by cascade. A Run is a root when it has no
   parent Run; its child Runs go with it.
3. Deletes finished Jobs (`succeeded` or `failed`) whose `finished_at` is older than
   `FINISHED_JOB_MAX_AGE`, in batches the same way. Queued and running Jobs are never deleted.
4. Guest Workspaces idle for 24 h are handled in two passes, one hour apart. The first pass
   cancels their non-terminal Runs. A later pass deletes a Guest Workspace once it is idle and
   has no non-terminal Runs. The candidates for deletion are chosen before this run cancels
   anything, so a Guest cancelled in this run is deleted by the next hour's run.

Every batch renews the Job's lease, so a long prune is not recovered while it works.
"""

import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, exists, func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.sql.elements import ColumnElement, TextClause

from autoworkflows.engine.jobs import JobContext
from autoworkflows.infra import metrics
from autoworkflows.infra.schema import (
    memberships,
    runs,
    users,
    workspaces,
)
from autoworkflows.runs import end_run

GUEST_IDLE = timedelta(hours=24)
# A finished Job is kept this long, then pruned. Jobs are the queue's record, not user data.
FINISHED_JOB_MAX_AGE = timedelta(days=7)
OPEN_RUN_STATUSES = ("queued", "running")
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


def _guest_idle_since() -> ColumnElement[Any]:
    """A guest Workspace last active before this instant (database clock) is idle."""
    return func.app_now() - func.make_interval(0, 0, 0, 0, 24, 0, 0)


def _open_runs_of(workspace_id: ColumnElement[uuid.UUID]) -> ColumnElement[bool]:
    return exists().where(runs.c.workspace_id == workspace_id, runs.c.status.in_(OPEN_RUN_STATUSES))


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

    ready = await _guests_ready_to_delete(ctx)
    await _cancel_idle_guest_runs(ctx)
    await _delete_guests(ctx, ready)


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


async def _guests_ready_to_delete(ctx: JobContext) -> list[uuid.UUID]:
    """Idle guests with no open Run now. Read before this run cancels anything."""
    async with ctx.engine.begin() as conn:
        rows = await conn.execute(
            select(workspaces.c.id).where(
                workspaces.c.kind == "guest",
                workspaces.c.last_activity_at < _guest_idle_since(),
                ~_open_runs_of(workspaces.c.id),
            )
        )
        return list(rows.scalars().all())


async def _cancel_idle_guest_runs(ctx: JobContext) -> None:
    async with ctx.engine.begin() as conn:
        rows = await conn.execute(
            select(runs.c.id)
            .join(workspaces, workspaces.c.id == runs.c.workspace_id)
            .where(
                workspaces.c.kind == "guest",
                workspaces.c.last_activity_at < _guest_idle_since(),
                runs.c.status.in_(OPEN_RUN_STATUSES),
            )
        )
        pending = [row.id for row in rows]
    for run_id in pending:
        async with ctx.engine.begin() as conn:
            # The shared helper (ticket 26): Run lock first, Steps fenced, queued Runs admitted.
            ended = await end_run(conn, run_id=run_id, status="cancelled")
        if ended is not None and ended.ended:
            metrics.run_finished("cancelled")
        await ctx.renew()


async def _delete_guests(ctx: JobContext, candidates: list[uuid.UUID]) -> None:
    """Delete the candidates that are still idle with no open Run. The conditions are checked
    again inside the DELETE, so a Guest that became active meanwhile survives. The Workspace's
    rows go by cascade. Its guest user goes too, once no membership is left."""
    if not candidates:
        return
    async with ctx.engine.begin() as conn:
        user_ids = list(
            (
                await conn.execute(
                    select(memberships.c.user_id).where(memberships.c.workspace_id.in_(candidates))
                )
            )
            .scalars()
            .all()
        )
        deleted = list(
            (
                await conn.execute(
                    delete(workspaces)
                    .where(
                        workspaces.c.id.in_(candidates),
                        workspaces.c.kind == "guest",
                        workspaces.c.last_activity_at < _guest_idle_since(),
                        ~_open_runs_of(workspaces.c.id),
                    )
                    .returning(workspaces.c.id)
                )
            )
            .scalars()
            .all()
        )
        if deleted and user_ids:
            await conn.execute(
                delete(users).where(
                    users.c.id.in_(user_ids),
                    users.c.is_guest.is_(True),
                    ~exists().where(memberships.c.user_id == users.c.id),
                )
            )
