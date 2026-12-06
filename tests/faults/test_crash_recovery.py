"""Seam B: a worker SIGKILLed at a failpoint loses nothing and commits nothing twice.

Each test starts a real worker subprocess that runs a three-Step chain and kills itself at one
named failpoint (FAILPOINTS=name=kill). The test then moves the database clock past the dead
worker's lease and drains the queue with a healthy worker in this process. Every Step must
succeed exactly once, and the Run must finalize.

The expected Attempt history depends on where the crash happened. A crash after the claim but
before an Attempt began leaves no Attempt behind, so the recovered Step runs as its first Attempt.
A crash once an Attempt began leaves that Attempt open, and the recovery closes it as
`lease_expired` before the Step runs again.
"""

import signal
from datetime import timedelta

import pytest
from httpx import AsyncClient

from autoworkflows.engine.queue import LEASE_S
from tests.faults.support import (
    attempt_outcomes,
    get_run,
    run_worker_process,
    settle_after_kill,
    steps_by_key,
    succeeded_events,
)
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import edge, graph, node, publish_workflow

pytestmark = pytest.mark.faults

# "a" sleeps briefly, so a subprocess heartbeat (every 10 ms there) renews its lease mid-Step.
CHAIN = graph(
    [node("a", output=1, sleep_s=0.3), node("b", output=2), node("c", output=3)],
    [edge("ab", "a", "b"), edge("bc", "b", "c")],
)

# failpoint -> the Attempt outcomes the crashed Step ends with, before the succeeded Attempt.
CRASHES: dict[str, list[str]] = {
    "after_claim": [],
    "after_begin_attempt": ["lease_expired"],
    "after_executor_before_commit": ["lease_expired"],
    "mid_completion_tx": ["lease_expired"],
    "before_heartbeat": ["lease_expired"],
}


@pytest.mark.parametrize("failpoint", list(CRASHES))
async def test_a_worker_killed_at_a_failpoint_leaves_each_step_committed_exactly_once(
    failpoint: str,
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client: AsyncClient = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(client, CHAIN)
    response = await client.post(f"/api/v1/workflows/{workflow_id}/runs", json={})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]

    code = await run_worker_process(db, worker_id="doomed", failpoints=f"{failpoint}=kill")
    assert code == -signal.SIGKILL, f"the failpoint {failpoint} did not kill the worker"
    await settle_after_kill(db)
    assert (await get_run(client, run_id))["status"] == "running"

    # Past the dead worker's lease, so the claim recovers the Step it was holding.
    db.advance_time(timedelta(seconds=LEASE_S + 1))
    await engine_harness.run_until_idle()

    run = await get_run(client, run_id)
    assert run["status"] == "succeeded"
    steps = await steps_by_key(client, run_id)
    assert {key: step["status"] for key, step in steps.items()} == {
        "a": "succeeded",
        "b": "succeeded",
        "c": "succeeded",
    }
    assert await succeeded_events(client, run_id) == {"a": 1, "b": 1, "c": 1}
    crashed = await attempt_outcomes(client, run_id, steps["a"]["id"])
    assert crashed == [*CRASHES[failpoint], "succeeded"]
    for key in ("b", "c"):
        assert await attempt_outcomes(client, run_id, steps[key]["id"]) == ["succeeded"]


async def test_a_recovered_step_reruns_under_the_retry_budget_and_fails_when_it_is_spent(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """Crashes after an Attempt began: with max_attempts 1 the lapsed lease spends the only
    Attempt, so the Step fails as lease_expired and the Run finalizes as failed."""
    ws = await workspace_factory.create()
    client: AsyncClient = await as_workspace(ws.id, "editor")
    spec = node("a", output=1)
    spec["retry"] = {"max_attempts": 1, "base_delay_s": 2, "max_delay_s": 5}
    workflow_id = await publish_workflow(client, graph([spec]))
    response = await client.post(f"/api/v1/workflows/{workflow_id}/runs", json={})
    run_id: str = response.json()["id"]

    code = await run_worker_process(db, worker_id="doomed", failpoints="after_begin_attempt=kill")
    assert code == -signal.SIGKILL
    await settle_after_kill(db)

    db.advance_time(timedelta(seconds=LEASE_S + 1))
    await engine_harness.run_until_idle()

    run = await get_run(client, run_id)
    assert run["status"] == "failed"
    assert run["failure_reason"] == "step_failed"
    step = (await steps_by_key(client, run_id))["a"]
    assert step["status"] == "failed"
    assert step["error"]["error_class"] == "lease_expired"
    assert await attempt_outcomes(client, run_id, step["id"]) == ["lease_expired"]
