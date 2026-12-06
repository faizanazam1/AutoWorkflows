"""Seam B: a Delay survives the worker that suspended it (ticket 48).

A worker subprocess claims the Delay, suspends it and drains the queue, which is empty, so it
exits. The Step then sits in `waiting` with no process holding it. The test moves the database
clock past the wake time, and a worker in this process resumes the Step and completes the Run.
"""

from datetime import timedelta

import pytest
from httpx import AsyncClient

from tests.faults.support import attempt_outcomes, get_run, run_worker_process, steps_by_key
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import edge, graph, node, publish_workflow

pytestmark = pytest.mark.faults

WAIT_S = 3600


async def test_a_delay_suspended_by_a_worker_that_exited_is_resumed_by_another(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client: AsyncClient = await as_workspace(ws.id, "editor")
    draft = graph(
        [node("wait", "delay", duration_s=WAIT_S), node("after", output="done")],
        [edge("e", "wait", "after")],
    )
    workflow_id = await publish_workflow(client, draft)
    response = await client.post(f"/api/v1/workflows/{workflow_id}/runs", json={})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]

    code = await run_worker_process(db, worker_id="first", failpoints=None)
    assert code == 0
    run = await get_run(client, run_id)
    assert run["status"] == "running"
    steps = await steps_by_key(client, run_id)
    assert steps["wait"]["status"] == "waiting"
    assert steps["after"]["status"] == "pending"

    # Nothing is due, so no worker holds the Run while it waits.
    db.advance_time(timedelta(seconds=WAIT_S))
    await engine_harness.run_until_idle()

    run = await get_run(client, run_id)
    assert run["status"] == "succeeded"
    steps = await steps_by_key(client, run_id)
    assert steps["wait"]["output"] == {"waited_s": WAIT_S}
    assert steps["after"]["status"] == "succeeded"
    assert await attempt_outcomes(client, run_id, steps["wait"]["id"]) == [
        "suspended",
        "succeeded",
    ]
