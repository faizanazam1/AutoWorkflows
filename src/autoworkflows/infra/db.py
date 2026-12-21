"""Async SQLAlchemy engine and session factory."""

from typing import Any

from sqlalchemy import URL, event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from autoworkflows.infra.clock import FakeClock


def build_engine(url: str, *, fake_clock: FakeClock | None = None) -> AsyncEngine:
    engine = create_async_engine(
        url,
        pool_size=10,
        max_overflow=10,
        pool_pre_ping=True,
    )
    if fake_clock is not None:
        _install_fake_clock(engine, fake_clock)
    return engine


def _install_fake_clock(engine: AsyncEngine, clock: FakeClock) -> None:
    """Set app.fake_now on every checkout, so app_now() returns the clock's instant.

    The setting is applied when a connection is checked out, so a clock change
    (advance_time / set_time) takes effect from the next checkout, which is the
    next transaction on a pooled connection. A transaction already open keeps
    the instant it started with.
    """

    @event.listens_for(engine.sync_engine, "checkout")
    def _set_fake_now(dbapi_connection: Any, _record: Any, _proxy: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute(f"SET app.fake_now = '{clock.now().isoformat()}'")
        finally:
            cursor.close()


def build_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


def listener_connect_kwargs(url: URL) -> dict[str, Any]:
    """asyncpg.connect arguments for a dedicated LISTEN connection, from the SQLAlchemy URL.

    Built field by field (no DSN string quoting). The URL's `ssl` query parameter, which a hosted
    database needs (e.g. `ssl=require` for Neon), is passed through, so the LISTEN connections use
    TLS like the pooled ones.
    """
    kwargs: dict[str, Any] = {
        "host": url.host,
        "port": url.port,
        "user": url.username,
        "password": url.password,
        "database": url.database,
    }
    ssl = url.query.get("ssl")
    if isinstance(ssl, str):
        kwargs["ssl"] = ssl
    return kwargs
