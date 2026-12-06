"""The queue: claiming Steps and beginning Attempts (engine-design.md "Claim", "Attempt begin").

Claiming takes no Run lock (ADR-0002). Every claim gets a fresh lease_id, and completion is
fenced on it. Beginning an Attempt is a short fenced transaction on the same lease that also
writes the Step's `running` Run event. A claim of a running Step whose lease expired is a
recovery: begin_attempt closes the lapsed Attempt as `lease_expired` in that same transaction.

Lock order: every transaction that touches both a Run and its Steps locks the Run row FIRST
(completion, cancellation, begin_attempt). The claim locks only the Step row and must never take
the Run lock, otherwise claim (Step → Run) and cancel (Run → Step) could deadlock.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Float, cast, func, insert, literal_column, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import APP_NOW, runs, step_attempts, step_runs
from autoworkflows.infra.workspace_slots import release_running_slots
from autoworkflows.runs.events import NewEvent, append_events, step_status_event
from autoworkflows.runs.quotas import STEPS_METRIC, bump_daily

# A claim holds a Step for this many seconds of the database clock unless its heartbeat renews it
# (engine/heartbeat.py). Recovery is the claim after that.
LEASE_S = 30

# One claim: the next Workspace in round-robin order (least recently claimed first) that has a
# Step it may run, and that Step. The shape is spiked in docs/agents/spike-lateral-skip-locked.md:
# the Workspaces are sorted in a MATERIALIZED CTE and the LATERAL is evaluated lazily in that
# order, so the LIMIT stops it at the first Workspace with a claimable Step. A plain ORDER BY above
# the LATERAL would lock one Step in every Workspace.
#
# A Workspace is eligible for a new Step while running_steps < max_running_steps. A lapsed
# `running` Step is always eligible: it already holds a slot, so its recovery takes none, and a
# capped Workspace could otherwise never recover it. The pick's Step row is locked with SKIP
# LOCKED, so no two claims return the same Step. The Workspace row is then updated with the cap
# re-checked, so the check and the increment are one atomic step (waiting, if needed, for the
# other claim's Workspace update). A due `waiting` Step is claimed as a timer resume: its resume is
# set here, and the executor is called with it. A Step recovered from a lapsed lease keeps the
# resume it had.
_CLAIM_SQL = text(
    """
    WITH ws AS MATERIALIZED (
      SELECT id, running_steps, max_running_steps, last_claimed_at
      FROM workspaces
      ORDER BY last_claimed_at NULLS FIRST, id
    ),
    pick AS MATERIALIZED (
      SELECT w.id AS workspace_id, p.id AS step_id, p.prev_status
      FROM ws w
      CROSS JOIN LATERAL (
        SELECT s.id, s.status AS prev_status
        FROM step_runs s
        WHERE s.workspace_id = w.id
          AND ((s.status IN ('queued', 'waiting') AND s.available_at <= app_now()
                AND w.running_steps < w.max_running_steps)
            OR (s.status = 'running' AND s.lease_expires_at <= app_now()))
        ORDER BY s.available_at, s.id
        LIMIT 1
        FOR UPDATE OF s SKIP LOCKED
      ) p
      LIMIT 1
    ),
    won AS (
      UPDATE workspaces x
      SET last_claimed_at = app_now(),
          running_steps = x.running_steps
            + CASE WHEN pick.prev_status = 'running' THEN 0 ELSE 1 END
      FROM pick
      WHERE x.id = pick.workspace_id
        AND (pick.prev_status = 'running' OR x.running_steps < x.max_running_steps)
      RETURNING pick.step_id
    )
    UPDATE step_runs s
    SET status = 'running', lease_id = :lease_id, claimed_by = :worker_id,
        lease_expires_at = app_now() + make_interval(secs => :lease_s), updated_at = app_now(),
        resume = CASE WHEN pick.prev_status = 'waiting'
                      THEN jsonb_build_object('reason', 'timer', 'payload', CAST(NULL AS jsonb))
                      ELSE s.resume END
    FROM pick
    JOIN won ON won.step_id = pick.step_id
    WHERE s.id = pick.step_id
    RETURNING s.id, s.run_id, s.workspace_id, s.node_key, s.node_type, s.type_version,
              s.lease_id, s.available_at, app_now() AS claimed_at
    """
)

_NEXT_DUE_SQL = text(
    """
    SELECT EXTRACT(EPOCH FROM (min(available_at) - app_now()))
    FROM step_runs
    WHERE status IN ('queued', 'waiting') AND available_at > app_now()
    """
)


# The Attempt outcomes that spend retry budget (engine-design.md "Suspend and resume"). A succeeded
# or suspended Attempt never does, so resuming a waiting Step is free. For a Step that never
# suspends, these are exactly the Attempts before the last one.
BUDGET_OUTCOMES = ("retry_scheduled", "failed", "timeout", "lease_expired")


async def failed_attempts(conn: AsyncConnection, step_id: uuid.UUID) -> int:
    """How many of the Step's Attempts spent retry budget (see BUDGET_OUTCOMES)."""
    count = (
        await conn.execute(
            select(func.count())
            .select_from(step_attempts)
            .where(
                step_attempts.c.step_id == step_id,
                step_attempts.c.outcome.in_(BUDGET_OUTCOMES),
            )
        )
    ).scalar_one()
    return int(count)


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
    # When the Step became due, and the database time of its claim (for the queue lag metric).
    available_at: datetime | None = None
    claimed_at: datetime | None = None


