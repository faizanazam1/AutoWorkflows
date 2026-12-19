"""Shared fixtures for seam A: one Postgres 17 container, a migrated template, a clone per test."""

import asyncio
import os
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
from autoworkflows.engine.email import EmailService
from autoworkflows.infra.clock import FakeClock
from autoworkflows.infra.crypto import Keyring
from autoworkflows.infra.email import BrevoEmailSender
from autoworkflows.infra.expressions import Expressions
from autoworkflows.infra.http import GuardedHttpClient, SsrfPolicy
from autoworkflows.infra.settings import DEV_SECRET_KEYS, Settings
from autoworkflows.nodes.ai import AiNode
from autoworkflows.nodes.approval import ApprovalNode
from autoworkflows.nodes.condition import ConditionNode
from autoworkflows.nodes.delay import DelayNode
from autoworkflows.nodes.discord import DiscordNode
from autoworkflows.nodes.email import EmailNode
from autoworkflows.nodes.google_sheets import GoogleSheetsNode
from autoworkflows.nodes.http import HttpNode
from autoworkflows.nodes.loop import LoopNode
from autoworkflows.nodes.registry import NodeRegistry
from autoworkflows.nodes.slack import SlackNode
from autoworkflows.nodes.subworkflow import SubworkflowNode
from autoworkflows.nodes.telegram import TelegramNode
from autoworkflows.nodes.transform import TransformNode
from autoworkflows.nodes.wait import WaitNode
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
from tests.harness.email import RecordingEmailSender
from tests.harness.engine import EngineHarness
from tests.harness.http_server import FakeResolver, ScriptedHttpServer, scripted_policy
from tests.harness.nodes import EchoNode, HookNode, LoggerNode, RateLimitedNode, ScriptedNode

# Settings has no SECRET_KEYS default (production must set it); every test uses the dev keyring.
os.environ.setdefault("SECRET_KEYS", DEV_SECRET_KEYS)

REPO_ROOT = Path(__file__).resolve().parent.parent


def alembic_config(url: str) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


async def _unmark_and_drop_template(server: ServerAddress) -> None:
    """Drop a template left over from an earlier run on an external server."""
    conn = await server.connect("postgres")
    try:
        exists = await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", TEMPLATE_DB)
        if exists:
            await conn.execute(f'ALTER DATABASE "{TEMPLATE_DB}" WITH IS_TEMPLATE false')
    finally:
        await conn.close()
    await drop_database(server, TEMPLATE_DB)


@pytest.fixture(scope="session")
def postgres_server() -> Iterator[ServerAddress]:
    """One Postgres 17 container, with aw_template migrated to head.

    `AW_TEST_PG=host:port:user:password` points the tests at an existing superuser-accessible
    server instead (for machines without Docker). Each test run recreates the template.
    """
    external = os.environ.get("AW_TEST_PG")
    if external:
        host, port, user, password = external.split(":", 3)
        server = ServerAddress(host=host, port=int(port), user=user, password=password)
        asyncio.run(_unmark_and_drop_template(server))
        asyncio.run(create_template(server))
        command.upgrade(alembic_config(server.url(TEMPLATE_DB)), "head")
        asyncio.run(mark_template(server))
        yield server
        return
    with PostgresContainer("public.ecr.aws/docker/library/postgres:17") as pg:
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


@pytest.fixture
def email_outbox() -> RecordingEmailSender:
    """Every email the app sends in this test, in order. Tests assert on `.sent`."""
    return RecordingEmailSender()


@pytest_asyncio.fixture(loop_scope="function")
async def app_client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """A client for the app's own local Workspace. Sends the CSRF header (X-Requested-With)."""
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://localhost",
        headers={"X-Requested-With": "test"},
    ) as client:
        yield client


