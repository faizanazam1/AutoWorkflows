"""The queue: claiming Steps and beginning Attempts (engine-design.md "Claim", "Attempt begin").

Claiming takes no Run lock (ADR-0002). Every claim gets a fresh lease_id, and completion is
fenced on it. Beginning an Attempt is a short fenced transaction on the same lease that also
writes the Step's `running` Run event.

Lock order: every transaction that touches both a Run and its Steps locks the Run row FIRST
(completion, cancellation, begin_attempt). The claim locks only the Step row and must never take
the Run lock, otherwise claim (Step → Run) and cancel (Run → Step) could deadlock.
"""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import APP_NOW, runs, step_attempts, step_runs
from autoworkflows.runs.events import append_events, step_status_event
from autoworkflows.runs.quotas import STEPS_METRIC, bump_daily

_CLAIM_SQL = text(
    """
    WITH c AS (
      SELECT id FROM step_runs
      WHERE status = 'queued' AND available_at <= app_now()
      ORDER BY available_at, id
      LIMIT 1
      FOR UPDATE SKIP LOCKED
    )
    UPDATE step_runs s
    SET status = 'running', lease_id = :lease_id, claimed_by = :worker_id,
        lease_expires_at = app_now() + interval '30 seconds', updated_at = app_now()
    FROM c WHERE s.id = c.id
    RETURNING s.id, s.run_id, s.workspace_id, s.node_key, s.node_type, s.type_version,
              s.lease_id
    """
)

_NEXT_DUE_SQL = text(
    """
    SELECT EXTRACT(EPOCH FROM (min(available_at) - app_now()))
    FROM step_runs
    WHERE status IN ('queued', 'waiting') AND available_at > app_now()
    """
)


@dataclass(frozen=True)
class ClaimedStep:
    """A Step this worker holds under a lease.

    `attempt` is 0 straight out of the claim. The runtime sets it to the Attempt number returned
    by begin_attempt before completing the Step.
    """

    id: uuid.UUID
    run_id: uuid.UUID
    workspace_id: uuid.UUID
    node_key: str
    node_type: str
    type_version: int
    lease_id: uuid.UUID
    attempt: int = 0


async def claim_step(conn: AsyncConnection, worker_id: str) -> ClaimedStep | None:
    """Claim the oldest due queued Step, or return None when there is none."""
    row = (
        (await conn.execute(_CLAIM_SQL, {"lease_id": new_id(), "worker_id": worker_id}))
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    return ClaimedStep(
        id=row["id"],
        run_id=row["run_id"],
        workspace_id=row["workspace_id"],
        node_key=row["node_key"],
        node_type=row["node_type"],
        type_version=row["type_version"],
        lease_id=row["lease_id"],
    )


async def begin_attempt(
    conn: AsyncConnection, claimed: ClaimedStep, *, input: dict[str, Any]
) -> int | None:
    """Begin the next Attempt: bump the counter, store the input, insert the attempt row, and
    write the Step's `running` event carrying the Attempt number.

    Returns the new attempt number, or None when the lease no longer matches (fenced out).
    """
    # Run lock first (see the module docstring); append_events would take it anyway, but only
    # after the Step row, which is the order that can deadlock against cancellation.
    await conn.execute(select(runs.c.id).where(runs.c.id == claimed.run_id).with_for_update())
    attempt = (
        await conn.execute(
            update(step_runs)
            .where(
                step_runs.c.id == claimed.id,
                step_runs.c.lease_id == claimed.lease_id,
                step_runs.c.status == "running",
            )
            .values(
                attempt=step_runs.c.attempt + 1,
                started_at=func.coalesce(step_runs.c.started_at, APP_NOW),
                input=input,
                updated_at=APP_NOW,
            )
            .returning(step_runs.c.attempt)
        )
    ).scalar_one_or_none()
    if attempt is None:
        return None
    if attempt == 1:
        # A Step counts once against steps_per_day, however many Attempts it takes. The count
        # is informational here: a Step that is already queued or running is never blocked.
        await bump_daily(conn, claimed.workspace_id, STEPS_METRIC, 1)
    await conn.execute(
        insert(step_attempts).values(
            id=new_id(),
            workspace_id=claimed.workspace_id,
            step_id=claimed.id,
            run_id=claimed.run_id,
            attempt_no=attempt,
            started_at=APP_NOW,
        )
    )
    await append_events(
        conn,
        claimed.run_id,
        claimed.workspace_id,
        [
            step_status_event(
                step_id=claimed.id, node_key=claimed.node_key, status="running", attempt=attempt
            )
        ],
    )
    return int(attempt)


async def next_due_seconds(conn: AsyncConnection) -> float | None:
    """Seconds until the earliest future `available_at` of a queued or waiting Step, if any."""
    value = (await conn.execute(_NEXT_DUE_SQL)).scalar_one_or_none()
    return None if value is None else float(value)
