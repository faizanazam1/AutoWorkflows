"""Cancellation (ticket 26, spec "Cancellation, Replay and Re-run").

`POST /runs/{id}/cancel` ends a Run at once, in one transaction under the Run lock: the Run and
every non-terminal Step become `cancelled`, and a running Step loses its lease. A worker that is
executing that Step sees the lease revoked at its next heartbeat and cancels its executor. A late
completion from that executor changes nothing.

Everything goes through the HTTP API and the in-process engine. Only the lease column is read
from the database, because the API does not expose it (the same read test_leases.py makes).
"""

import asyncio
import logging
from typing import Any

from httpx import AsyncClient
from sqlalchemy import text

from autoworkflows.nodes.sdk import Complete, NodeResult, StepContext
from tests.faults.support import (
    attempt_outcomes,
    get_run,
    steps_by_key,
    succeeded_events,
)
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness, drain
from tests.harness.nodes import HookNode
from tests.harness.workflows import edge, graph, node, publish_workflow

RUNS = "/api/v1/runs"
WORKFLOWS = "/api/v1/workflows"
AUDIT = "/api/v1/audit-log"
WAIT_S = 5


def hook_node(key: str) -> dict[str, Any]:
    return node(key, HookNode.type)


async def _owner(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws = await workspace_factory.create()
    return await as_workspace(ws.id, "editor")


async def _start(client: AsyncClient, workflow_id: str) -> str:
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id


async def _cancel(client: AsyncClient, run_id: str) -> Any:
    return await client.post(f"{RUNS}/{run_id}/cancel")


async def _lease_id(db: TestDatabase, step_id: str) -> Any:
    async with db.owner_engine.connect() as conn:
        return (
            await conn.execute(
                text("SELECT lease_id FROM step_runs WHERE id = :id"), {"id": step_id}
            )
        ).scalar_one()


def _install(hook: Any) -> None:
    HookNode.hook = hook


async def _audit_actions(owner: AsyncClient, run_id: str) -> list[str]:
    """The audit log is owner-only, so a test reads it through an owner's client."""
    response = await owner.get(AUDIT)
    assert response.status_code == 200, response.text
    return [item["action"] for item in response.json()["items"] if item["target_id"] == run_id]


async def test_cancelling_a_running_run_ends_it_and_its_steps_at_once(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _owner(workspace_factory, as_workspace)
    # a is a root Step, b waits on it. Nothing runs before the cancel.
    workflow_id = await publish_workflow(
        client, graph([node("a"), node("b")], [edge("e", "a", "b")])
    )
    run_id = await _start(client, workflow_id)

    response = await _cancel(client, run_id)

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "cancelled"
    run = await get_run(client, run_id)
    assert run["status"] == "cancelled"
    assert run["failure_reason"] is None
    assert run["finished_at"] is not None
    assert run["pending_steps"] == 0
    steps = await steps_by_key(client, run_id)
    assert steps["a"]["status"] == "cancelled"
    assert steps["b"]["status"] == "cancelled"
    assert steps["a"]["finished_at"] is not None
    assert await _lease_id(db, steps["a"]["id"]) is None

    # Nothing is claimable any more, and the cancelled Steps stay cancelled.
    assert await engine_harness.run_until_idle() == 0
    assert (await get_run(client, run_id))["status"] == "cancelled"
    assert (await steps_by_key(client, run_id))["a"]["status"] == "cancelled"


async def test_cancelling_writes_the_timeline_and_an_audit_entry(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)
    workflow_id = await publish_workflow(client, graph([node("a")]))
    run_id = await _start(client, workflow_id)

    await _cancel(client, run_id)

    events = (await client.get(f"{RUNS}/{run_id}/events", params={"limit": 100})).json()["items"]
    statuses = [
        (event["kind"], event["data"].get("status"))
        for event in events
        if event["kind"] in ("run_status", "step_status")
    ]
    assert ("step_status", "cancelled") in statuses
    assert statuses[-1] == ("run_status", "cancelled")
    assert "run.cancelled" in await _audit_actions(owner, run_id)


async def test_cancelling_a_queued_run_cancels_it_and_admits_the_next_queued_run(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _owner(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(client, graph([node("a")]), name="One at a time")
    patched = await client.patch(
        f"{WORKFLOWS}/{workflow_id}", json={"max_concurrent_runs": 1, "on_limit": "queue"}
    )
    assert patched.status_code == 200, patched.text
    first = await _start(client, workflow_id)
    second = await _start(client, workflow_id)
    third = await _start(client, workflow_id)
    assert (await get_run(client, second))["status"] == "queued"

    # A queued Run has no Steps: cancelling it takes no slot, so nothing is admitted.
    assert (await _cancel(client, second)).status_code == 200
    run = await get_run(client, second)
    assert run["status"] == "cancelled"
    assert run["started_at"] is None
    assert (await get_run(client, third))["status"] == "queued"

    # Cancelling the running Run frees its slot, and the oldest queued Run left takes it.
    assert (await _cancel(client, first)).status_code == 200
    assert (await get_run(client, first))["status"] == "cancelled"
    assert (await get_run(client, third))["status"] == "running"


async def test_cancelling_a_finished_run_is_refused_and_a_repeat_cancel_is_idempotent(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)
    workflow_id = await publish_workflow(client, graph([node("a")]))
    succeeded_run = await _start(client, workflow_id)
    await engine_harness.run_until_idle()
    assert (await get_run(client, succeeded_run))["status"] == "succeeded"

    refused = await _cancel(client, succeeded_run)

    assert refused.status_code == 409
    assert refused.json()["code"] == "run_finished"
    assert (await get_run(client, succeeded_run))["status"] == "succeeded"

    cancelled_run = await _start(client, workflow_id)
    assert (await _cancel(client, cancelled_run)).status_code == 200
    repeat = await _cancel(client, cancelled_run)

    assert repeat.status_code == 200
    assert repeat.json()["status"] == "cancelled"
    assert (await _audit_actions(owner, cancelled_run)).count("run.cancelled") == 1


async def test_cancelling_an_unknown_run_is_not_found(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    client = await _owner(workspace_factory, as_workspace)

    response = await _cancel(client, "0190a5d0-0000-7000-8000-000000000000")

    assert response.status_code == 404


async def test_a_late_completion_after_cancel_changes_nothing(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """The executor is still running when the Run is cancelled. It then returns a success. The
    completion is fenced on the lease the cancel cleared, so nothing about the Run changes."""
    client = await _owner(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(client, graph([hook_node("a")]))
    run_id = await _start(client, workflow_id)
    started = asyncio.Event()
    release = asyncio.Event()

    async def hook(ctx: StepContext) -> NodeResult:
        started.set()
        await release.wait()
        return Complete(output={"who": "late"})

    _install(hook)
    worker = asyncio.create_task(drain(engine_harness.worker))
    try:
        await asyncio.wait_for(started.wait(), WAIT_S)
        assert (await _cancel(client, run_id)).status_code == 200
        release.set()
        await asyncio.wait_for(worker, WAIT_S)
    finally:
        HookNode.hook = None

    run = await get_run(client, run_id)
    assert run["status"] == "cancelled"
    assert run["pending_steps"] == 0
    step = (await steps_by_key(client, run_id))["a"]
    assert step["status"] == "cancelled"
    assert step["output"] is None
    assert await attempt_outcomes(client, run_id, step["id"]) == ["cancelled"]
    assert await succeeded_events(client, run_id) == {}


async def test_a_worker_cancels_its_executor_when_the_cancel_revokes_its_lease(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    caplog: Any,
) -> None:
    """The executor waits for ever. The Run is cancelled while it waits. The next heartbeat finds
    the lease revoked, cancels the executor (it sees CancelledError), and logs at info, not as a
    warning. The Step stays cancelled."""
    client = await _owner(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(client, graph([hook_node("a")]))
    run_id = await _start(client, workflow_id)
    # A short real heartbeat interval, so the revoked lease is seen while the executor waits.
    worker = engine_harness.new_worker("canceller", heartbeat_interval_s=0.01)
    started = asyncio.Event()
    observed: list[str] = []

    async def hook(ctx: StepContext) -> NodeResult:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            observed.append("cancelled")
            raise
        raise AssertionError("the executor must not return")

    _install(hook)
    caplog.set_level(logging.INFO, logger="autoworkflows.engine")
    task = asyncio.create_task(drain(worker))
    try:
        await asyncio.wait_for(started.wait(), WAIT_S)
        assert (await _cancel(client, run_id)).status_code == 200
        await asyncio.wait_for(task, WAIT_S)
    finally:
        HookNode.hook = None
        if not task.done():
            task.cancel()

    assert observed == ["cancelled"]
    assert (await get_run(client, run_id))["status"] == "cancelled"
    step = (await steps_by_key(client, run_id))["a"]
    assert step["status"] == "cancelled"
    assert await attempt_outcomes(client, run_id, step["id"]) == ["cancelled"]
    engine_records = [r for r in caplog.records if r.name.startswith("autoworkflows.engine")]
    assert not [r for r in engine_records if r.levelno >= logging.WARNING and "lease" in r.message]
    assert any(r.levelno == logging.INFO and "cancel" in r.message.lower() for r in engine_records)
