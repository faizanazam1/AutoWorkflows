"""Seam B: a SIGTERMed worker stops claiming and abandons what outlives its grace (ticket 25).

The worker is a real subprocess running Worker.run_forever (`AW_MODE=forever`). Its one Step
sleeps for longer than the grace period. The test sends SIGTERM once the Step is running. The
process must exit within the grace period plus a margin, and the Step must not be committed.
Once the dead worker's lease lapses, a healthy worker in this process recovers the Step, and it
commits exactly once.
"""

import asyncio
import signal
from datetime import timedelta

import pytest
from httpx import AsyncClient

from autoworkflows.engine.queue import LEASE_S
from tests.faults.support import (
    attempt_outcomes,
    get_run,
    spawn_worker_process,
    steps_by_key,
    succeeded_events,
)
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import graph, node, publish_workflow

pytestmark = pytest.mark.faults

GRACE_S = 0.5
# The Step sleeps well past the grace, so it is still running when the grace expires.
SLOW_STEP_S = 2.0
EXIT_MARGIN_S = 5.0
RUNNING_TIMEOUT_S = 30
POLL_S = 0.02

SLOW = graph([node("a", output=1, sleep_s=SLOW_STEP_S)])


async def _wait_until_running(client: AsyncClient, run_id: str) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + RUNNING_TIMEOUT_S
    while (await steps_by_key(client, run_id))["a"]["status"] != "running":
        if loop.time() > deadline:
            raise AssertionError("the worker never claimed the Step")
        await asyncio.sleep(POLL_S)


async def test_sigterm_abandons_a_step_past_the_grace_and_another_worker_recovers_it(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client: AsyncClient = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(client, SLOW)
    response = await client.post(f"/api/v1/workflows/{workflow_id}/runs", json={})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]

    process = await spawn_worker_process(
        db,
        worker_id="draining",
        extra_env={"AW_MODE": "forever", "SHUTDOWN_GRACE_S": str(GRACE_S)},
    )
    try:
        await _wait_until_running(client, run_id)
        process.send_signal(signal.SIGTERM)
        code = await asyncio.wait_for(process.wait(), GRACE_S + EXIT_MARGIN_S)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()

    assert code == 0, "a SIGTERMed worker exits cleanly after its grace period"
    # Abandoned, not committed: the Step is still running under the dead worker's lease.
    assert (await get_run(client, run_id))["status"] == "running"
    steps = await steps_by_key(client, run_id)
    assert steps["a"]["status"] == "running"
    assert await succeeded_events(client, run_id) == {}

    # Past the abandoned lease, so the claim recovers the Step.
    db.advance_time(timedelta(seconds=LEASE_S + 1))
    await engine_harness.run_until_idle()

    run = await get_run(client, run_id)
    assert run["status"] == "succeeded"
    step = (await steps_by_key(client, run_id))["a"]
    assert step["status"] == "succeeded"
    assert await attempt_outcomes(client, run_id, step["id"]) == ["lease_expired", "succeeded"]
    assert await succeeded_events(client, run_id) == {"a": 1}
