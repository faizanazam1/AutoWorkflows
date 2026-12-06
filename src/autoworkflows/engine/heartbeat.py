"""The lease heartbeat (spec "Queue, leases and claiming"; engine-design.md "Heartbeat").

While an executor runs, a heartbeat task renews the Step's lease: `lease_expires_at = app_now() +
30 s`, every 10 s. Each renewal is fenced on the lease_id and status, so
once another worker has recovered the Step the renewal matches no row and the heartbeat reports
the lease lost. The heartbeat touches only the Step row and never takes the Run lock: renewals
are short, and they never wait behind a completion.

A renewal that fails for another reason (a dropped connection) is logged and retried at the next
interval. It does not end the lease: only a fenced zero-row renewal does.
"""

import asyncio
import logging
from typing import Final

from sqlalchemy import func, literal_column, update
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.engine.queue import LEASE_S, ClaimedStep
from autoworkflows.infra.failpoints import failpoint
from autoworkflows.infra.schema import step_runs

logger = logging.getLogger("autoworkflows.engine.heartbeat")

HEARTBEAT_INTERVAL_S: Final = 10.0


async def hold_lease(engine: AsyncEngine, claimed: ClaimedStep, interval_s: float) -> None:
    """Renew the lease of `claimed` until it is lost. Returns when the lease is lost.

    The first renewal comes one interval after the Attempt starts: the claim's lease already runs
    for 30 s, so an executor that finishes quickly never renews at all."""
    while True:
        await asyncio.sleep(interval_s)
        failpoint("before_heartbeat")
        try:
            renewed = await _renew(engine, claimed)
        except Exception:
            logger.exception("could not renew the lease of step %s; retrying", claimed.id)
        else:
            if not renewed:
                logger.warning("the lease of step %s was lost; its result is dropped", claimed.id)
                return


async def _renew(engine: AsyncEngine, claimed: ClaimedStep) -> bool:
    """One fenced renewal. False when the lease no longer matches (another worker recovered it)."""
    async with engine.begin() as conn:
        row = (
            await conn.execute(
                update(step_runs)
                .where(
                    step_runs.c.id == claimed.id,
                    step_runs.c.lease_id == claimed.lease_id,
                    step_runs.c.status == "running",
                )
                .values(
                    lease_expires_at=literal_column("app_now()")
                    + func.make_interval(0, 0, 0, 0, 0, 0, LEASE_S)
                )
                .returning(step_runs.c.id)
            )
        ).first()
    return row is not None
