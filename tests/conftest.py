"""Shared fixtures for seam A: one Postgres 17 container, a migrated template, a clone per test."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from testcontainers.community.postgres import PostgresContainer

from autoworkflows.api.app import create_app
from autoworkflows.infra.clock import FakeClock
from autoworkflows.infra.settings import Settings
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import (
    TEMPLATE_DB,
    ServerAddress,
    TestDatabase,
    clone_database,
    create_template,
    drop_database,
    make_test_database,
    mark_template,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def alembic_config(url: str) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


@pytest.fixture(scope="session")
def postgres_server() -> Iterator[ServerAddress]:
    """One Postgres 17 container, with aw_template migrated to head."""
    with PostgresContainer("postgres:17") as pg:
        server = ServerAddress(
            host=pg.get_container_host_ip(),
            port=int(pg.get_exposed_port(5432)),
            user=pg.username,
            password=pg.password,
        )
        asyncio.run(create_template(server))
        command.upgrade(alembic_config(server.url(TEMPLATE_DB)), "head")
        asyncio.run(mark_template(server))
        yield server


@pytest_asyncio.fixture(loop_scope="function")
async def db(postgres_server: ServerAddress) -> AsyncIterator[TestDatabase]:
    """A fresh clone of the migrated template for this test, with its own fake clock."""
    name = f"t_{uuid.uuid4().hex}"
    await clone_database(postgres_server, name)
    test_db = make_test_database(postgres_server, name, FakeClock())
    try:
        yield test_db
    finally:
        await test_db.dispose()
        await drop_database(postgres_server, name)


@pytest.fixture
def settings(db: TestDatabase, tmp_path: Path) -> Settings:
    # _env_file=None keeps a developer's local .env out of the tests.
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=db.owner_url,
        spa_dist_dir=tmp_path / "no-such-dist",
    )


@pytest_asyncio.fixture(loop_scope="function")
async def app_client(settings: Settings, db: TestDatabase) -> AsyncIterator[AsyncClient]:
    """Unauthenticated client. Sends X-Requested-With by default (CSRF header, spec "Sessions")."""
    app = create_app(settings, db.api_engine)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Requested-With": "test"},
    ) as client:
        yield client


@pytest.fixture
def app(settings: Settings, db: TestDatabase) -> FastAPI:
    """The FastAPI app under test, for tests that need dependency overrides."""
    return create_app(settings, db.api_engine)


@pytest_asyncio.fixture(loop_scope="function")
async def workspace_factory(db: TestDatabase) -> AsyncIterator[WorkspaceFactory]:
    """Creates Workspaces (and an owner user) directly in the database, as the owner role."""
    yield WorkspaceFactory(db)


@pytest_asyncio.fixture(loop_scope="function")
async def as_workspace(app: FastAPI) -> AsyncIterator[AsWorkspace]:
    """Builds clients authenticated as a given Workspace and role, via a dependency override.

    Use this for tenant routes before/independent of real auth. Real login flows are tested
    in the auth tests.
    """
    helper = AsWorkspace(app)
    try:
        yield helper
    finally:
        await helper.aclose()
