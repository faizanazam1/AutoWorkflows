"""Scheduler loop and Run timeouts (ticket 27, engine-design.md "Run timeouts").

A Run's deadline is set when it starts (or is admitted, if it was queued). Every worker runs a
scheduler loop that ends overdue Runs as `failed` with failure_reason `timeout`, in the cancel
transaction (end_run), and fires the Error workflow for a Root Run that timed out.

Everything goes through the HTTP API and the in-process engine. Time moves with db.advance_time.
"""

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from httpx import AsyncClient

from tests.faults.support import get_run, steps_by_key
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import PUBLIC_BASE_URL, EngineHarness
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
WORKSPACE = "/api/v1/workspace"
ONE_MINUTE_S = 60
WAIT_S = 5


async def _owner(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws = await workspace_factory.create()
    return await as_workspace(ws.id, "editor")


async def _start(client: AsyncClient, workflow_id: str) -> str:
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id


async def _set_run_timeout(client: AsyncClient, workflow_id: str, seconds: int) -> None:
    response = await client.patch(f"{WORKFLOWS}/{workflow_id}", json={"run_timeout_s": seconds})
    assert response.status_code == 200, response.text


async def _run_status_events(client: AsyncClient, run_id: str) -> list[tuple[str, Any]]:
    """(status, failure_reason) of every run_status event on the Run's timeline, in order."""
    events = (await client.get(f"{RUNS}/{run_id}/events", params={"limit": 100})).json()["items"]
    return [
        (event["data"]["status"], event["data"].get("failure_reason"))
        for event in events
        if event["kind"] == "run_status"
    ]


async def _set_error_workflow(owner: AsyncClient, workflow_id: str | None) -> None:
    response = await owner.patch(WORKSPACE, json={"settings": {"error_workflow_id": workflow_id}})
    assert response.status_code == 200, response.text


async def _published_error_workflow(owner: AsyncClient) -> str:
    """A succeeding Workflow, enabled, so it can receive Error runs."""
    workflow_id = await publish_workflow(
        owner, graph([node("alert", output="sent")]), name="Alerts"
    )
    response = await owner.post(f"{WORKFLOWS}/{workflow_id}/enable")
    assert response.status_code == 200, response.text
    return workflow_id


async def test_an_overdue_run_fails_with_timeout_and_its_steps_are_cancelled(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _owner(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(
        client, graph([node("a"), node("b")], [edge("e", "a", "b")])
    )
    await _set_run_timeout(client, workflow_id, ONE_MINUTE_S)
    run_id = await _start(client, workflow_id)

    db.advance_time(timedelta(seconds=ONE_MINUTE_S))
    assert await engine_harness.scheduler_tick() == 1

    run = await get_run(client, run_id)
    assert run["status"] == "failed"
    assert run["failure_reason"] == "timeout"
    assert run["finished_at"] is not None
    steps = await steps_by_key(client, run_id)
    assert steps["a"]["status"] == "cancelled"
    assert steps["b"]["status"] == "cancelled"
    assert await _run_status_events(client, run_id) == [("running", None), ("failed", "timeout")]
    # Nothing is left to run, and a later tick does not end the Run again.
    assert await engine_harness.run_until_idle() == 0
    assert await engine_harness.scheduler_tick() == 0
    assert (await get_run(client, run_id))["failure_reason"] == "timeout"


async def test_a_run_is_not_ended_before_its_deadline(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _owner(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(client, graph([node("a")]))
    await _set_run_timeout(client, workflow_id, ONE_MINUTE_S)
    run_id = await _start(client, workflow_id)

    db.advance_time(timedelta(seconds=ONE_MINUTE_S - 1))
    assert await engine_harness.scheduler_tick() == 0

    run = await get_run(client, run_id)
    assert run["status"] == "running"
    assert run["failure_reason"] is None
    assert (await steps_by_key(client, run_id))["a"]["status"] == "queued"

    db.advance_time(timedelta(seconds=1))
    assert await engine_harness.scheduler_tick() == 1
    assert (await get_run(client, run_id))["failure_reason"] == "timeout"


async def test_a_timed_out_run_admits_the_queued_runs_of_its_workflow(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _owner(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(client, graph([node("a")]), name="One at a time")
    patched = await client.patch(
        f"{WORKFLOWS}/{workflow_id}",
        json={"max_concurrent_runs": 1, "on_limit": "queue", "run_timeout_s": ONE_MINUTE_S},
    )
    assert patched.status_code == 200, patched.text
    first = await _start(client, workflow_id)
    second = await _start(client, workflow_id)
    assert (await get_run(client, second))["status"] == "queued"

    db.advance_time(timedelta(seconds=ONE_MINUTE_S))
    assert await engine_harness.scheduler_tick() == 1

    assert (await get_run(client, first))["failure_reason"] == "timeout"
    admitted = await get_run(client, second)
    assert admitted["status"] == "running"
    # The admitted Run's clock started at its admission, not at its creation: it is not overdue
    # the moment it starts.
    assert await engine_harness.scheduler_tick() == 0
    db.advance_time(timedelta(seconds=ONE_MINUTE_S - 1))
    assert await engine_harness.scheduler_tick() == 0
    assert (await get_run(client, second))["status"] == "running"
    db.advance_time(timedelta(seconds=1))
    assert await engine_harness.scheduler_tick() == 1
    assert (await get_run(client, second))["failure_reason"] == "timeout"


async def test_a_timed_out_root_run_fires_the_error_workflow(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)
    alerts_id = await _published_error_workflow(owner)
    await _set_error_workflow(owner, alerts_id)
    workflow_id = await publish_workflow(owner, graph([node("a")]), name="Slow")
    await _set_run_timeout(owner, workflow_id, ONE_MINUTE_S)
    run_id = await _start(owner, workflow_id)

    db.advance_time(timedelta(seconds=ONE_MINUTE_S))
    assert await engine_harness.scheduler_tick() == 1

    fired = (await owner.get(f"{WORKFLOWS}/{alerts_id}/runs")).json()["items"]
    assert len(fired) == 1
    assert fired[0]["trigger_kind"] == "error_workflow"
    payload = fired[0]["trigger_payload"]
    assert payload["run_id"] == run_id
    assert payload["failure_reason"] == "timeout"
    assert payload["failed_steps"] == []
    assert payload["run_url"] == f"{PUBLIC_BASE_URL}/runs/{run_id}"


async def test_two_concurrent_scheduler_loops_end_each_overdue_run_exactly_once(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _owner(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(client, graph([node("a")]))
    await _set_run_timeout(client, workflow_id, ONE_MINUTE_S)
    run_ids = [await _start(client, workflow_id) for _ in range(3)]

    db.advance_time(timedelta(seconds=ONE_MINUTE_S))
    other = engine_harness.new_worker("other-scheduler")
    ticks = await asyncio.gather(engine_harness.scheduler_tick(), other.scheduler_tick())

    assert sum(ticks) == len(run_ids)
    for run_id in run_ids:
        assert (await get_run(client, run_id))["failure_reason"] == "timeout"
        failed_events = [
            event for event in await _run_status_events(client, run_id) if event[0] == "failed"
        ]
        assert failed_events == [("failed", "timeout")]


async def test_a_worker_process_ends_overdue_runs_from_its_own_scheduler_loop(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """No tick is called here: the worker's run_forever runs the scheduler loop itself."""
    client = await _owner(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(client, graph([node("a")]))
    await _set_run_timeout(client, workflow_id, ONE_MINUTE_S)
    run_id = await _start(client, workflow_id)

    worker = engine_harness.new_worker("forever")
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run_forever(stop))
    try:
        await asyncio.wait_for(worker.listening.wait(), WAIT_S)
        db.advance_time(timedelta(seconds=ONE_MINUTE_S))
        await asyncio.wait_for(_wait_for_failure(client, run_id), WAIT_S)
    finally:
        stop.set()
        await asyncio.wait_for(task, WAIT_S)

    assert (await get_run(client, run_id))["failure_reason"] == "timeout"


async def _wait_for_failure(client: AsyncClient, run_id: str) -> None:
    """Return once the Run has failed, polling the API every 50 ms (as test_worker_wakeup does)."""
    while True:
        if (await get_run(client, run_id))["status"] == "failed":
            return
        await asyncio.sleep(0.05)


@pytest.mark.parametrize("seconds", [0, 604801])
async def test_run_timeout_outside_one_second_to_seven_days_is_refused(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    seconds: int,
) -> None:
    client = await _owner(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(client, graph([node("a")]))

    response = await client.patch(f"{WORKFLOWS}/{workflow_id}", json={"run_timeout_s": seconds})

    assert response.status_code == 422, response.text
    current = (await client.get(f"{WORKFLOWS}/{workflow_id}")).json()
    assert current["run_timeout_s"] == 86400


@pytest.mark.parametrize("seconds", [1, 604800])
async def test_run_timeout_at_either_limit_is_accepted(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    seconds: int,
) -> None:
    client = await _owner(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(client, graph([node("a")]))

    await _set_run_timeout(client, workflow_id, seconds)

    assert (await client.get(f"{WORKFLOWS}/{workflow_id}")).json()["run_timeout_s"] == seconds