async def claim_step(conn: AsyncConnection, worker_id: str) -> ClaimedStep | None:
    """Claim the oldest due Step, or return None when there is none. A due Step is a queued one
    whose time has come, or a running one whose lease has expired (its worker crashed or
    stalled). A recovered Step gets a fresh lease_id, so the old holder is fenced out."""
    row = (
        (
            await conn.execute(
                _CLAIM_SQL,
                {"lease_id": new_id(), "worker_id": worker_id, "lease_s": LEASE_S},
            )
        )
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
        available_at=row["available_at"],
        claimed_at=row["claimed_at"],
    )


@dataclass(frozen=True)
class BegunAttempt:
    """What begin_attempt decided for a claim.

    `attempt` is the Attempt to execute, or, when `exhausted`, the last Attempt the Step used.
    `recovered_attempt` is the Attempt whose lease had expired, now closed as `lease_expired`
    (None when the claim was not a recovery). `exhausted` means no Attempts remain: the caller
    fails the Step with error_class `lease_expired` and runs no executor.
    """

    attempt: int
    recovered_attempt: int | None
    exhausted: bool


async def begin_attempt(
    conn: AsyncConnection,
    claimed: ClaimedStep,
    *,
    input: dict[str, Any],
    max_attempts: int,
) -> BegunAttempt | None:
    """Begin the next Attempt: bump the counter, store the input, insert the attempt row, and
    write the Step's `running` event carrying the Attempt number.

    A claim that recovered an expired lease first closes the dangling Attempt row as
    `lease_expired` (an Attempt that began but never completed). If Attempts remain under
    `max_attempts`, the Step runs again at once; otherwise the result says `exhausted`.
    A claim that died before any Attempt began (crash after the claim) closes nothing and
    spends no budget.

    Returns None when the lease no longer matches (fenced out).
    """
    # Run lock first (see the module docstring); append_events would take it anyway, but only
    # after the Step row, which is the order that can deadlock against cancellation.
    await conn.execute(select(runs.c.id).where(runs.c.id == claimed.run_id).with_for_update())
    current = (
        await conn.execute(
            select(step_runs.c.attempt)
            .where(
                step_runs.c.id == claimed.id,
                step_runs.c.lease_id == claimed.lease_id,
                step_runs.c.status == "running",
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if current is None:
        return None
    # The Attempt the expired lease was executing, if it began. Attempt numbers are dense, so
    # it is the Step's counter.
    recovered = (
        await conn.execute(
            update(step_attempts)
            .where(
                step_attempts.c.step_id == claimed.id,
                step_attempts.c.attempt_no == current,
                step_attempts.c.finished_at.is_(None),
            )
            .values(
                finished_at=APP_NOW,
                outcome="lease_expired",
                error_class="lease_expired",
                message="the worker's lease expired before the Attempt completed",
            )
            .returning(step_attempts.c.attempt_no)
        )
    ).scalar_one_or_none()
    if await failed_attempts(conn, claimed.id) >= max_attempts:
        return BegunAttempt(attempt=current, recovered_attempt=recovered, exhausted=True)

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
    ).scalar_one()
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
    return BegunAttempt(attempt=int(attempt), recovered_attempt=recovered, exhausted=False)


async def next_due_seconds(conn: AsyncConnection) -> float | None:
    """Seconds until the earliest future `available_at` of a queued or waiting Step, if any."""
    value = (await conn.execute(_NEXT_DUE_SQL)).scalar_one_or_none()
    return None if value is None else float(value)


_QUEUE_DEPTH_SQL = text(
    """
    SELECT status, count(*) FROM step_runs
    WHERE status IN ('queued', 'waiting', 'running')
    GROUP BY status
    """
)


async def queue_depth(conn: AsyncConnection) -> dict[str, int]:
    """Steps per queued, waiting or running status. A status with no Steps is absent."""
    rows = (await conn.execute(_QUEUE_DEPTH_SQL)).all()
    return {str(status): int(count) for status, count in rows}


async def defer_step(conn: AsyncConnection, claimed: ClaimedStep, wait_s: float) -> bool:
    """Defer a claimed Step whose outbound bucket was empty (engine-design.md "Attempt begin").

    The Step goes back to `queued`, due `wait_s` seconds of the database clock from now. The lease
    is cleared. No Attempt begins: the attempt counter, the retry budget and the attempt rows are
    unchanged. `deferrals` goes up, and the Step's status event carries `deferred: true`.

    Takes the Run lock first, then updates the Step fenced on its lease. Returns False when the
    lease no longer matches, in which case nothing changes.
    """
    await conn.execute(select(runs.c.id).where(runs.c.id == claimed.run_id).with_for_update())
    deferred = (
        await conn.execute(
            update(step_runs)
            .where(
                step_runs.c.id == claimed.id,
                step_runs.c.lease_id == claimed.lease_id,
                step_runs.c.status == "running",
            )
            .values(
                status="queued",
                lease_id=None,
                lease_expires_at=None,
                available_at=literal_column("app_now()")
                + func.make_interval(0, 0, 0, 0, 0, 0, cast(wait_s, Float)),
                deferrals=step_runs.c.deferrals + 1,
                updated_at=APP_NOW,
            )
            .returning(step_runs.c.id)
        )
    ).first()
    if deferred is None:
        return False
    await append_events(
        conn,
        claimed.run_id,
        claimed.workspace_id,
        [
            NewEvent(
                "step_status",
                {"status": "queued", "deferred": True},
                step_id=claimed.id,
                node_key=claimed.node_key,
            )
        ],
    )
    await release_running_slots(conn, claimed.workspace_id)
    return True
