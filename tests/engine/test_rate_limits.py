"""Outbound rate limits and Deferral (ticket 38, spec "Outbound integrations and protection").

A Step whose outbound bucket is empty is deferred back to `queued` at the refill time. No Attempt
begins, the retry budget is untouched, and the Step's `deferrals` counter goes up. Driven through
the HTTP API, run_until_idle and db.advance_time only.

The test node `test.rate_limited` draws on a bucket of 2 tokens that refills at 1 per second.
"""

from datetime import timedelta
from typing import Any

import pytest_asyncio
from httpx import AsyncClient

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import graph, node, publish_workflow

RUNS = "/api/v1/runs"
WORKFLOWS = "/api/v1/workflows"


@pytest_asyncio.fixture(loop_scope="function")
async def editor(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws = await workspace_factory.create()
    return await as_workspace(ws.id, "editor")


def _limited(key: str, bucket: str = "shared", **extra: Any) -> dict[str, Any]:
    step = node(key, "test.rate_limited", bucket=bucket)
    step.update(extra)
    return step


async def _start_run(client: AsyncClient, workflow_id: str) -> str:
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id


async def _steps(client: AsyncClient, run_id: str) -> dict[str, dict[str, Any]]:
    response = await client.get(f"{RUNS}/{run_id}/steps")
    assert response.status_code == 200, response.text
    return {step["node_key"]: step for step in response.json()["items"]}


async def _attempts(client: AsyncClient, run_id: str, step_id: str) -> list[dict[str, Any]]:
    response = await client.get(f"{RUNS}/{run_id}/steps/{step_id}/attempts")
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items


async def _deferred_events(client: AsyncClient, run_id: str) -> list[dict[str, Any]]:
    response = await client.get(f"{RUNS}/{run_id}/events", params={"limit": 100})
    assert response.status_code == 200, response.text
    return [
        event
        for event in response.json()["items"]
        if event["kind"] == "step_status" and event["data"].get("deferred") is True
    ]


async def test_steps_over_an_empty_bucket_are_deferred_with_no_attempt(
    editor: AsyncClient, engine_harness: EngineHarness
) -> None:
    keys = ["a", "b", "c", "d"]
    workflow_id = await publish_workflow(editor, graph([_limited(key) for key in keys]))
    run_id = await _start_run(editor, workflow_id)

    await engine_harness.run_until_idle()

    steps = await _steps(editor, run_id)
    succeeded = [key for key in keys if steps[key]["status"] == "succeeded"]
    deferred = [key for key in keys if steps[key]["status"] == "queued"]
    assert len(succeeded) == 2
    assert len(deferred) == 2
    for key in succeeded:
        assert steps[key]["attempt"] == 1
        assert steps[key]["deferrals"] == 0
    for key in deferred:
        # Deferred, not failed: no Attempt began, so there is no attempt row and no error.
        assert steps[key]["deferrals"] == 1
        assert steps[key]["attempt"] == 0
        assert steps[key]["error"] is None
        assert await _attempts(editor, run_id, steps[key]["id"]) == []
    assert (await editor.get(f"{RUNS}/{run_id}")).json()["status"] == "running"

    events = await _deferred_events(editor, run_id)
    assert len(events) == 2


async def test_deferred_steps_run_once_the_bucket_refills(
    editor: AsyncClient, engine_harness: EngineHarness, db: TestDatabase
) -> None:
    keys = ["a", "b", "c", "d"]
    workflow_id = await publish_workflow(editor, graph([_limited(key) for key in keys]))
    run_id = await _start_run(editor, workflow_id)
    await engine_harness.run_until_idle()

    # One token refills per second: exactly one more deferred Step can take it.
    db.advance_time(timedelta(seconds=1))
    await engine_harness.run_until_idle()
    steps = await _steps(editor, run_id)
    assert sum(step["status"] == "succeeded" for step in steps.values()) == 3
    still_waiting = [key for key in keys if steps[key]["status"] == "queued"]
    assert len(still_waiting) == 1
    assert steps[still_waiting[0]]["deferrals"] == 2
    assert steps[still_waiting[0]]["attempt"] == 0

    db.advance_time(timedelta(seconds=1))
    await engine_harness.run_until_idle()
    run = (await editor.get(f"{RUNS}/{run_id}")).json()
    assert run["status"] == "succeeded"
    steps = await _steps(editor, run_id)
    assert all(steps[key]["status"] == "succeeded" for key in keys)
    assert all(steps[key]["attempt"] == 1 for key in keys)
    # Three deferrals in all: two in the first round, then one more for the Step that waited
    # longest. Every deferred Step that later ran has exactly one Attempt row.
    assert sum(steps[key]["deferrals"] for key in keys) == 3
    for key in keys:
        assert len(await _attempts(editor, run_id, steps[key]["id"])) == 1


async def test_deferrals_do_not_spend_the_retry_budget(
    editor: AsyncClient, engine_harness: EngineHarness, db: TestDatabase
) -> None:
    # Each Step may make only one Attempt. A deferral that counted as an Attempt would fail them.
    one_attempt = {"max_attempts": 1, "base_delay_s": 1.0, "max_delay_s": 1.0}
    keys = ["a", "b", "c"]
    steps_graph = [_limited(key, bucket="tight", retry=one_attempt) for key in keys]
    workflow_id = await publish_workflow(editor, graph(steps_graph))
    run_id = await _start_run(editor, workflow_id)

    for _ in range(3):
        await engine_harness.run_until_idle()
        db.advance_time(timedelta(seconds=1))
    await engine_harness.run_until_idle()

    run = (await editor.get(f"{RUNS}/{run_id}")).json()
    assert run["status"] == "succeeded"
    steps = await _steps(editor, run_id)
    assert all(steps[key]["status"] == "succeeded" for key in keys)
    assert all(steps[key]["attempt"] == 1 for key in keys)
    # Two tokens at the start, then one more at the first refill: the third Step waits once.
    assert sum(steps[key]["deferrals"] for key in keys) == 1


async def test_buckets_are_keyed_per_bucket(
    editor: AsyncClient, engine_harness: EngineHarness
) -> None:
    # Two buckets of two tokens each: four Steps, two per bucket, none has to wait.
    steps_graph = [
        _limited("x1", bucket="x"),
        _limited("x2", bucket="x"),
        _limited("y1", bucket="y"),
        _limited("y2", bucket="y"),
    ]
    workflow_id = await publish_workflow(editor, graph(steps_graph))
    run_id = await _start_run(editor, workflow_id)

    await engine_harness.run_until_idle()

    assert (await editor.get(f"{RUNS}/{run_id}")).json()["status"] == "succeeded"
    steps = await _steps(editor, run_id)
    assert all(step["deferrals"] == 0 for step in steps.values())


async def test_buckets_are_per_workspace(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    first = await as_workspace((await workspace_factory.create()).id, "editor")
    second = await as_workspace((await workspace_factory.create()).id, "editor")
    keys = ["a", "b"]
    first_id = await publish_workflow(first, graph([_limited(key) for key in keys]))
    second_id = await publish_workflow(second, graph([_limited(key) for key in keys]))
    first_run = await _start_run(first, first_id)
    second_run = await _start_run(second, second_id)

    await engine_harness.run_until_idle()

    # Each Workspace has its own bucket, so both Runs get their two tokens.
    for client, run_id in ((first, first_run), (second, second_run)):
        assert (await client.get(f"{RUNS}/{run_id}")).json()["status"] == "succeeded"
        assert all(step["deferrals"] == 0 for step in (await _steps(client, run_id)).values())
