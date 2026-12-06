"""Retries in the engine (spec "Retries and error classification", ticket 23).

A retryable failure with Attempts left goes back to the queue, due later. The Step is `queued`,
the Run is still `running`, and nothing downstream moves. Delays are full jitter, so these tests
move time to the cap with db.advance_time and assert that the Step is due by then. Each Attempt is
a step_attempts row, read through the API with its timings, outcome and error class.
"""

from datetime import datetime, timedelta
from typing import Any

from httpx import AsyncClient

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
MAX_ROUNDS = 20


def _retry(key: str, retry: dict[str, Any] | None, **config: Any) -> dict[str, Any]:
    """A ScriptedNode with its own retry override (None keeps the Node type's default)."""
    spec = node(key, "test.scripted", **config)
    if retry is not None:
        spec["retry"] = retry
    return spec


def _policy(max_attempts: int, base_delay_s: float = 2, max_delay_s: float = 300) -> dict[str, Any]:
    return {"max_attempts": max_attempts, "base_delay_s": base_delay_s, "max_delay_s": max_delay_s}


async def _start(client: AsyncClient, workflow_id: str) -> str:
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id


async def _run(client: AsyncClient, run_id: str) -> dict[str, Any]:
    response = await client.get(f"{RUNS}/{run_id}")
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def _steps(client: AsyncClient, run_id: str) -> dict[str, dict[str, Any]]:
    response = await client.get(f"{RUNS}/{run_id}/steps")
    assert response.status_code == 200, response.text
    return {step["node_key"]: step for step in response.json()["items"]}


async def _attempts(client: AsyncClient, run_id: str, step_id: str) -> list[dict[str, Any]]:
    response = await client.get(f"{RUNS}/{run_id}/steps/{step_id}/attempts")
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items


async def _settle(
    client: AsyncClient, harness: EngineHarness, db: TestDatabase, run_id: str
) -> dict[str, Any]:
    """Run until the Run is terminal, moving time past every backoff cap in between."""
    for _ in range(MAX_ROUNDS):
        await harness.run_until_idle()
        run = await _run(client, run_id)
        if run["status"] != "running":
            return run
        db.advance_time(timedelta(minutes=5))
    raise AssertionError("the run did not settle")


