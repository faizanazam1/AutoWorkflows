"""Per-test databases cloned from a migrated template, with the real aw_api and aw_engine roles.

Time comes only from the database (ADR-0008): every engine built here sets app.fake_now
from the shared FakeClock on checkout, so `advance_time()` moves the clock that
`app_now()` reads.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

import asyncpg
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.infra.clock import FakeClock
from autoworkflows.infra.db import build_engine
from autoworkflows.infra.settings import Settings

TEMPLATE_DB = "aw_template"


@dataclass(frozen=True)
class ServerAddress:
    """Superuser credentials for the Postgres container."""

    host: str
    port: int
    user: str
    password: str

    def url(self, database: str) -> str:
        return URL.create(
            "postgresql+asyncpg",
            username=self.user,
            password=self.password,
            host=self.host,
            port=self.port,
            database=database,
        ).render_as_string(hide_password=False)

    async def connect(self, database: str) -> asyncpg.Connection:
        return await asyncpg.connect(
            host=self.host,
            port=self.port,
            user=self.user,
            password=self.password,
            database=database,
        )


async def create_template(server: ServerAddress) -> None:
    conn = await server.connect("postgres")
    try:
        await conn.execute(f'CREATE DATABASE "{TEMPLATE_DB}"')
    finally:
        await conn.close()


async def mark_template(server: ServerAddress) -> None:
    conn = await server.connect("postgres")
    try:
        await conn.execute(f'ALTER DATABASE "{TEMPLATE_DB}" IS_TEMPLATE true')
    finally:
        await conn.close()


async def clone_database(server: ServerAddress, name: str) -> None:
    conn = await server.connect("postgres")
    try:
        await conn.execute(f'CREATE DATABASE "{name}" TEMPLATE "{TEMPLATE_DB}"')
    finally:
        await conn.close()


async def drop_database(server: ServerAddress, name: str) -> None:
    conn = await server.connect("postgres")
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    finally:
        await conn.close()


@dataclass
class TestDatabase:
    """One test's database. Engines are built lazily and share one clock.

    Clock changes take effect at the next pooled connection checkout, so the next
    transaction sees them. A transaction already open keeps the instant it started with.
    """

    __test__ = False  # not a pytest test class, despite the name

    name: str
    owner_url: str
    api_url: str
    engine_url: str
    clock: FakeClock
    _engines: dict[str, AsyncEngine] = field(default_factory=dict, init=False, repr=False)

    @property
    def api_engine(self) -> AsyncEngine:
        return self._engine("api", self.api_url)

    @property
    def engine_engine(self) -> AsyncEngine:
        return self._engine("engine", self.engine_url)

    @property
    def owner_engine(self) -> AsyncEngine:
        """The migration owner (superuser in tests). Bypasses RLS: used for fixtures and setup."""
        return self._engine("owner", self.owner_url)

    def advance_time(self, delta: timedelta) -> None:
        self.clock.advance(delta)

    def set_time(self, instant: datetime) -> None:
        self.clock.set(instant)

    async def dispose(self) -> None:
        for engine in self._engines.values():
            await engine.dispose()
        self._engines.clear()

    def _engine(self, key: str, url: str) -> AsyncEngine:
        if key not in self._engines:
            self._engines[key] = build_engine(url, fake_clock=self.clock)
        return self._engines[key]


def make_test_database(server: ServerAddress, name: str, clock: FakeClock) -> TestDatabase:
    owner_url = server.url(name)
    # Settings derives the role URLs, so the harness and the app use the same passwords.
    settings = Settings(_env_file=None, database_url=owner_url)  # type: ignore[call-arg]
    return TestDatabase(
        name=name,
        owner_url=owner_url,
        api_url=settings.api_database_url,
        engine_url=settings.engine_database_url,
        clock=clock,
    )
