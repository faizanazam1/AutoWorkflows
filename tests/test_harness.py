"""Proves the harness: isolated clones, the real app roles, and a clock that moves on request."""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.infra.clock import DEFAULT_START
from autoworkflows.infra.db import build_engine
from tests.harness.database import TEMPLATE_DB, TestDatabase


async def _scalar(engine: AsyncEngine, sql: str) -> Any:
    async with engine.connect() as conn:
        return (await conn.execute(text(sql))).scalar_one()


async def test_each_test_gets_its_own_clone(db: TestDatabase) -> None:
    owner = build_engine(db.owner_url)
    try:
        assert await _scalar(owner, "SELECT current_database()") == db.name
        async with owner.begin() as conn:
            await conn.execute(text("CREATE TABLE harness_marker (id int)"))
    finally:
        await owner.dispose()


async def test_tables_from_other_tests_are_absent(db: TestDatabase) -> None:
    # Whatever another test created in its own clone must not appear here,
    # and the template must not change either.
    owner = build_engine(db.owner_url)
    template = build_engine(
        make_url(db.owner_url).set(database=TEMPLATE_DB).render_as_string(hide_password=False)
    )
    try:
        assert await _scalar(owner, "SELECT to_regclass('harness_marker')") is None
        assert await _scalar(template, "SELECT to_regclass('harness_marker')") is None
    finally:
        await owner.dispose()
        await template.dispose()


async def test_api_role_enforces_rls_and_is_not_privileged(db: TestDatabase) -> None:
    row = await _scalar_row(
        db.api_engine,
        "SELECT current_user, rolbypassrls, rolsuper FROM pg_roles WHERE rolname = current_user",
    )
    assert row == ("aw_api", False, False)


async def test_engine_role_bypasses_rls_and_is_not_superuser(db: TestDatabase) -> None:
    row = await _scalar_row(
        db.engine_engine,
        "SELECT current_user, rolbypassrls, rolsuper FROM pg_roles WHERE rolname = current_user",
    )
    assert row == ("aw_engine", True, False)


async def test_app_roles_own_no_tables(db: TestDatabase) -> None:
    owner = build_engine(db.owner_url)
    try:
        async with owner.connect() as conn:
            owners = {
                r[0]
                for r in (
                    await conn.execute(
                        text("SELECT tableowner FROM pg_tables WHERE schemaname = 'public'")
                    )
                ).all()
            }
    finally:
        await owner.dispose()
    assert owners.isdisjoint({"aw_api", "aw_engine"})


async def test_app_now_returns_the_fake_instant(db: TestDatabase) -> None:
    assert await _scalar(db.api_engine, "SELECT app_now()") == DEFAULT_START


async def test_time_does_not_move_between_transactions(db: TestDatabase) -> None:
    first = await _scalar(db.api_engine, "SELECT app_now()")
    second = await _scalar(db.api_engine, "SELECT app_now()")
    assert first == second == DEFAULT_START


async def test_advance_time_moves_the_next_transaction(db: TestDatabase) -> None:
    db.advance_time(timedelta(minutes=5))
    assert await _scalar(db.api_engine, "SELECT app_now()") == DEFAULT_START + timedelta(minutes=5)
    db.set_time(datetime(2030, 6, 1, 12, tzinfo=UTC))
    assert await _scalar(db.engine_engine, "SELECT app_now()") == datetime(
        2030, 6, 1, 12, tzinfo=UTC
    )


async def test_without_fake_clock_app_now_tracks_real_time(db: TestDatabase) -> None:
    owner = build_engine(db.owner_url)
    try:
        first = await _scalar(owner, "SELECT app_now()")
        second = await _scalar(owner, "SELECT app_now()")
    finally:
        await owner.dispose()
    assert abs(datetime.now(UTC) - second) < timedelta(minutes=1)
    assert second > first


async def _scalar_row(engine: AsyncEngine, sql: str) -> tuple[Any, ...]:
    async with engine.connect() as conn:
        return tuple((await conn.execute(text(sql))).one())
