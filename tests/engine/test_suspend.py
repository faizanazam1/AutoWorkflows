"""Suspend, resume and the Delay Node (ticket 48).

A Step that returns Suspend leaves the queue with a wake time. When the database clock passes
that time, the claim picks it up again and the executor is called with `ctx.resume` set to the
timer reason and `ctx.state` holding what the suspending call stored. Time moves only through
db.advance_time; nothing here sleeps.

Budget rule (engine-design.md "Suspend and resume"): only failure Attempts count against
max_attempts. A suspended or succeeded Attempt does not, so resuming never spends retry budget.
"""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from httpx import AsyncClient

from autoworkflows.engine.queue import LEASE_S
from autoworkflows.nodes.builtin import BUILTIN_NODE_TYPES
from autoworkflows.nodes.delay import MAX_DELAY_S
from autoworkflows.nodes.sdk import Complete, NodeResult, StepContext, Suspend
from tests.faults.support import attempt_outcomes, get_run, steps_by_key
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness, drain
from tests.harness.nodes import HookNode
from tests.harness.workflows import edge, graph, node, publish_workflow

Hook = Callable[[StepContext], Awaitable[NodeResult]]
TIMER_RESUME = {"reason": "timer", "payload": None}


def hook_node(key: str, **config: Any) -> dict[str, Any]:
    return node(key, HookNode.type, **config)


def delay_node(key: str, duration_s: int) -> dict[str, Any]:
    return node(key, "delay", duration_s=duration_s)


