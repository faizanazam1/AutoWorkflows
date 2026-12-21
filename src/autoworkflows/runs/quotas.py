"""Per-Workspace usage quotas for the engine (ADR-0018).

Two of the quotas are enforced below the API, where Runs are created and Steps begin, so every way
in (the API, webhooks, schedules, polling, Replays and Error workflows) meets them. The process
sets them once at startup with `configure` (api/app.py and the Worker), from the QUOTA_* settings.
Unset values mean no limit, which is the local default.

Both use the outbound token buckets (infra/rate_limits.py), keyed per Workspace:

- Runs per hour: create_run takes one token per Run it creates, except a Child Run (a Loop over a
  Sub-workflow would otherwise spend the hour in one Run; the Steps quota bounds Children). An
  empty bucket raises RunQuotaReached (runs/creation.py), which every caller already handles as a
  dropped Run.
- Steps per minute: the engine takes one token before a Step's Attempt begins. An empty bucket
  defers the Step, as an outbound rate limit does, so the Workspace slows down rather than fails.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.infra.rate_limits import take_token

RUNS_BUCKET = "quota:runs"
STEPS_BUCKET = "quota:steps"


@dataclass(frozen=True)
class EngineQuotas:
    runs_per_hour: int | None = None
    steps_per_minute: int | None = None


_current = EngineQuotas()


def configure(quotas: EngineQuotas) -> None:
    """Set the process's quotas. Called at startup; tests call it and reset it afterwards."""
    global _current
    _current = quotas


def current() -> EngineQuotas:
    return _current


async def take_step_slot(conn: AsyncConnection, workspace_id: uuid.UUID) -> float | None:
    """Spend one Step from the Workspace's per-minute quota. Returns None when the Step may run,
    otherwise the seconds until it may."""
    limit = _current.steps_per_minute
    if limit is None:
        return None
    return await take_token(conn, workspace_id, STEPS_BUCKET, capacity=limit, per_seconds=60)
