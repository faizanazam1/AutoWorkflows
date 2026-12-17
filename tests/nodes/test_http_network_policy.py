"""The HTTP Node's network policy, through Workflow Runs (spec "Outbound integrations").

By default a Workflow may call `localhost`, private addresses and any port, so it can automate the
user's own services. The `http_strict_network` setting turns the strict policy on: ports 80 and 443
only, no private addresses. Each test builds a Worker from the settings alone (no test policy), so
what runs is the policy the setting selects.
"""

from typing import Any

import pytest_asyncio
from httpx import AsyncClient

from autoworkflows.engine.worker import Worker
from autoworkflows.infra.crypto import Keyring
from autoworkflows.infra.expressions import Expressions
from autoworkflows.infra.settings import DEV_SECRET_KEYS, Settings
from autoworkflows.nodes.registry import NodeRegistry
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import PUBLIC_BASE_URL
from tests.harness.http_server import Reply, ScriptedHttpServer
from tests.harness.workflows import graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"


@pytest_asyncio.fixture(loop_scope="function")
async def client(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws = await workspace_factory.create()
    return await as_workspace(ws.id, "owner")


async def _call(
    db: TestDatabase,
    client: AsyncClient,
    registry: NodeRegistry,
    expressions: Expressions,
    settings: Settings,
    url: str,
) -> dict[str, Any]:
    """Run a one-node HTTP Workflow on a Worker built from `settings`, and return its Step."""
    spec = node("call", "http", method="GET", url=url, timeout_s=5)
    spec["retry"] = {"max_attempts": 1, "base_delay_s": 1, "max_delay_s": 1}
    workflow_id = await publish_workflow(client, graph([spec]))
    started = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={})
    assert started.status_code == 201, started.text
    worker = Worker(
        db.engine_engine,
        db.api_engine,
        registry,
        expressions,
        Keyring.parse(DEV_SECRET_KEYS),
        worker_id="network-policy",
        public_base_url=PUBLIC_BASE_URL,
        settings=settings,
    )
    try:
        while await worker.run_once():
            pass
    finally:
        await worker.aclose()
    steps = (await client.get(f"{RUNS}/{started.json()['id']}/steps")).json()["items"]
    step: dict[str, Any] = steps[0]
    return step


async def test_by_default_a_workflow_can_call_localhost_on_any_port(
    db: TestDatabase,
    client: AsyncClient,
    node_registry: NodeRegistry,
    expressions: Expressions,
    settings: Settings,
    scripted_http: ScriptedHttpServer,
) -> None:
    scripted_http.script("/local", Reply.json({"hello": "local"}))
    assert scripted_http.port not in (80, 443)

    by_ip = await _call(
        db,
        client,
        node_registry,
        expressions,
        settings,
        f"http://127.0.0.1:{scripted_http.port}/local",
    )
    by_name = await _call(
        db,
        client,
        node_registry,
        expressions,
        settings,
        f"http://localhost:{scripted_http.port}/local",
    )

    for step in (by_ip, by_name):
        assert step["status"] == "succeeded", step
        assert step["output"]["body"] == {"hello": "local"}
    assert len(scripted_http.requests("/local")) == 2


async def test_with_the_strict_setting_localhost_and_other_ports_are_refused(
    db: TestDatabase,
    client: AsyncClient,
    node_registry: NodeRegistry,
    expressions: Expressions,
    settings: Settings,
    scripted_http: ScriptedHttpServer,
) -> None:
    settings.http_strict_network = True
    scripted_http.script("/local", Reply.json({"hello": "local"}))

    step = await _call(
        db,
        client,
        node_registry,
        expressions,
        settings,
        f"http://127.0.0.1:{scripted_http.port}/local",
    )

    assert step["status"] == "failed"
    assert step["error"]["error_class"] == "ssrf_blocked"
    assert scripted_http.requests("/local") == []


async def test_with_the_strict_setting_a_private_address_on_a_standard_port_is_refused(
    db: TestDatabase,
    client: AsyncClient,
    node_registry: NodeRegistry,
    expressions: Expressions,
    settings: Settings,
) -> None:
    settings.http_strict_network = True

    step = await _call(db, client, node_registry, expressions, settings, "http://10.1.2.3/")

    assert step["status"] == "failed"
    assert step["error"]["error_class"] == "ssrf_blocked"