async def _client(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws = await workspace_factory.create()
    return await as_workspace(ws.id, "editor")


async def _start(client: AsyncClient, workflow_id: str) -> str:
    response = await client.post(f"/api/v1/workflows/{workflow_id}/runs", json={})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id


def _install(hook: Hook) -> None:
    HookNode.hook = hook


async def test_a_delay_node_waits_then_completes_once_its_duration_has_passed(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    draft = graph(
        [delay_node("wait", 3600), node("after", output="done")],
        [edge("e", "wait", "after")],
    )
    workflow_id = await publish_workflow(client, draft)
    run_id = await _start(client, workflow_id)

    await engine_harness.run_until_idle()
    run = await get_run(client, run_id)
    assert run["status"] == "running"
    steps = await steps_by_key(client, run_id)
    assert steps["wait"]["status"] == "waiting"
    assert steps["after"]["status"] == "pending"
    assert await attempt_outcomes(client, run_id, steps["wait"]["id"]) == ["suspended"]

    # One second short of the wake time: still waiting, and nothing is claimable.
    db.advance_time(timedelta(seconds=3599))
    assert await engine_harness.run_until_idle() == 0
    assert (await steps_by_key(client, run_id))["wait"]["status"] == "waiting"

    db.advance_time(timedelta(seconds=1))
    await engine_harness.run_until_idle()
    run = await get_run(client, run_id)
    assert run["status"] == "succeeded"
    steps = await steps_by_key(client, run_id)
    assert steps["wait"]["status"] == "succeeded"
    assert steps["wait"]["output"] == {"waited_s": 3600}
    assert steps["after"]["status"] == "succeeded"
    assert await attempt_outcomes(client, run_id, steps["wait"]["id"]) == [
        "suspended",
        "succeeded",
    ]


async def test_a_resumed_executor_is_called_with_the_timer_reason_and_the_stored_state(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(client, graph([hook_node("a")]))
    run_id = await _start(client, workflow_id)
    seen: list[tuple[Any, Any]] = []

    async def hook(ctx: StepContext) -> NodeResult:
        seen.append((ctx.resume, ctx.state))
        if ctx.resume is None:
            return Suspend(wake_at_s=60, state={"phase": "waiting", "n": 7})
        return Complete(output={"resumed": True})

    _install(hook)
    try:
        await engine_harness.run_until_idle()
        db.advance_time(timedelta(seconds=60))
        await engine_harness.run_until_idle()
    finally:
        HookNode.hook = None

    assert seen == [(None, None), (TIMER_RESUME, {"phase": "waiting", "n": 7})]
    step = (await steps_by_key(client, run_id))["a"]
    assert step["status"] == "succeeded"
    assert step["output"] == {"resumed": True}
    assert (await get_run(client, run_id))["status"] == "succeeded"


async def test_resuming_does_not_spend_the_retry_budget(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """With max_attempts 1 the initial Attempt suspends and the resumed Attempt still runs."""
    client = await _client(workspace_factory, as_workspace)
    spec = hook_node("a")
    spec["retry"] = {"max_attempts": 1, "base_delay_s": 2, "max_delay_s": 5}
    workflow_id = await publish_workflow(client, graph([spec]))
    run_id = await _start(client, workflow_id)

    async def hook(ctx: StepContext) -> NodeResult:
        if ctx.resume is None:
            return Suspend(wake_at_s=5)
        return Complete(output={"ok": True})

    _install(hook)
    try:
        await engine_harness.run_until_idle()
        db.advance_time(timedelta(seconds=5))
        await engine_harness.run_until_idle()
    finally:
        HookNode.hook = None

    assert (await get_run(client, run_id))["status"] == "succeeded"
    step = (await steps_by_key(client, run_id))["a"]
    assert await attempt_outcomes(client, run_id, step["id"]) == ["suspended", "succeeded"]


async def test_a_resumed_attempt_that_lapses_counts_against_the_budget(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """The resumed Attempt's worker dies (its lease lapses). Its recovery spends the budget: with
    max_attempts 1 nothing is left, so the Step fails as lease_expired."""
    client = await _client(workspace_factory, as_workspace)
    spec = hook_node("a")
    spec["retry"] = {"max_attempts": 1, "base_delay_s": 2, "max_delay_s": 5}
    workflow_id = await publish_workflow(client, graph([spec]))
    run_id = await _start(client, workflow_id)
    recoverer = engine_harness.new_worker("recoverer")
    calls = 0

    async def hook(ctx: StepContext) -> NodeResult:
        nonlocal calls
        calls += 1
        if calls == 1:
            return Suspend(wake_at_s=5)
        db.advance_time(timedelta(seconds=LEASE_S + 1))
        await drain(recoverer)
        return Complete(output={"who": "late"})

    _install(hook)
    try:
        await engine_harness.run_until_idle()
        db.advance_time(timedelta(seconds=5))
        await engine_harness.run_until_idle()
    finally:
        HookNode.hook = None

    assert calls == 2
    run = await get_run(client, run_id)
    assert run["status"] == "failed"
    step = (await steps_by_key(client, run_id))["a"]
    assert step["error"]["error_class"] == "lease_expired"
    assert await attempt_outcomes(client, run_id, step["id"]) == ["suspended", "lease_expired"]


async def test_a_lapsed_resumed_attempt_is_retried_as_a_resume_while_budget_remains(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """With max_attempts 2 the lapse leaves one Attempt. The recovery runs the executor again with
    the timer reason still set, so the Delay-like Step does not wait a second time."""
    client = await _client(workspace_factory, as_workspace)
    spec = hook_node("a")
    spec["retry"] = {"max_attempts": 2, "base_delay_s": 2, "max_delay_s": 5}
    workflow_id = await publish_workflow(client, graph([spec]))
    run_id = await _start(client, workflow_id)
    recoverer = engine_harness.new_worker("recoverer")
    seen: list[Any] = []

    async def hook(ctx: StepContext) -> NodeResult:
        seen.append(ctx.resume)
        if len(seen) == 1:
            return Suspend(wake_at_s=5)
        if len(seen) == 2:
            db.advance_time(timedelta(seconds=LEASE_S + 1))
            await drain(recoverer)
            return Complete(output={"who": "late"})
        return Complete(output={"who": "recovered"})

    _install(hook)
    try:
        await engine_harness.run_until_idle()
        db.advance_time(timedelta(seconds=5))
        await engine_harness.run_until_idle()
    finally:
        HookNode.hook = None

    assert seen == [None, TIMER_RESUME, TIMER_RESUME]
    assert (await get_run(client, run_id))["status"] == "succeeded"
    step = (await steps_by_key(client, run_id))["a"]
    assert step["output"] == {"who": "recovered"}
    assert await attempt_outcomes(client, run_id, step["id"]) == [
        "suspended",
        "lease_expired",
        "succeeded",
    ]


async def test_a_suspend_with_no_wake_time_fails_the_step(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    run_id = await _start(client, await publish_workflow(client, graph([hook_node("a")])))

    async def hook(ctx: StepContext) -> NodeResult:
        return Suspend()

    _install(hook)
    try:
        await engine_harness.run_until_idle()
    finally:
        HookNode.hook = None

    run = await get_run(client, run_id)
    assert run["status"] == "failed"
    step = (await steps_by_key(client, run_id))["a"]
    assert step["status"] == "failed"
    assert step["error"]["error_class"] == "invalid_suspend"


async def test_a_waiting_run_is_still_running_and_its_wait_is_not_a_failure(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """Waiting is non-terminal: a Run with a waiting Step is not finalized, and a Delay that is
    not yet due does not stop an unrelated branch from completing."""
    client = await _client(workspace_factory, as_workspace)
    draft = graph(
        [delay_node("wait", 600), node("side", output="side")],
    )
    run_id = await _start(client, await publish_workflow(client, draft))

    await engine_harness.run_until_idle()
    steps = await steps_by_key(client, run_id)
    assert steps["wait"]["status"] == "waiting"
    assert steps["side"]["status"] == "succeeded"
    assert (await get_run(client, run_id))["status"] == "running"


def test_delay_is_a_builtin_node_type() -> None:
    assert "delay" in {node_cls.type for node_cls in BUILTIN_NODE_TYPES}


async def test_a_suspend_the_engine_cannot_complete_fails_the_step(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """A wake time past 30 days is refused rather than waited for, and a Suspend with neither a
    wake time nor a resume token would wait forever. A Suspend that names Child Runs needs a list of
    `{index}` specs and no timer (ticket 51). Each bad one fails the Step fatally, with no Attempt
    retried. (A resume token is supported: ticket 49.)"""
    client = await _client(workspace_factory, as_workspace)
    cases: list[tuple[Suspend, str]] = [
        (Suspend(wake_at_s=60, spawn_children=[{"index": 0}]), "invalid_suspend"),
        (Suspend(spawn_children=[1]), "invalid_suspend"),
        (Suspend(wake_at_s=31 * 24 * 3600), "invalid_suspend"),
        (Suspend(wake_at_s=-1), "invalid_suspend"),
        (Suspend(resume_token=False), "invalid_suspend"),
    ]
    for result, error_class in cases:
        run_id = await _start(client, await publish_workflow(client, graph([hook_node("a")])))

        async def hook(ctx: StepContext, result: NodeResult = result) -> NodeResult:
            return result

        _install(hook)
        try:
            await engine_harness.run_until_idle()
        finally:
            HookNode.hook = None

        step = (await steps_by_key(client, run_id))["a"]
        assert step["status"] == "failed", error_class
        assert step["error"]["error_class"] == error_class
        assert await attempt_outcomes(client, run_id, step["id"]) == ["failed"]


async def test_a_delay_duration_outside_its_bounds_is_refused_at_publish(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    """A draft may hold an out-of-bounds Delay (it is reported as a draft issue), but it cannot
    be published."""
    client = await _client(workspace_factory, as_workspace)
    for duration in (0, MAX_DELAY_S + 1):
        created = await client.post(
            "/api/v1/workflows",
            json={"name": "Delay", "draft": graph([delay_node("wait", duration)])},
        )
        assert created.status_code == 201, created.text
        issues = created.json()["draft_issues"]
        assert [issue["path"] for issue in issues] == ["/nodes/0/config/duration_s"]
        published = await client.post(f"/api/v1/workflows/{created.json()['id']}/publish")
        assert published.status_code == 422, published.text
