"""Graceful shutdown (ticket 25; engine-design.md "Guarantees and their tests").

Once `stop` is set a worker claims nothing more. A Step still running after `shutdown_grace_s`
is abandoned: its task is cancelled without a completion, its heartbeat stops, and its lease
lapses so another worker recovers it. The worker here is a real `Worker.run_forever` task on the
harness's engines. Time moves only through db.advance_time; the grace periods are short real
seconds, and the tests assert on outcomes, not on the time taken.
"""

import asyncio
from datetime import timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy import text

from autoworkflows.engine.queue import LEASE_S
from autoworkflows.infra.settings import Settings
from autoworkflows.nodes.sdk import Complete, NodeResult, StepContext
from tests.faults.support import (
    attempt_outcomes,
    get_run,
    steps_by_key,
    succeeded_events,
)
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.nodes import HookNode
from tests.harness.workflows import edge, graph, node, publish_workflow

RUN_TIMEOUT_S = 10


def _settings(grace_s: float) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url="postgresql+asyncpg://unused/unused",
        shutdown_grace_s=grace_s,
    )


def _hook_node(key: str) -> dict[str, Any]:
    return node(key, HookNode.type)


async def _start(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace, spec: dict[str, Any]
) -> tuple[AsyncClient, str]:
    ws = await workspace_factory.create()
    client: AsyncClient = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(client, spec)
    response = await client.post(f"/api/v1/workflows/{workflow_id}/runs", json={})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return client, run_id


async def _lease_expires_at(db: TestDatabase, step_id: str) -> Any:
    async with db.owner_engine.connect() as conn:
        return (
            await conn.execute(
                text("SELECT lease_expires_at FROM step_runs WHERE id = :id"), {"id": step_id}
            )
        ).scalar_one()


async def test_after_stop_no_new_step_is_claimed_even_when_some_are_queued(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """`a` sets stop while it runs. `b` and `c` become claimable only after `a` completes, and
    the claim loop must not take them: they stay queued."""
    stop = asyncio.Event()

    async def hook(ctx: StepContext) -> NodeResult:
        stop.set()
        return Complete(output={"who": "a"})

    spec = graph(
        [_hook_node("a"), node("b", output=2), node("c", output=3)],
        [edge("ab", "a", "b"), edge("bc", "b", "c")],
    )
    client, run_id = await _start(workspace_factory, as_workspace, spec)
    worker = engine_harness.new_worker("stopping", settings=_settings(grace_s=5))

    HookNode.hook = hook
    try:
        await asyncio.wait_for(worker.run_forever(stop), RUN_TIMEOUT_S)
    finally:
        HookNode.hook = None

    steps = await steps_by_key(client, run_id)
    assert steps["a"]["status"] == "succeeded"
    assert steps["b"]["status"] == "queued"
    assert steps["c"]["status"] == "pending"  # waits on b, which was never claimed
    assert (await get_run(client, run_id))["status"] == "running"


async def test_a_step_that_finishes_within_the_grace_commits_normally(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    stop = asyncio.Event()

    async def hook(ctx: StepContext) -> NodeResult:
        stop.set()
        await asyncio.sleep(0.2)
        return Complete(output={"who": "finished"})

    client, run_id = await _start(workspace_factory, as_workspace, graph([_hook_node("a")]))
    worker = engine_harness.new_worker("finisher", settings=_settings(grace_s=5))

    HookNode.hook = hook
    try:
        await asyncio.wait_for(worker.run_forever(stop), RUN_TIMEOUT_S)
    finally:
        HookNode.hook = None

    assert (await get_run(client, run_id))["status"] == "succeeded"
    step = (await steps_by_key(client, run_id))["a"]
    assert step["status"] == "succeeded"
    assert await attempt_outcomes(client, run_id, step["id"]) == ["succeeded"]
    assert await succeeded_events(client, run_id) == {"a": 1}


async def test_a_step_still_running_at_the_deadline_is_abandoned_and_recovered_after_its_lease(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """The first worker's executor never returns. At the grace deadline its task is cancelled
    with no completion, so the Step stays running under the old lease and its heartbeat stops.
    Once the lease lapses, another worker recovers the Step and commits its result once."""
    stop = asyncio.Event()
    calls: list[int] = []

    async def hook(ctx: StepContext) -> NodeResult:
        calls.append(ctx.attempt)
        if len(calls) > 1:
            return Complete(output={"who": "recovered"})
        stop.set()
        await asyncio.Event().wait()  # never finishes: the grace expires first
        raise AssertionError("unreachable: the executor was cancelled")

    client, run_id = await _start(workspace_factory, as_workspace, graph([_hook_node("a")]))
    doomed = engine_harness.new_worker(
        "doomed", heartbeat_interval_s=0.02, settings=_settings(grace_s=0.2)
    )

    HookNode.hook = hook
    try:
        await asyncio.wait_for(doomed.run_forever(stop), RUN_TIMEOUT_S)

        step = (await steps_by_key(client, run_id))["a"]
        assert step["status"] == "running"
        assert await attempt_outcomes(client, run_id, step["id"]) == [None]
        assert await succeeded_events(client, run_id) == {}

        # No heartbeat after the abandonment: a renewal would move the lease to now + 30 s.
        lease = await _lease_expires_at(db, step["id"])
        db.advance_time(timedelta(seconds=5))
        await asyncio.sleep(0.2)
        assert await _lease_expires_at(db, step["id"]) == lease

        db.advance_time(timedelta(seconds=LEASE_S))
        await engine_harness.run_until_idle()
    finally:
        HookNode.hook = None

    assert calls == [1, 2]
    assert (await get_run(client, run_id))["status"] == "succeeded"
    step = (await steps_by_key(client, run_id))["a"]
    assert step["status"] == "succeeded"
    assert await attempt_outcomes(client, run_id, step["id"]) == ["lease_expired", "succeeded"]
    assert await succeeded_events(client, run_id) == {"a": 1}
