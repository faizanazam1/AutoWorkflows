"""Fair scheduling (ticket 41, engine-design.md "Fair scheduling"): round-robin across Workspaces, a
per-Workspace cap on running Steps, the running-slot counters, and their drift correction.

Time: the claim orders Workspaces by when they were last claimed, and every claim in a test with
the fake clock would otherwise tie. Each test that needs an order moves the clock between claim
rounds, as production does (app_now() is clock_timestamp() there).
"""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from autoworkflows.nodes.sdk import Complete, NodeResult, StepContext
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.nodes import EchoNode, HookNode, RateLimitedNode, ScriptedNode
from tests.harness.workflows import graph, node, publish_workflow

FLOOD_RUNS = 200
QUIET_RUNS = 5
ROUNDS_FOR_QUIET = 10
WORKERS = 3
CAP = 3


async def _client(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws = await workspace_factory.create()
    return await as_workspace(ws.id, "editor")


async def _start_runs(client: AsyncClient, workflow_id: str, count: int) -> None:
    for _ in range(count):
        response = await client.post(f"/api/v1/workflows/{workflow_id}/runs", json={})
        assert response.status_code == 201, response.text


async def _succeeded_runs(db: TestDatabase, workflow_id: str) -> int:
    async with db.owner_engine.connect() as conn:
        return int(
            (
                await conn.execute(
                    text(
                        "SELECT count(*) FROM runs WHERE workflow_id = :wf AND status = 'succeeded'"
                    ),
                    {"wf": workflow_id},
                )
            ).scalar_one()
        )


async def _counters(db: TestDatabase, ws_id: Any) -> tuple[int, int, int]:
    """(running_steps counter, running Steps, pending slot releases) of a Workspace.

    One statement, so the three values come from one snapshot. Separate statements could see a
    claim commit between them (counter read before it, running Steps after).
    """
    async with db.owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT w.running_steps,"
                    " (SELECT count(*) FROM step_runs s"
                    "  WHERE s.workspace_id = w.id AND s.status = 'running'),"
                    " (SELECT count(*) FROM step_runs s"
                    "  WHERE s.workspace_id = w.id AND s.pending_slot_release)"
                    " FROM workspaces w WHERE w.id = :ws"
                ),
                {"ws": ws_id},
            )
        ).one()
    counter, running, pending = row
    return int(counter), int(running), int(pending)


