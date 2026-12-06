"""The Jobs queue (ticket 31): system Jobs share the Queue with Steps. Workers drain Steps first."""

from typing import Any

from sqlalchemy import text

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"


def _chain() -> dict[str, Any]:
    return graph([node("a"), node("b")], [edge("e", "a", "b")])


async def _job_status(db: TestDatabase) -> str:
    async with db.owner_engine.connect() as conn:
        status: str = (
            await conn.execute(text("SELECT status FROM jobs WHERE kind = 'prune'"))
        ).scalar_one()
    return status


async def test_a_worker_drains_steps_before_it_claims_a_job(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "owner")
    workflow_id = await publish_workflow(client, _chain())
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}})
    assert response.status_code == 201, response.text
    run_id = response.json()["id"]
    assert await engine_harness.enqueue_scheduled_jobs() is True

    # Two Steps are queued, so the first two claims are Steps and the Job waits.
    assert await engine_harness.worker.run_once() is True
    assert await _job_status(db) == "queued"
    assert await engine_harness.worker.run_once() is True
    assert await _job_status(db) == "queued"
    run = (await client.get(f"{RUNS}/{run_id}")).json()
    assert run["status"] == "succeeded"

    # Nothing left but the Job: it is claimed and succeeds.
    assert await engine_harness.worker.run_once() is True
    assert await _job_status(db) == "succeeded"
    assert await engine_harness.worker.run_once() is False
