"""System Jobs: the Queue interface Steps use, applied to the `jobs` table (ticket 31, spec
"Queue, leases and claiming").

A Job is claimed with FOR UPDATE SKIP LOCKED for the lease length (queue.LEASE_S), renewed while
it runs, and completed fenced on its lease_id, exactly as a Step is. A claim of a running Job
whose lease expired is a recovery: the Job runs again, and each claim spends one attempt. A Job
that has used its last attempt and lost its lease is failed, not claimed again.

Workers drain Steps first (engine/worker.py): a Job is claimed only when no Step is claimable.
The claim takes no Run lock, because Jobs own no Run.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, text, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from autoworkflows.domain.validation import NodeCatalog
from autoworkflows.engine.queue import LEASE_S
from autoworkflows.infra.crypto import Keyring
from autoworkflows.infra.expressions import Expressions
from autoworkflows.infra.http import SsrfPolicy
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import APP_NOW, jobs
from autoworkflows.nodes.sdk import HttpClientPort

# A Job gets this many claims: the first run and two recoveries after a lapsed lease.
MAX_JOB_ATTEMPTS = 3

_FAIL_EXHAUSTED_SQL = text(
    """
    UPDATE jobs
    SET status = 'failed', error = 'the lease expired after the last attempt',
        lease_id = NULL, lease_expires_at = NULL, finished_at = app_now()
    WHERE status = 'running' AND lease_expires_at <= app_now() AND attempt >= :max_attempts
    """
)

_CLAIM_SQL = text(
    """
    WITH c AS (
      SELECT id FROM jobs
      WHERE attempt < :max_attempts
        AND ((status = 'queued' AND available_at <= app_now())
          OR (status = 'running' AND lease_expires_at <= app_now()))
      ORDER BY available_at, id
      LIMIT 1
      FOR UPDATE SKIP LOCKED
    )
    UPDATE jobs j
    SET status = 'running', lease_id = :lease_id, claimed_by = :worker_id,
        lease_expires_at = app_now() + make_interval(secs => :lease_s),
        attempt = j.attempt + 1
    FROM c WHERE j.id = c.id
    RETURNING j.id, j.kind, j.payload, j.workspace_id, j.lease_id, j.attempt
    """
)

# The hourly singleton (ADR-0004): every worker may insert it, and the UNIQUE dedupe_key makes
# all but the first a no-op. The hour is taken from the database clock, in UTC.
_HOURLY_PRUNE_SQL = text(
    """
    INSERT INTO jobs (id, kind, payload, status, available_at, attempt, dedupe_key, created_at)
    VALUES (
      :id, 'prune', '{}'::jsonb, 'queued', app_now(), 0,
      'prune:' || to_char(date_trunc('hour', app_now() AT TIME ZONE 'UTC'), 'YYYY-MM-DD"T"HH24'),
      app_now()
    )
    ON CONFLICT (dedupe_key) DO NOTHING
    RETURNING id
    """
)


class LostLease(Exception):
    """The Job's lease was taken back (it expired and another worker claimed it). Its result is
    dropped: the completion would be fenced out anyway."""


@dataclass(frozen=True)
class ClaimedJob:
    id: uuid.UUID
    kind: str
    payload: dict[str, Any]
    workspace_id: uuid.UUID | None
    lease_id: uuid.UUID
    attempt: int


@dataclass(frozen=True)
class JobContext:
    """What a Job handler may use. `payload` is the Job's own payload. `renew` extends the lease
    between units of work, and raises LostLease when the lease has gone (so a long Job stops
    instead of running beside its successor).

    The rest serve the poll Job (ticket 54), which makes an outbound request and starts Runs:
    `api_engine` reads credentials under RLS, `http` is the SSRF-guarded client, `expressions`
    evaluates the items, and `catalog` is what create_run needs. `policy` is the policy `http`
    uses; the IMAP source (ticket 08) checks its host against the same one."""

    payload: dict[str, Any]
    engine: AsyncEngine
    batch_size: int
    retention_days: int
    renew: Callable[[], Awaitable[None]]
    keyring: Keyring
    api_engine: AsyncEngine
    http: HttpClientPort
    policy: SsrfPolicy
    expressions: Expressions
    catalog: NodeCatalog


async def claim_job(conn: AsyncConnection, worker_id: str) -> ClaimedJob | None:
    """Claim the oldest due Job, or None. Exhausted Jobs whose lease lapsed are failed first."""
    await conn.execute(_FAIL_EXHAUSTED_SQL, {"max_attempts": MAX_JOB_ATTEMPTS})
    row = (
        (
            await conn.execute(
                _CLAIM_SQL,
                {
                    "lease_id": new_id(),
                    "worker_id": worker_id,
                    "lease_s": LEASE_S,
                    "max_attempts": MAX_JOB_ATTEMPTS,
                },
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    return ClaimedJob(
        id=row["id"],
        kind=row["kind"],
        payload=dict(row["payload"]),
        workspace_id=row["workspace_id"],
        lease_id=row["lease_id"],
        attempt=row["attempt"],
    )


async def renew_job_lease(conn: AsyncConnection, job: ClaimedJob) -> bool:
    """Push the lease `LEASE_S` seconds out. False when the lease no longer matches."""
    renewed = await conn.execute(
        update(jobs)
        .where(jobs.c.id == job.id, jobs.c.lease_id == job.lease_id, jobs.c.status == "running")
        .values(lease_expires_at=func.app_now() + func.make_interval(0, 0, 0, 0, 0, 0, LEASE_S))
        .returning(jobs.c.id)
    )
    return renewed.first() is not None


async def complete_job(conn: AsyncConnection, job: ClaimedJob, *, error: str | None) -> bool:
    """Finish a Job, fenced on its lease. False when the lease was taken back: nothing changes."""
    done = await conn.execute(
        update(jobs)
        .where(jobs.c.id == job.id, jobs.c.lease_id == job.lease_id, jobs.c.status == "running")
        .values(
            status="failed" if error is not None else "succeeded",
            error=error,
            lease_id=None,
            lease_expires_at=None,
            finished_at=APP_NOW,
        )
        .returning(jobs.c.id)
    )
    return done.first() is not None


async def enqueue_hourly_prune(conn: AsyncConnection) -> bool:
    """Insert this hour's `prune` Job if no worker has already. True when this call inserted it."""
    inserted = await conn.execute(_HOURLY_PRUNE_SQL, {"id": new_id()})
    return inserted.first() is not None
