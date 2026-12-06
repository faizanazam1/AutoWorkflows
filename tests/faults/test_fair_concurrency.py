"""Four workers claim from three Workspaces at once (ticket 41). Each Step is claimed and completed
exactly once, every Run succeeds, and the running-slot counters return to zero.

The claim takes slots with a Workspace row update that re-checks the cap under the row lock, so
concurrent claims of one Workspace must never take it past its cap. Each Workspace here is drained
by all four workers together, which is the contention that check exists for.
"""

import asyncio

import pytest
from sqlalchemy import text

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness, drain
from tests.harness.nodes import EchoNode
from tests.harness.workflows import edge, graph, node, publish_workflow

pytestmark = pytest.mark.faults

WORKERS = 4
WORKSPACES = 3
RUNS = 15

CHAIN = graph(
    [node("a", EchoNode.type), node("b", EchoNode.type)],
    [edge("e", "a", "b")],
)


async def test_four_workers_over_three_workspaces_claim_each_step_once(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    tenants = []
    for number in range(WORKSPACES):
        ws = await workspace_factory.create(name=f"Tenant {number}")
        client = await as_workspace(ws.id, "editor")
        workflow_id = await publish_workflow(client, CHAIN, name=f"Chain {number}")
        for _ in range(RUNS):
            response = await client.post(f"/api/v1/workflows/{workflow_id}/runs", json={})
            assert response.status_code == 201, response.text
        tenants.append((ws.id, workflow_id))

    workers = [engine_harness.new_worker(f"w{number}") for number in range(WORKERS)]
    processed = await asyncio.gather(*(drain(worker) for worker in workers))

    assert sum(processed) == WORKSPACES * RUNS * 2
    async with db.owner_engine.connect() as conn:
        attempts = (
            await conn.execute(
                text(
                    """
                    SELECT s.node_key, count(a.id) AS attempts,
                           count(a.id) FILTER (WHERE a.outcome = 'succeeded') AS succeeded
                    FROM step_runs s
                    JOIN step_attempts a ON a.step_id = s.id
                    GROUP BY s.node_key
                    """
                )
            )
        ).all()
        statuses = (
            await conn.execute(text("SELECT status, count(*) FROM runs GROUP BY status"))
        ).all()
        counters = (
            await conn.execute(
                text(
                    """
                    SELECT w.running_steps,
                           (SELECT count(*) FROM step_runs s
                            WHERE s.workspace_id = w.id AND s.status = 'running') AS running
                    FROM workspaces w
                    WHERE w.id = ANY(:ids)
                    """
                ),
                {"ids": [ws_id for ws_id, _ in tenants]},
            )
        ).all()

    assert [(status, count) for status, count in statuses] == [("succeeded", WORKSPACES * RUNS)]
    for key, count, succeeded in attempts:
        assert (count, succeeded) == (WORKSPACES * RUNS, WORKSPACES * RUNS), key
    assert all(counter == 0 and running == 0 for counter, running in counters)