@pytest.fixture
def node_registry() -> NodeRegistry:
    """A fresh Node registry holding the test-only Node types and the built-in Transform.
    The production registry is never used in tests."""
    registry = NodeRegistry()
    registry.register(ScriptedNode)
    registry.register(EchoNode)
    registry.register(LoggerNode)
    registry.register(TransformNode)
    registry.register(HttpNode)
    registry.register(ConditionNode)
    registry.register(EmailNode)
    registry.register(DiscordNode)
    registry.register(SlackNode)
    registry.register(TelegramNode)
    registry.register(GoogleSheetsNode)
    registry.register(DelayNode)
    registry.register(WaitNode)
    registry.register(ApprovalNode)
    registry.register(SubworkflowNode)
    registry.register(LoopNode)
    registry.register(AiNode)
    registry.register(RateLimitedNode)
    registry.register(HookNode)
    return registry


@pytest.fixture
def keyring() -> Keyring:
    """The development keyring the app and the engine use by default (settings.secret_keys)."""
    return Keyring.parse(DEV_SECRET_KEYS)


@pytest.fixture
def expressions() -> Iterator[Expressions]:
    """A JSONata pool for the worker, closed after the test."""
    pool = Expressions()
    try:
        yield pool
    finally:
        pool.close()


@pytest_asyncio.fixture(loop_scope="function")
async def scripted_http() -> AsyncIterator[ScriptedHttpServer]:
    """A scripted external HTTP server on 127.0.0.1. Only the test SSRF policy reaches it."""
    server = ScriptedHttpServer()
    await server.start()
    try:
        yield server
    finally:
        await server.aclose()


@pytest.fixture
def fake_dns() -> FakeResolver:
    """Replaces DNS for the test policy. Records every name the guard resolves."""
    return FakeResolver()


@pytest.fixture
def harness_policy(scripted_http: ScriptedHttpServer, fake_dns: FakeResolver) -> SsrfPolicy:
    """The outbound policy of `engine_harness`'s workers. A module may override it (the Email
    Node tests run under the default policy, since their mail catcher is on loopback)."""
    return scripted_policy(scripted_http, fake_dns)


@pytest_asyncio.fixture(loop_scope="function")
async def engine_harness(
    db: TestDatabase,
    node_registry: NodeRegistry,
    expressions: Expressions,
    scripted_http: ScriptedHttpServer,
    harness_policy: SsrfPolicy,
    keyring: Keyring,
    settings: Settings,
) -> AsyncIterator[EngineHarness]:
    """Drains the queue in-process with the same claim, execute and complete code as the worker.
    Its workers use the test SSRF policy, so the scripted server is reachable and nothing else.
    Email goes through the real Brevo backend, pointed at the scripted server."""
    policy = harness_policy
    provider_client = GuardedHttpClient(policy)
    email = EmailService(
        sender=BrevoEmailSender(
            provider_client,
            api_key="test-key",
            base_url=scripted_http.url(""),
            sender_email="noreply@example.test",
            sender_name="AutoWorkflows",
        ),
        from_address="noreply@example.test",
        client=provider_client,
    )
    harness = EngineHarness(
        db,
        node_registry,
        expressions,
        policy,
        keyring,
        email=email,
        settings=settings,
    )
    try:
        yield harness
    finally:
        await harness.aclose()
        await provider_client.aclose()


@pytest.fixture
def app(
    settings: Settings,
    db: TestDatabase,
    email_outbox: RecordingEmailSender,
    node_registry: NodeRegistry,
) -> FastAPI:
    """The FastAPI app under test, for tests that need dependency overrides."""
    return create_app(
        settings,
        db.api_engine,
        email_sender=email_outbox,
        node_registry=node_registry,
    )


@pytest_asyncio.fixture(loop_scope="function")
async def workspace_factory(db: TestDatabase) -> AsyncIterator[WorkspaceFactory]:
    """Creates extra Workspaces directly in the database, as the owner role."""
    yield WorkspaceFactory(db)


@pytest_asyncio.fixture(loop_scope="function")
async def as_workspace(app: FastAPI) -> AsyncIterator[AsWorkspace]:
    """Builds clients that act as the local owner of a given Workspace, via a dependency override.

    Use this when a test needs a Workspace other than the app's own local one (tenant isolation,
    or a test that wants a Workspace with its own settings). `app_client` uses the real local one.
    """
    helper = AsWorkspace(app)
    try:
        yield helper
    finally:
        await helper.aclose()
