"""Cron Triggers (ticket 36, spec "Triggers" and "Cron"; ADR-0004, ADR-0008).

Config: `{"expression": "0 9 * * 1-5", "timezone": "Europe/Paris"}`. The timezone defaults to UTC.
`parse_cron_config` validates it on save and returns the zone, so a bad Trigger cannot be stored.

The scheduler loop calls `cron_tick` every second in every worker (no singleton, ADR-0004). Each
due Trigger is handled in one transaction:
  1. `SELECT ... WHERE kind = 'cron' AND next_fire_at <= app_now() ORDER BY next_fire_at, id
     LIMIT 1 FOR UPDATE SKIP LOCKED` takes the row lock. A row another loop holds is skipped, and
     a row that was just advanced no longer matches the WHERE, so two loops cannot both fire it.
  2. The latest fire F at or before now is found. If it is within MISFIRE_GRACE (1 h) of now, ONE
     Run is created for F, keyed `cron:{trigger_id}:{F}`. Fires missed before F collapse into it.
     An older F is skipped and logged. The Run is in a savepoint, so a refusal (concurrency cap,
     quota, full database) rolls back only the Run, and the trigger still advances.
  3. `next_fire_at` is advanced to the first fire after now, in the same transaction.

A disabled, archived or unpublished Workflow does not fire, but the trigger still advances.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from autoworkflows.domain.cron import (
    CODE_INVALID,
    CODE_TIMEZONE_INVALID,
    CronError,
    check_schedule,
    next_fire,
)
from autoworkflows.domain.quotas import Quotas
from autoworkflows.domain.validation import NodeCatalog
from autoworkflows.infra.schema import APP_NOW, triggers, workflows
from autoworkflows.infra.storage import SpaceGuard
from autoworkflows.runs import ConcurrencyLimitReached, RunCreationError, StorageFull, create_run
from autoworkflows.runs.quotas import QuotaExceeded

logger = logging.getLogger("autoworkflows.triggers.cron")

DEFAULT_TIMEZONE = "UTC"
MISFIRE_GRACE = timedelta(hours=1)
# Bounded work per tick, like the Run timeouts loop.
MAX_TRIGGERS_PER_TICK = 50
_CONFIG_FIELDS = frozenset({"expression", "timezone"})

_DUE_SQL = (
    select(
        triggers.c.id,
        triggers.c.workspace_id,
        triggers.c.workflow_id,
        triggers.c.config,
    )
    .where(triggers.c.kind == "cron", triggers.c.next_fire_at <= APP_NOW)
    .order_by(triggers.c.next_fire_at, triggers.c.id)
    .limit(1)
    .with_for_update(skip_locked=True)
)


class CronConfigError(Exception):
    """A cron Trigger config is refused. `code` is a domain code (cron_invalid, timezone_invalid,
    cron_interval_too_short); `path` names the config member at fault, e.g. `config/expression`."""

    def __init__(self, code: str, path: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.path = path
        self.message = message


@dataclass(frozen=True)
class CronConfig:
    expression: str
    timezone: str


@dataclass(frozen=True)
class CronContext:
    """What a Run needs to be created, as the worker passes it (the same as the error Workflow)."""

    catalog: NodeCatalog
    quotas: Quotas
    space: SpaceGuard


def parse_cron_config(
    raw: Mapping[str, Any], *, min_interval_s: int
) -> tuple[CronConfig, ZoneInfo]:
    """Validate a cron config against the `min_schedule_interval_s` quota. Returns the normalised
    config and its zone.

    Raises CronConfigError."""
    unknown = sorted(set(raw) - _CONFIG_FIELDS)
    if unknown:
        raise CronConfigError(CODE_INVALID, "config", f"unknown field(s): {', '.join(unknown)}")
    expression = raw.get("expression")
    if not isinstance(expression, str):
        raise CronConfigError(CODE_INVALID, "config/expression", "expression must be a string")
    timezone = raw.get("timezone", DEFAULT_TIMEZONE)
    if not isinstance(timezone, str):
        raise CronConfigError(CODE_TIMEZONE_INVALID, "config/timezone", "timezone must be a string")
    normalized = " ".join(expression.split())
    try:
        zone = check_schedule(normalized, timezone, min_interval_s=min_interval_s)
    except CronError as exc:
        path = "config/timezone" if exc.code == CODE_TIMEZONE_INVALID else "config/expression"
        raise CronConfigError(exc.code, path, exc.message) from exc
    return CronConfig(expression=normalized, timezone=timezone), zone


def first_fire_after(config: CronConfig, zone: ZoneInfo, now: datetime) -> datetime:
    """The next fire strictly after `now` (the database's app_now()). Used on create and edit."""
    return next_fire(config.expression, zone, now)


def latest_fire_within_grace(expression: str, zone: ZoneInfo, now: datetime) -> datetime | None:
    """The latest fire F with now - F <= MISFIRE_GRACE, or None when no fire falls in that window.

    None means the fires are older than the grace, so the caller skips them. Otherwise several
    missed fires collapse into the one latest F."""
    window_start = now - MISFIRE_GRACE
    # next_fire is strictly after its argument, so step back a microsecond to include window_start.
    first = next_fire(expression, zone, window_start - timedelta(microseconds=1))
    if first > now:
        return None
    latest = first
    while True:
        following = next_fire(expression, zone, latest)
        if following > now:
            return latest
        latest = following


async def cron_tick(
    engine: AsyncEngine, ctx: CronContext, *, max_triggers: int = MAX_TRIGGERS_PER_TICK
) -> int:
    """Handle up to `max_triggers` due cron Triggers, one transaction each. Returns how many."""
    handled = 0
    for _ in range(max_triggers):
        if not await _handle_next_due(engine, ctx):
            break
        handled += 1
    return handled


async def _handle_next_due(engine: AsyncEngine, ctx: CronContext) -> bool:
    async with engine.begin() as conn:
        row = (await conn.execute(_DUE_SQL)).mappings().one_or_none()
        if row is None:
            return False
        now = (await conn.execute(text("SELECT app_now()"))).scalar_one()
        await _fire_or_skip(conn, row, now, ctx)
    return True


# The interval quota is enforced when a Trigger is saved. A stored config is re-parsed with no
# minimum, so raising the quota later does not disable Triggers that were valid when saved.
STORED_CONFIG_MIN_INTERVAL_S = 0


async def _fire_or_skip(conn: AsyncConnection, row: Any, now: datetime, ctx: CronContext) -> None:
    """Fire the Trigger's latest missed fire if it is in the grace window, then advance it."""
    try:
        config, zone = parse_cron_config(row["config"], min_interval_s=STORED_CONFIG_MIN_INTERVAL_S)
        fire_at = latest_fire_within_grace(config.expression, zone, now)
        next_at: datetime | None = first_fire_after(config, zone, now)
    except (CronError, CronConfigError) as exc:
        # Unreachable for a Trigger saved through the API. Parking the row (NULL) keeps one bad
        # row from being selected on every tick.
        logger.error("cron trigger %s has an unusable config (%s); it stays parked", row["id"], exc)
        await _advance(conn, row["id"], None)
        return

    if fire_at is None:
        logger.warning(
            "cron trigger %s missed its fire by more than %s; no run was started",
            row["id"],
            MISFIRE_GRACE,
        )
    elif await workflow_runnable(conn, row["workflow_id"]):
        await _start_run(conn, row, config, fire_at, ctx)
    else:
        logger.info("cron trigger %s: workflow is not running; fire %s skipped", row["id"], fire_at)
    await _advance(conn, row["id"], next_at)


async def workflow_runnable(conn: AsyncConnection, workflow_id: Any) -> bool:
    # FOR NO KEY UPDATE, like the webhook intake: a concurrent disable waits for the Run to commit.
    row = (
        await conn.execute(
            select(workflows.c.enabled, workflows.c.archived_at, workflows.c.active_version_id)
            .where(workflows.c.id == workflow_id)
            .with_for_update(key_share=True)
        )
    ).one_or_none()
    return (
        row is not None
        and bool(row.enabled)
        and row.archived_at is None
        and row.active_version_id is not None
    )


async def _start_run(
    conn: AsyncConnection,
    row: Any,
    config: CronConfig,
    fire_at: datetime,
    ctx: CronContext,
) -> None:
    key = f"cron:{row['id']}:{fire_at.isoformat()}"
    payload = {
        "fire_time": fire_at.isoformat(),
        "expression": config.expression,
        "timezone": config.timezone,
    }
    try:
        async with conn.begin_nested():
            await create_run(
                conn,
                workspace_id=row["workspace_id"],
                workflow_id=row["workflow_id"],
                trigger_kind="cron",
                trigger_payload=payload,
                catalog=ctx.catalog,
                quotas=ctx.quotas,
                space=ctx.space,
                idempotency_key=key,
            )
    except (RunCreationError, ConcurrencyLimitReached, StorageFull, QuotaExceeded) as exc:
        logger.warning("cron trigger %s started no run for fire %s: %s", row["id"], fire_at, exc)
    except IntegrityError:
        # The key (trigger, fire time) is already a Run: this fire happened.
        logger.info("cron trigger %s: fire %s already has a run", row["id"], fire_at)


async def _advance(conn: AsyncConnection, trigger_id: Any, next_at: datetime | None) -> None:
    await conn.execute(
        update(triggers).where(triggers.c.id == trigger_id).values(next_fire_at=next_at)
    )
