"""Fixtures for the load tests (ticket 57). Every engine here is built on the real clock.

The shared `db` fixture installs the FakeClock on its engines, which would make every lag and
rate in these tests meaningless (app_now() would be 2026-01-01). So these fixtures take the
database clone and the migrated template from tests/conftest.py, but build their own engines with
`build_engine(url)` and no fake clock, as tests/test_harness.py does to check the real clock.
"""

import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.api.app import create_app
from autoworkflows.infra.clock import FakeClock
from autoworkflows.infra.db import build_engine
from autoworkflows.infra.settings import Settings
from autoworkflows.nodes.registry import NodeRegistry
from tests.harness.auth import AsWorkspace
from tests.harness.database import (
    ServerAddress,
    TestDatabase,
    clone_database,
    drop_database,
    make_test_database,
)
from tests.harness.email import RecordingEmailSender

pytestmark = pytest.mark.load

# Quotas raised above their defaults so that a load test is not refused by a quota. Each stays
# within the 10x ceiling in infra/settings.py.
LOAD_QUOTAS = {
    "aw_quota_runs_per_day": 2000,
    "aw_quota_steps_per_day": 20000,
    "aw_quota_workflows": 100,
}


@pytest_asyncio.fixture(loop_scope="function")
async def load_db(postgres_server: ServerAddress) -> AsyncIterator[TestDatabase]:
    """A fresh clone of the migrated template. Its FakeClock is never installed: the load tests
    build their own engines, so only the names and URLs of this object are used."""
    name = f"t_{uuid.uuid4().hex}"
    await clone_database(postgres_server, name)
    test_db = make_test_database(postgres_server, name, FakeClock())
    try:
        yield test_db
    finally:
        await test_db.dispose()
        await drop_database(postgres_server, name)


@pytest_asyncio.fixture(loop_scope="function")
async def load_owner(load_db: TestDatabase) -> AsyncIterator[AsyncEngine]:
    """The migration owner, real clock. Used for setup and for the measurements' reads."""
    engine = build_engine(load_db.owner_url)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture(loop_scope="function")
async def load_api(load_db: TestDatabase) -> AsyncIterator[AsyncEngine]:
    """The aw_api role (RLS enforced), real clock: the engine the app's request path uses."""
    engine = build_engine(load_db.api_url)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
def load_settings(load_db: TestDatabase, tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=load_db.owner_url,
        spa_dist_dir=tmp_path / "no-such-dist",
        **LOAD_QUOTAS,
    )


@pytest_asyncio.fixture(loop_scope="function")
async def load_app(
    load_settings: Settings,
    load_api: AsyncEngine,
    node_registry: NodeRegistry,
) -> FastAPI:
    return create_app(
        load_settings,
        load_api,
        email_sender=RecordingEmailSender(),
        node_registry=node_registry,
    )


@pytest_asyncio.fixture(loop_scope="function")
async def load_as_workspace(load_app: FastAPI) -> AsyncIterator[AsWorkspace]:
    helper = AsWorkspace(load_app)
    try:
        yield helper
    finally:
        await helper.aclose()
