"""Running slots of the Workspaces: release, and drift correction (ticket 41, engine-design.md
"Fair scheduling").

`workspaces.running_steps` counts the Workspace's Steps that are `running`. The claim takes a slot
and every engine transition out of `running` gives one back, all in their own transactions, so
those stay exact. Two things need the scheduler:

- A Run ended by the API (or by a timeout, or a cancel Job) cancels its running Steps in
  runs/end.py, which must not write the Workspace row (the API role may not). It sets
  `pending_slot_release` on them instead, and release_pending_slots gives the slots back, once a
  tick (about a second, ADR-0004).
- The counter only drifts through a bug or a hand edit. Once a minute of the database clock,
  recount_slots recounts every Workspace from the Steps that are running or pending release (a
  lapsed lease still counts: it holds its slot until recovered). Counting the pending ones keeps
  the recount and the release from subtracting the same Step twice.

The minute is claimed with a `jobs` row keyed by the minute (the dedupe pattern of the hourly
prune Job, ADR-0004), in the same transaction as the recount, so exactly one worker recounts per
minute and no Job queue (which Steps can starve) sits in the way.
"""

import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.infra.ids import new_id

logger = logging.getLogger("autoworkflows.engine.fairness")

# Lock order: the Step rows first, then the Workspace rows, the claim's order. Only the flagged
# rows are locked, and the flag is cleared in the same statement, so each slot is released once.
_RELEASE_SQL = text(
    """
    WITH freed AS (
      UPDATE step_runs SET pending_slot_release = false
      WHERE pending_slot_release
      RETURNING workspace_id
    ),
    per_workspace AS (
      SELECT workspace_id, count(*) AS n FROM freed GROUP BY workspace_id
    )
    UPDATE workspaces w
    SET running_steps = w.running_steps - p.n
    FROM per_workspace p
    WHERE w.id = p.workspace_id
    """
)

# The marker of the previous minute goes in the same statement, so the table keeps one row. (Only
# the previous minute can exist in steady state: a worker claims every minute it is running.)
_CLAIM_MINUTE_SQL = text(
    """
    WITH previous AS (
      DELETE FROM jobs
      WHERE dedupe_key = 'fair_drift:' || to_char(
        date_trunc('minute', app_now() AT TIME ZONE 'UTC') - interval '1 minute',
        'YYYY-MM-DD"T"HH24:MI')
    )
    INSERT INTO jobs (id, kind, payload, status, available_at, attempt, dedupe_key,
                      created_at, finished_at)
    VALUES (
      :id, 'fair_drift', '{}'::jsonb, 'succeeded', app_now(), 0,
      'fair_drift:' || to_char(date_trunc('minute', app_now() AT TIME ZONE 'UTC'),
                               'YYYY-MM-DD"T"HH24:MI'),
      app_now(), app_now()
    )
    ON CONFLICT (dedupe_key) DO NOTHING
    RETURNING id
    """
)

# Every Workspace row is locked before the count, so no claim or completion is between its Step
# update and its slot update when the count is read (the slot update is each one's last write).
# FOR NO KEY UPDATE does not conflict with the foreign key checks that inserts take on the row.
_LOCK_WORKSPACES_SQL = text("SELECT id FROM workspaces ORDER BY id FOR NO KEY UPDATE")

_RECOUNT_SQL = text(
    """
    UPDATE workspaces w
    SET running_steps = c.n
    FROM (
      SELECT x.id, count(s.id) AS n
      FROM workspaces x
      LEFT JOIN step_runs s ON s.workspace_id = x.id
        AND (s.status = 'running' OR s.pending_slot_release)
      GROUP BY x.id
    ) c
    WHERE w.id = c.id AND w.running_steps <> c.n
    RETURNING w.id
    """
)


async def release_pending_slots(engine: AsyncEngine) -> None:
    """Give back the slots of the Steps that were cancelled while running (see the docstring)."""
    async with engine.begin() as conn:
        await conn.execute(_RELEASE_SQL)


async def recount_slots(engine: AsyncEngine) -> int:
    """Recount the running slots of every Workspace, if no worker has this minute yet. Returns how
    many Workspaces had a wrong counter (0 when this minute was already claimed or nothing
    drifted)."""
    async with engine.begin() as conn:
        claimed = (await conn.execute(_CLAIM_MINUTE_SQL, {"id": new_id()})).first()
        if claimed is None:
            return 0
        await conn.execute(_LOCK_WORKSPACES_SQL)
        corrected = (await conn.execute(_RECOUNT_SQL)).all()
    if corrected:
        logger.warning("corrected the running-step counter of %d workspace(s)", len(corrected))
    return len(corrected)
