"""The space guard: how full the free database is (spec "Data limits and storage", ticket 31).

`pg_database_size` is measured at most once a minute. The measurement is kept in the
`system_state` row `db_size`, so a request reads a cached number rather than measuring per call.
The cache expires on the database clock (app_now()), never a Python clock (ADR-0008). The prune
Job refreshes it on every run (`refresh`).

The budget and the test-only override are read from the Settings object at each call, so a test
that changes them after the app is built still sees the change.
"""

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.domain.storage import StorageLevel, retention_days, storage_level
from autoworkflows.infra.settings import Settings

CACHE_KEY = "db_size"

_CACHED_SQL = text(
    """
    SELECT (value->>'bytes')::bigint FROM system_state
    WHERE key = :key AND updated_at > app_now() - make_interval(secs => :ttl_s)
    """
)
_MEASURE_SQL = text("SELECT pg_database_size(current_database())")
_STORE_SQL = text(
    """
    INSERT INTO system_state (key, value, updated_at)
    VALUES (:key, jsonb_build_object('bytes', CAST(:bytes AS bigint)), app_now())
    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = EXCLUDED.updated_at
    """
)

CACHE_TTL_S = 60


@dataclass(frozen=True)
class SpaceState:
    used_bytes: int
    budget_bytes: int
    level: StorageLevel

    @property
    def retention_days(self) -> int:
        return retention_days(self.level)


class SpaceGuard:
    """Reads the budget and the usage. Both the API and the engine build one from their settings."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def state(self, conn: AsyncConnection) -> SpaceState:
        """The current level. Uses the cached measurement when it is under a minute old; measures
        and caches otherwise. A test override replaces the measurement and skips the database."""
        override = self._settings.db_storage_used_override
        if override is not None:
            return self._state(override)
        cached = (
            await conn.execute(_CACHED_SQL, {"key": CACHE_KEY, "ttl_s": CACHE_TTL_S})
        ).scalar_one_or_none()
        if cached is not None:
            return self._state(int(cached))
        return await self.refresh(conn)

    async def refresh(self, conn: AsyncConnection) -> SpaceState:
        """Measure the database now, cache the measurement, and return the level. The override
        still wins for the level, so a test controls what the prune Job decides."""
        measured = int((await conn.execute(_MEASURE_SQL)).scalar_one())
        await conn.execute(_STORE_SQL, {"key": CACHE_KEY, "bytes": measured})
        override = self._settings.db_storage_used_override
        return self._state(measured if override is None else override)

    def _state(self, used_bytes: int) -> SpaceState:
        budget = self._settings.db_storage_budget
        return SpaceState(
            used_bytes=used_bytes,
            budget_bytes=budget,
            level=storage_level(used_bytes, budget),
        )
