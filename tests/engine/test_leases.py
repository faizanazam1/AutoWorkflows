"""Leases, lease recovery, the Node execution timeout and the heartbeat (ticket 24).

The executor of a `test.hook` Step runs a hook that a test installs. A hook can move the database
clock past its own lease and let another worker (`drain` on a second Worker) recover the Step,
then return its own result. That result is the late completion: it must be fenced out.

Time moves only through db.advance_time. The one real wait is a Node timeout: asyncio.timeout
runs on the event loop's clock, so the timeout tests wait one real second (timeout_s is at least
1) for the Attempt to time out. They assert on the outcome, not on the time taken.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy import text

from autoworkflows.engine.queue import LEASE_S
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

Hook = Callable[[StepContext], Awaitable[NodeResult]]


def hook_node(key: str, **config: Any) -> dict[str, Any]:
    return node(key, HookNode.type, **config)


async def _start(client: AsyncClient, workflow_id: str) -> str:
    response = await client.post(f"/api/v1/workflows/{workflow_id}/runs", json={})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id


async def _client(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws = await workspace_factory.create()
    return await as_workspace(ws.id, "editor")


def _install(hook: Hook) -> None:
    HookNode.hook = hook


async def _lease_expires_at(db: TestDatabase, step_id: str) -> Any:
    async with db.owner_engine.connect() as conn:
        value = (
            await conn.execute(
                text("SELECT lease_expires_at FROM step_runs WHERE id = :id"),
                {"id": step_id},
            )
        ).scalar_one()
    return value


async def test_a_completion_from_a_lapsed_lease_is_fenced_out(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """The first worker's executor runs past its lease. Another worker recovers the Step and
    completes it. The first worker then returns its own result, which must be dropped."""
    client = await _client(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(client, graph([hook_node("a")]))
    run_id = await _start(client, workflow_id)
    recoverer = engine_harness.new_worker("recoverer")
    calls: list[int] = []
    recovered: list[int] = []

    async def hook(ctx: StepContext) -> NodeResult:
        calls.append(ctx.attempt)
        if len(calls) > 1:
            return Complete(output={"who": "recovered"})
        db.advance_time(timedelta(seconds=LEASE_S + 1))
        recovered.append(await drain(recoverer))
        return Complete(output={"who": "late"})

    _install(hook)
    try:
        await engine_harness.run_until_idle()
    finally:
        HookNode.hook = None

    assert recovered == [1]
    run = await get_run(client, run_id)
    assert run["status"] == "succeeded"
    step = (await steps_by_key(client, run_id))["a"]
    assert step["status"] == "succeeded"
    assert await attempt_outcomes(client, run_id, step["id"]) == ["lease_expired", "succeeded"]
    assert await succeeded_events(client, run_id) == {"a": 1}


async def test_a_lapsed_lease_with_no_attempts_left_fails_the_step_and_the_late_result_is_dropped(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    spec = hook_node("a")
    spec["retry"] = {"max_attempts": 1, "base_delay_s": 2, "max_delay_s": 5}
    workflow_id = await publish_workflow(client, graph([spec]))
    run_id = await _start(client, workflow_id)
    recoverer = engine_harness.new_worker("recoverer")

    async def hook(ctx: StepContext) -> NodeResult:
        db.advance_time(timedelta(seconds=LEASE_S + 1))
        await drain(recoverer)
        return Complete(output={"who": "late"})

    _install(hook)
    try:
        await engine_harness.run_until_idle()
    finally:
        HookNode.hook = None

    run = await get_run(client, run_id)
    assert run["status"] == "failed"
    assert run["failure_reason"] == "step_failed"
    step = (await steps_by_key(client, run_id))["a"]
    assert step["status"] == "failed"
    assert step["error"]["error_class"] == "lease_expired"
    assert await attempt_outcomes(client, run_id, step["id"]) == ["lease_expired"]
    assert await succeeded_events(client, run_id) == {}


async def test_a_lapsed_lease_with_no_attempts_left_takes_the_error_edge(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """A Step that exhausts its Attempts on a lapsed lease fails through the normal path: with an
    error edge the Run is handled and the error branch runs."""
    client = await _client(workspace_factory, as_workspace)
    spec = hook_node("a")
    spec["retry"] = {"max_attempts": 1, "base_delay_s": 2, "max_delay_s": 5}
    draft = graph(
        [spec, node("handler", output="handled")],
        [edge("err", "a", "handler", port="error")],
    )
    workflow_id = await publish_workflow(client, draft)
    run_id = await _start(client, workflow_id)
    recoverer = engine_harness.new_worker("recoverer")

    async def hook(ctx: StepContext) -> NodeResult:
        db.advance_time(timedelta(seconds=LEASE_S + 1))
        await drain(recoverer)
        return Complete(output={"who": "late"})

    _install(hook)
    try:
        await engine_harness.run_until_idle()
    finally:
        HookNode.hook = None

    assert (await get_run(client, run_id))["status"] == "succeeded"
    steps = await steps_by_key(client, run_id)
    assert steps["a"]["status"] == "failed"
    assert steps["a"]["handled"] is True
    assert steps["handler"]["status"] == "succeeded"


async def test_a_heartbeat_renews_the_lease_so_a_slow_executor_is_not_recovered(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """The executor runs 25 s of database time, past the 30 s lease taken at claim. The heartbeat
    renews the lease at that instant, so 10 s later (35 s in) another worker finds nothing to
    recover. Without the renewal the lease would have lapsed at 30 s and the other worker would
    have taken the Step."""
    client = await _client(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(client, graph([hook_node("a")]))
    run_id = await _start(client, workflow_id)
    # A short real interval, so the renewal happens while the executor waits; the lease itself
    # is still measured on the database clock.
    renewing = engine_harness.new_worker("renewing", heartbeat_interval_s=0.01)
    observed: list[int] = []
    claimed_at = db.clock.now()

    async def hook(ctx: StepContext) -> NodeResult:
        db.advance_time(timedelta(seconds=25))
        # Wait, in real time, for a renewal made at the advanced instant (a lease that now ends
        # after the original 30 s). This polls for a condition; it asserts no timing.
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 5
        while (await _lease_expires_at(db, str(ctx.step_id))) <= claimed_at + timedelta(
            seconds=LEASE_S
        ):
            assert loop.time() < deadline, "the heartbeat did not renew the lease"
            await asyncio.sleep(0.01)
        db.advance_time(timedelta(seconds=10))
        observed.append(await drain(engine_harness.worker))
        return Complete(output={"who": "renewed"})

    _install(hook)
    try:
        await drain(renewing)
    finally:
        HookNode.hook = None

    assert observed == [0]
    run = await get_run(client, run_id)
    assert run["status"] == "succeeded"
    step = (await steps_by_key(client, run_id))["a"]
    assert await attempt_outcomes(client, run_id, step["id"]) == ["succeeded"]


async def test_an_attempt_that_times_out_is_retried_and_closed_as_timeout(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    spec = hook_node("a", timeout_s=1)
    spec["retry"] = {"max_attempts": 2, "base_delay_s": 1, "max_delay_s": 1}
    workflow_id = await publish_workflow(client, graph([spec]))
    run_id = await _start(client, workflow_id)
    calls: list[int] = []

    async def hook(ctx: StepContext) -> NodeResult:
        calls.append(ctx.attempt)
        if len(calls) == 1:
            await asyncio.Event().wait()  # never set: the timeout ends this Attempt
        return Complete(output={"attempt": ctx.attempt})

    _install(hook)
    try:
        await engine_harness.run_until_idle()
        step = (await steps_by_key(client, run_id))["a"]
        assert step["status"] == "queued"
        assert step["error"]["error_class"] == "timeout"
        db.advance_time(timedelta(seconds=1))
        await engine_harness.run_until_idle()
    finally:
        HookNode.hook = None

    assert (await get_run(client, run_id))["status"] == "succeeded"
    step = (await steps_by_key(client, run_id))["a"]
    assert await attempt_outcomes(client, run_id, step["id"]) == ["timeout", "succeeded"]


async def test_a_timeout_with_no_attempts_left_fails_the_run(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    spec = hook_node("a", timeout_s=1)
    spec["retry"] = {"max_attempts": 1, "base_delay_s": 1, "max_delay_s": 1}
    workflow_id = await publish_workflow(client, graph([spec]))
    run_id = await _start(client, workflow_id)

    async def hook(ctx: StepContext) -> NodeResult:
        await asyncio.Event().wait()
        return Complete()

    _install(hook)
    try:
        await engine_harness.run_until_idle()
    finally:
        HookNode.hook = None

    run = await get_run(client, run_id)
    assert run["status"] == "failed"
    step = (await steps_by_key(client, run_id))["a"]
    assert step["status"] == "failed"
    assert step["error"]["error_class"] == "timeout"
    assert await attempt_outcomes(client, run_id, step["id"]) == ["timeout"]