async def test_a_quiet_workspace_is_claimed_within_a_bounded_number_of_rounds(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """One Workspace floods the queue with 200 Runs before a quiet one enqueues 5. Round-robin
    means the quiet one's 5 Steps all finish within 10 claim rounds, while the flood is still
    running. Without fairness the oldest queued Steps (all the flood's) would go first."""
    flood = await _client(workspace_factory, as_workspace)
    quiet = await _client(workspace_factory, as_workspace)
    echo = graph([node("a", EchoNode.type)])
    flood_wf = await publish_workflow(flood, echo, name="Flood")
    quiet_wf = await publish_workflow(quiet, echo, name="Quiet")
    await _start_runs(flood, flood_wf, FLOOD_RUNS)
    await _start_runs(quiet, quiet_wf, QUIET_RUNS)

    workers = [engine_harness.new_worker(f"w{number}") for number in range(WORKERS)]
    for _ in range(ROUNDS_FOR_QUIET):
        db.advance_time(timedelta(seconds=1))
        for worker in workers:
            await worker.run_once()

    assert await _succeeded_runs(db, quiet_wf) == QUIET_RUNS
    assert await _succeeded_runs(db, flood_wf) < FLOOD_RUNS


async def test_a_workspace_never_runs_more_than_its_cap_of_steps(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """Four workers, six blocked Steps of one Workspace: exactly `max_running_steps` (3) are
    claimed. The fourth worker finds nothing it may claim in that Workspace."""
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    hook_wf = await publish_workflow(client, graph([node("a", HookNode.type)]), name="Blocked")
    await _start_runs(client, hook_wf, 6)
    gate = asyncio.Event()

    async def hook(ctx: StepContext) -> NodeResult:
        await gate.wait()
        return Complete(output={"ok": True})

    HookNode.hook = hook
    try:
        workers = [engine_harness.new_worker(f"w{number}") for number in range(4)]
        claims = [asyncio.create_task(worker.run_once()) for worker in workers]
        for _ in range(1000):
            counter, running, _pending = await _counters(db, ws.id)
            if running == CAP:
                break
            await asyncio.sleep(0)
        assert (counter, running) == (CAP, CAP)
        # The fourth worker returns with nothing: the Workspace is at its cap. The other three are
        # held by the gate, so the first claim to finish is the refused one.
        done, pending_claims = await asyncio.wait(
            claims, timeout=10, return_when=asyncio.FIRST_COMPLETED
        )
        assert len(done) == 1 and not any(task.result() for task in done)
        assert len(pending_claims) == CAP

        gate.set()
        results = await asyncio.gather(*claims)
        assert sum(results) == CAP
    finally:
        HookNode.hook = None
    await engine_harness.run_until_idle()
    assert await _counters(db, ws.id) == (0, 0, 0)


async def test_a_recovered_lease_keeps_the_one_slot_it_already_holds(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """The first executor outlives its lease. Another worker recovers the Step (a recovery takes no
    new slot), and the late first result is fenced out. The counter reads 1 throughout, and 0 once
    the Step has completed."""
    from autoworkflows.engine.queue import LEASE_S

    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    wf = await publish_workflow(client, graph([node("a", HookNode.type)]), name="Lease")
    await _start_runs(client, wf, 1)
    recoverer = engine_harness.new_worker("recoverer")
    seen: list[int] = []
    calls: list[int] = []

    async def hook(ctx: StepContext) -> NodeResult:
        calls.append(ctx.attempt)
        if len(calls) == 1:
            db.advance_time(timedelta(seconds=LEASE_S + 1))
            seen.append((await _counters(db, ws.id))[0])
            assert await recoverer.run_once()  # recovers the lapsed Step, runs the hook again
            return Complete(output={"who": "late"})
        seen.append((await _counters(db, ws.id))[0])
        return Complete(output={"who": "recovered"})

    HookNode.hook = hook
    try:
        await engine_harness.run_until_idle()
    finally:
        HookNode.hook = None

    assert seen == [1, 1]
    assert await _counters(db, ws.id) == (0, 0, 0)


async def test_every_exit_from_running_gives_its_slot_back_exactly_once(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """Success, a final failure, a retried failure, a Suspend, a rate-limit deferral and a Run
    cancelled while its Step was running. Each exit gives back its slot once: at the end the
    counter, the running Steps and the pending releases all read 0 (a second release would fail
    the CHECK on the counter)."""
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    ok = await publish_workflow(client, graph([node("a", EchoNode.type)]), name="Ok")
    failing = await publish_workflow(
        client, graph([node("a", ScriptedNode.type, outcome="fail")]), name="Fails"
    )
    retried = await publish_workflow(
        client,
        graph([node("a", ScriptedNode.type, outcome="fail", retryable=True)]),
        name="Retries",
    )
    delayed = await publish_workflow(
        client, graph([node("a", "delay", duration_s=60)]), name="Delays"
    )
    limited = await publish_workflow(
        client, graph([node("a", RateLimitedNode.type)]), name="Limited"
    )
    cancelled = await publish_workflow(client, graph([node("a", HookNode.type)]), name="Cancelled")
    for workflow_id, count in [(ok, 2), (failing, 1), (retried, 1), (delayed, 1), (limited, 4)]:
        await _start_runs(client, workflow_id, count)

    run_ids: list[str] = []

    async def cancel_from_inside(ctx: StepContext) -> NodeResult:
        # The API ends the Run while its Step is running: the Step is flagged, not released here.
        response = await client.post(f"/api/v1/runs/{run_ids[0]}/cancel")
        assert response.status_code == 200, response.text
        assert (await _counters(db, ws.id))[2] == 1
        return Complete(output={"late": True})

    response = await client.post(f"/api/v1/workflows/{cancelled}/runs", json={})
    run_ids.append(response.json()["id"])
    HookNode.hook = cancel_from_inside
    try:
        for _ in range(6):
            await engine_harness.run_until_idle()
            db.advance_time(timedelta(hours=1))
    finally:
        HookNode.hook = None
    await engine_harness.run_until_idle()

    assert await _counters(db, ws.id) == (0, 0, 0)
    # The Run that was cancelled while running is cancelled, and the rest ran to their ends.
    async with db.owner_engine.connect() as conn:
        statuses = dict(
            (
                await conn.execute(
                    text("SELECT id::text, status FROM runs WHERE workspace_id = :ws"),
                    {"ws": ws.id},
                )
            ).all()
        )
    assert statuses[run_ids[0]] == "cancelled"
    # ok (2 Runs), delayed (1) and the rate-limited Runs (4) succeed. The failures and the cancel
    # do not.
    assert sorted(statuses.values()).count("succeeded") == 2 + 1 + 4


async def test_the_scheduler_recounts_the_slots_once_a_minute(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    engine_harness: EngineHarness,
) -> None:
    """A counter set wrong by hand is corrected by the first tick of the next minute only. The
    ticks inside the minute already claimed leave it alone."""
    ws = await workspace_factory.create()
    db.set_time(datetime(2030, 1, 1, 12, 0, 20, tzinfo=UTC))
    await engine_harness.scheduler_tick()  # claims the minute 12:00

    async with db.owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE workspaces SET running_steps = 7 WHERE id = :ws"), {"ws": ws.id}
        )
    db.advance_time(timedelta(seconds=30))  # 12:00:50
    await engine_harness.scheduler_tick()
    assert (await _counters(db, ws.id))[0] == 7

    db.advance_time(timedelta(seconds=20))  # 12:01:10, the next minute
    await engine_harness.scheduler_tick()
    assert (await _counters(db, ws.id))[0] == 0
    # One marker per minute is kept, and only the latest one remains.
    async with db.owner_engine.connect() as conn:
        markers = (
            await conn.execute(text("SELECT dedupe_key FROM jobs WHERE kind = 'fair_drift'"))
        ).all()
    assert [key for (key,) in markers] == ["fair_drift:2030-01-01T12:01"]


async def test_the_api_role_cannot_raise_the_cap_or_move_the_counters(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
) -> None:
    ws = await workspace_factory.create()
    async with db.owner_engine.connect() as conn:
        privileges = (
            await conn.execute(
                text(
                    """
                    SELECT column_name,
                           has_column_privilege('aw_api', 'workspaces', column_name, 'UPDATE')
                    FROM unnest(ARRAY['max_running_steps', 'running_steps',
                                      'last_claimed_at', 'name']) AS column_name
                    """
                )
            )
        ).all()
    assert dict(privileges) == {
        "max_running_steps": False,
        "running_steps": False,
        "last_claimed_at": False,
        "name": True,
    }

    with pytest.raises(DBAPIError, match="permission denied"):
        async with db.api_engine.begin() as conn:
            await conn.execute(
                text("UPDATE workspaces SET max_running_steps = 50 WHERE id = :ws"),
                {"ws": ws.id},
            )


async def test_a_waiting_step_holds_no_slot(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """A Step waiting for its bucket or its wake time holds no slot: the counter is 0 at each
    point, so waiting Steps never use up a Workspace's cap."""
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    delayed = await publish_workflow(
        client, graph([node("a", "delay", duration_s=60)]), name="Waits"
    )
    await _start_runs(client, delayed, 2)
    await engine_harness.run_until_idle()
    assert await _counters(db, ws.id) == (0, 0, 0)
    db.advance_time(timedelta(seconds=61))
    await engine_harness.run_until_idle()
    assert await _counters(db, ws.id) == (0, 0, 0)
