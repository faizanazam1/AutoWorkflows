"""Shared fixtures: a session-scoped Postgres 17 container migrated to head."""

from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import AsyncEngine
from testcontainers.community.postgres import PostgresContainer

from autoworkflows.infra.db import build_engine
from autoworkflows.infra.settings import Settings

REPO_ROOT = Path(__file__).resolve().parent.parent


def alembic_config(url: str) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    with PostgresContainer("postgres:17") as pg:
        url = (
            f"postgresql+asyncpg://{pg.username}:{pg.password}"
            f"@{pg.get_container_host_ip()}:{pg.get_exposed_port(5432)}/{pg.dbname}"
        )
        command.upgrade(alembic_config(url), "head")
        yield url


@pytest.fixture
def settings(postgres_url: str, tmp_path: Path) -> Settings:
    # _env_file=None keeps a developer's local .env out of the tests.
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=postgres_url,
        spa_dist_dir=tmp_path / "no-such-dist",
    )


@pytest.fixture
async def engine(postgres_url: str) -> AsyncIterator[AsyncEngine]:
    eng = build_engine(postgres_url)
    yield eng
    await eng.dispose()
