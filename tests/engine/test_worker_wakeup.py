"""NOTIFY wake-up: a running worker picks up a new Run well before its 5 s fallback poll.

This is the one test that waits in real time. The worker is a real `Worker.run_forever` task on
the aw_engine engine. The test waits for it to LISTEN, starts the Run, and polls the API.
"""

import asyncio
import time

from httpx import AsyncClient

from autoworkflows.engine.worker import Worker
from autoworkflows.infra.crypto import Keyring
from autoworkflows.infra.expressions import Expressions
from autoworkflows.infra.settings import DEV_SECRET_KEYS
from autoworkflows.nodes.registry import NodeRegistry
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import DEFAULT_QUOTAS, PUBLIC_BASE_URL
from tests.harness.workflows import edge, graph, node, publish_workflow


async def test_a_new_run_wakes_a_listening_worker_well_before_the_fallback_poll(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    node_registry: NodeRegistry,
    expressions: Expressions,
) -> None:
    ws = await workspace_factory.create()
    client: AsyncClient = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(
        client,
        graph([node("a", output=1), node("b", output=2)], [edge("e", "a", "b")]),
    )

    worker = Worker(
        db.engine_engine,
        db.api_engine,
        node_registry,
        expressions,
        Keyring.parse(DEV_SECRET_KEYS),
        worker_id="wakeup",
        quotas=DEFAULT_QUOTAS,
        public_base_url=PUBLIC_BASE_URL,
    )
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run_forever(stop))
    try:
        await asyncio.wait_for(worker.listening.wait(), 5)

        started = time.monotonic()
        response = await client.post(f"/api/v1/workflows/{workflow_id}/runs", json={})
        assert response.status_code == 201, response.text
        run_id = response.json()["id"]

        await asyncio.wait_for(_wait_for_terminal(client, run_id), 5)
        elapsed = time.monotonic() - started
        run = (await client.get(f"/api/v1/runs/{run_id}")).json()
    finally:
        stop.set()
        await asyncio.wait_for(task, 5)

    assert run["status"] == "succeeded"
    assert elapsed < 2, f"the Run took {elapsed:.2f}s; the NOTIFY did not wake the worker"


async def _wait_for_terminal(client: AsyncClient, run_id: str) -> None:
    """Return once the Run is terminal, polling the API every 50 ms."""
    while True:
        run = (await client.get(f"/api/v1/runs/{run_id}")).json()
        if run["status"] in ("succeeded", "failed", "cancelled"):
            return
        await asyncio.sleep(0.05)