async def _client(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws = await workspace_factory.create()
    return await as_workspace(ws.id, "editor")


def _outcomes(attempts: list[dict[str, Any]]) -> list[str | None]:
    return [attempt["outcome"] for attempt in attempts]


def _parse(instant: str) -> datetime:
    return datetime.fromisoformat(instant)


async def test_a_retryable_failure_waits_in_the_queue_until_it_is_due(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    db: TestDatabase,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    draft = graph([_retry("a", _policy(2), outcome="fail", retryable=True)])
    run_id = await _start(client, await publish_workflow(client, draft))

    await engine_harness.run_until_idle()

    step = (await _steps(client, run_id))["a"]
    run = await _run(client, run_id)
    assert step["status"] == "queued"
    assert step["attempt"] == 1
    assert run["status"] == "running"
    # The first backoff is at most 2 s, so nothing runs before the clock moves.
    assert await engine_harness.run_until_idle() == 0

    db.advance_time(timedelta(seconds=2))

    assert await engine_harness.run_until_idle() == 1
    step = (await _steps(client, run_id))["a"]
    assert step["status"] == "failed"
    assert step["attempt"] == 2


async def test_the_backoff_doubles_up_to_the_node_max_delay(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    db: TestDatabase,
) -> None:
    """Caps: attempt 1 waits at most 2 s, attempt 2 at most 4 s, attempt 3 at most min(5, 8) =
    5 s. Moving the clock by exactly each cap makes the next Attempt due, and the attempt
    timestamps (from app_now()) show the gaps."""
    client = await _client(workspace_factory, as_workspace)
    draft = graph(
        [_retry("a", _policy(4, base_delay_s=2, max_delay_s=5), outcome="fail", retryable=True)]
    )
    run_id = await _start(client, await publish_workflow(client, draft))
    step_id = (await _steps(client, run_id))["a"]["id"]

    await engine_harness.run_until_idle()
    for cap in (2, 4, 5):
        assert await engine_harness.run_until_idle() == 0
        db.advance_time(timedelta(seconds=cap))
        assert await engine_harness.run_until_idle() == 1

    attempts = await _attempts(client, run_id, step_id)
    starts = [_parse(attempt["started_at"]) for attempt in attempts]
    gaps = [
        int((later - earlier).total_seconds())
        for earlier, later in zip(starts, starts[1:], strict=False)
    ]
    assert gaps == [2, 4, 5]
    assert _outcomes(attempts) == [
        "retry_scheduled",
        "retry_scheduled",
        "retry_scheduled",
        "failed",
    ]


async def test_by_default_a_step_makes_four_attempts_and_then_fails_the_run(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    db: TestDatabase,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    # No retry override: the ScriptedNode type's default (4 attempts) applies.
    draft = graph([_retry("a", None, outcome="fail", retryable=True)])
    run_id = await _start(client, await publish_workflow(client, draft))

    run = await _settle(client, engine_harness, db, run_id)

    assert run["status"] == "failed"
    assert run["failure_reason"] == "step_failed"
    step_id = (await _steps(client, run_id))["a"]["id"]
    attempts = await _attempts(client, run_id, step_id)
    assert _outcomes(attempts) == [
        "retry_scheduled",
        "retry_scheduled",
        "retry_scheduled",
        "failed",
    ]
    assert [a["attempt_no"] for a in attempts] == [1, 2, 3, 4]
    assert all(a["error_class"] == "scripted_failure" for a in attempts)


async def test_a_node_may_retry_up_to_ten_attempts(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    db: TestDatabase,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    draft = graph([_retry("a", _policy(10), outcome="fail", retryable=True)])
    run_id = await _start(client, await publish_workflow(client, draft))

    await _settle(client, engine_harness, db, run_id)

    step_id = (await _steps(client, run_id))["a"]["id"]
    outcomes = _outcomes(await _attempts(client, run_id, step_id))
    assert outcomes == ["retry_scheduled"] * 9 + ["failed"]


async def test_the_retry_policy_outside_one_to_ten_attempts_is_an_issue_not_a_save_refusal(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    client = await _client(workspace_factory, as_workspace)

    # A draft outside the range is still saved, with its issue, so the author can fix it.
    # Publishing it is refused (see test_workflow_versions).
    for attempts, has_issue in ((0, True), (11, True), (10, False)):
        draft = graph([_retry("a", _policy(attempts), outcome="succeed")])
        response = await client.post(WORKFLOWS, json={"name": f"retry {attempts}", "draft": draft})
        assert response.status_code == 201, (attempts, response.text)
        assert bool(response.json()["draft_issues"]) is has_issue, (attempts, response.text)


async def test_a_retryable_failure_with_one_attempt_is_final_at_once(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    draft = graph([_retry("a", _policy(1), outcome="fail", retryable=True)])
    run_id = await _start(client, await publish_workflow(client, draft))

    await engine_harness.run_until_idle()

    assert (await _run(client, run_id))["status"] == "failed"
    assert (await _steps(client, run_id))["a"]["status"] == "failed"


async def test_a_fatal_failure_is_not_retried(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    draft = graph([_retry("a", _policy(4), outcome="fail", retryable=False)])
    run_id = await _start(client, await publish_workflow(client, draft))

    await engine_harness.run_until_idle()

    assert (await _run(client, run_id))["status"] == "failed"
    step_id = (await _steps(client, run_id))["a"]["id"]
    assert _outcomes(await _attempts(client, run_id, step_id)) == ["failed"]


async def test_an_unexpected_exception_is_retryable(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    db: TestDatabase,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    draft = graph([_retry("a", _policy(2), outcome="raise")])
    run_id = await _start(client, await publish_workflow(client, draft))

    run = await _settle(client, engine_harness, db, run_id)

    assert run["status"] == "failed"
    step_id = (await _steps(client, run_id))["a"]["id"]
    attempts = await _attempts(client, run_id, step_id)
    assert _outcomes(attempts) == ["retry_scheduled", "failed"]
    assert attempts[-1]["error_class"] == "unexpected_error"
    assert attempts[-1]["message"] == "scripted crash"


async def test_retries_do_not_move_downstream_steps_until_the_step_settles(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    db: TestDatabase,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    draft = graph(
        [_retry("a", _policy(2), outcome="fail", retryable=True), _retry("b", None, output="B")],
        [edge("e_ab", "a", "b")],
    )
    run_id = await _start(client, await publish_workflow(client, draft))

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["a"]["status"] == "queued"
    assert steps["b"]["status"] == "pending"
    assert steps["b"]["edge_states"] == {}
    run = await _run(client, run_id)
    assert run["pending_steps"] == 2

    db.advance_time(timedelta(seconds=2))
    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["a"]["status"] == "failed"
    assert steps["b"]["status"] == "upstream_failed"
    assert (await _run(client, run_id))["status"] == "failed"


async def test_exhausted_retries_follow_the_error_edge(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    db: TestDatabase,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    draft = graph(
        [_retry("a", _policy(2), outcome="fail", retryable=True), node("h", "test.echo")],
        [edge("e_err", "a", "h", port="error")],
    )
    run_id = await _start(client, await publish_workflow(client, draft))

    run = await _settle(client, engine_harness, db, run_id)

    assert run["status"] == "succeeded"
    steps = await _steps(client, run_id)
    assert steps["a"]["status"] == "failed"
    assert steps["a"]["handled"] is True
    assert steps["a"]["emitted_port"] == "error"
    assert steps["a"]["error"]["attempt"] == 2
    assert steps["h"]["status"] == "succeeded"


async def test_the_attempts_endpoint_reports_each_attempt_and_is_scoped_to_its_run(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    db: TestDatabase,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    draft = graph([_retry("a", _policy(2), outcome="fail", retryable=True)])
    run_id = await _start(client, await publish_workflow(client, draft))
    other_run_id = await _start(client, await publish_workflow(client, draft, name="Other"))
    step_id = (await _steps(client, run_id))["a"]["id"]

    await _settle(client, engine_harness, db, run_id)

    attempts = await _attempts(client, run_id, step_id)
    first, second = attempts
    assert [a["attempt_no"] for a in attempts] == [1, 2]
    assert first["outcome"] == "retry_scheduled"
    assert first["error_class"] == "scripted_failure"
    assert first["message"] == "scripted failure"
    assert first["finished_at"] is not None
    assert second["outcome"] == "failed"
    assert _parse(second["started_at"]) >= _parse(first["started_at"])

    missing = await client.get(f"{RUNS}/{other_run_id}/steps/{step_id}/attempts")
    assert missing.status_code == 404
