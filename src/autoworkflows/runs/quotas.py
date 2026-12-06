"""Daily usage counters and the QuotaExceeded refusal (spec "Outbound integrations and
protection", ticket 37).

A daily counter is one `usage_counters` row per Workspace, metric and UTC day. It is bumped
with a single upsert, so a count is never lost or doubled under concurrency. The day and its
reset instant are computed in SQL from app_now() (ADR-0008), never in Python.

Counters are soft limits under concurrency: a check reads the count, so two racing Runs can
both pass the last slot. Each increment itself is exact.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.infra.ids import new_id

RUNS_METRIC = "runs"
STEPS_METRIC = "steps"

# The UTC day that app_now() is in. The window_start of every daily counter.
_DAY_START = "date_trunc('day', app_now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"

_BUMP_SQL = text(
    f"""
    INSERT INTO usage_counters (id, workspace_id, metric, window_start, count)
    VALUES (:id, :workspace_id, :metric, {_DAY_START}, :amount)
    ON CONFLICT (workspace_id, metric, window_start)
    DO UPDATE SET count = usage_counters.count + :amount
    RETURNING count
    """
)

_COUNT_SQL = text(
    f"""
    SELECT count FROM usage_counters
    WHERE workspace_id = :workspace_id AND metric = :metric AND window_start = {_DAY_START}
    """
)

_RESET_SQL = text(
    f"""
    WITH w AS (SELECT ({_DAY_START}) + interval '1 day' AS resets_at)
    SELECT resets_at,
           greatest(1, ceil(extract(epoch FROM (resets_at - app_now()))))::int AS retry_after_s
    FROM w
    """
)


class QuotaExceeded(Exception):
    """A quota refuses the request. The API maps it to 429 `quota_exceeded`.

    `resets_at` and `retry_after_s` are set for daily quotas and None for the Workflows count,
    which has no reset.
    """

    def __init__(
        self,
        quota: str,
        limit: int,
        *,
        resets_at: datetime | None = None,
        retry_after_s: int | None = None,
    ) -> None:
        super().__init__(f"quota {quota} is exhausted (limit {limit})")
        self.quota = quota
        self.limit = limit
        self.resets_at = resets_at
        self.retry_after_s = retry_after_s

    def body(self) -> dict[str, Any]:
        """Problem members: `quota`, `limit` and, for a daily quota, `resets_at` (ISO 8601)."""
        out: dict[str, Any] = {"quota": self.quota, "limit": self.limit}
        if self.resets_at is not None:
            out["resets_at"] = self.resets_at.isoformat()
        return out

    def headers(self) -> dict[str, str]:
        return {} if self.retry_after_s is None else {"Retry-After": str(self.retry_after_s)}

    def title(self) -> str:
        return f"Quota exceeded: {self.quota}"

    def detail(self) -> str:
        if self.resets_at is None:
            return f"This Workspace may hold at most {self.limit} {self.quota}."
        return (
            f"This Workspace may use at most {self.limit} ({self.quota}) per day. "
            f"The quota resets at {self.resets_at.isoformat()}."
        )


@dataclass(frozen=True)
class DailyReset:
    resets_at: datetime
    retry_after_s: int


async def bump_daily(
    conn: AsyncConnection, workspace_id: uuid.UUID, metric: str, amount: int
) -> int:
    """Add `amount` to today's counter and return the new count."""
    count = (
        await conn.execute(
            _BUMP_SQL,
            {
                "id": new_id(),
                "workspace_id": workspace_id,
                "metric": metric,
                "amount": amount,
            },
        )
    ).scalar_one()
    return int(count)


async def daily_count(conn: AsyncConnection, workspace_id: uuid.UUID, metric: str) -> int:
    """Today's count so far, 0 when nothing has been counted."""
    value = (
        await conn.execute(_COUNT_SQL, {"workspace_id": workspace_id, "metric": metric})
    ).scalar_one_or_none()
    return 0 if value is None else int(value)


async def next_daily_reset(conn: AsyncConnection) -> DailyReset:
    """The next UTC midnight, and the seconds until it (at least 1)."""
    row = (await conn.execute(_RESET_SQL)).one()
    return DailyReset(resets_at=row.resets_at, retry_after_s=int(row.retry_after_s))


# Email (ticket 39). The Workspace counts its Workflow emails per day; the platform counts both
# categories in a global table, so the 250 Workflow emails and the 50 account emails are shared by
# every Workspace.
EMAILS_METRIC = "emails"
PLATFORM_WORKFLOW_EMAILS = "workflow_emails"
PLATFORM_ACCOUNT_EMAILS = "account_emails"

_PLATFORM_BUMP_SQL = text(
    f"""
    INSERT INTO platform_usage_counters (metric, window_start, count)
    VALUES (:metric, {_DAY_START}, 1)
    ON CONFLICT (metric, window_start)
    DO UPDATE SET count = platform_usage_counters.count + 1
    RETURNING count
    """
)


async def _bump_platform(conn: AsyncConnection, metric: str) -> int:
    count = (await conn.execute(_PLATFORM_BUMP_SQL, {"metric": metric})).scalar_one()
    return int(count)


async def _platform_refusal(conn: AsyncConnection, quota: str, limit: int) -> QuotaExceeded:
    reset = await next_daily_reset(conn)
    return QuotaExceeded(quota, limit, resets_at=reset.resets_at, retry_after_s=reset.retry_after_s)


async def reserve_workflow_email(
    conn: AsyncConnection,
    workspace_id: uuid.UUID,
    *,
    per_workspace: int,
    platform_per_day: int,
) -> None:
    """Count one Workflow email against the Workspace and the platform. Raises QuotaExceeded when
    either is used up. The caller's transaction rolls back then, so nothing stays counted."""
    count = await bump_daily(conn, workspace_id, EMAILS_METRIC, 1)
    if count > per_workspace:
        reset = await next_daily_reset(conn)
        raise QuotaExceeded(
            EMAILS_METRIC,
            per_workspace,
            resets_at=reset.resets_at,
            retry_after_s=reset.retry_after_s,
        )
    if await _bump_platform(conn, PLATFORM_WORKFLOW_EMAILS) > platform_per_day:
        raise await _platform_refusal(
            conn, f"platform_{PLATFORM_WORKFLOW_EMAILS}", platform_per_day
        )


async def reserve_account_email(conn: AsyncConnection, *, platform_per_day: int) -> None:
    """Count one account email (sign-up, verification, reset) against the platform's reserved
    share. Raises QuotaExceeded when the share is used up."""
    if await _bump_platform(conn, PLATFORM_ACCOUNT_EMAILS) > platform_per_day:
        raise await _platform_refusal(conn, f"platform_{PLATFORM_ACCOUNT_EMAILS}", platform_per_day)
