"""Error workflow firing (ticket 29, spec "Error workflow"): when a Root Run finishes failed, the
same transaction starts one Run of the Workspace's error workflow, keyed error:{run_id}.

Everything goes through the HTTP API, and the engine runs in-process with run_until_idle.
"""

import asyncio
from datetime import datetime
from typing import Any

from httpx import AsyncClient

from autoworkflows.nodes.sdk import Fail, NodeResult, StepContext
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.engine import EngineHarness, drain
from tests.harness.nodes import HookNode
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
WORKSPACE = "/api/v1/workspace"
PUBLIC_BASE_URL = "http://localhost:8000"


def hook_node(key: str) -> dict[str, Any]:
    return node(key, HookNode.type)


async def _set_error_workflow(owner: AsyncClient, workflow_id: str | None) -> None:
    response = await owner.patch(WORKSPACE, json={"settings": {"error_workflow_id": workflow_id}})
    assert response.status_code == 200, response.text


async def _start(client: AsyncClient, workflow_id: str, **extra: Any) -> str:
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}, **extra})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id


async def _run(client: AsyncClient, run_id: str) -> dict[str, Any]:
    response = await client.get(f"{RUNS}/{run_id}")
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def _runs_of(client: AsyncClient, workflow_id: str) -> list[dict[str, Any]]:
    response = await client.get(f"{WORKFLOWS}/{workflow_id}/runs")
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items


async def _published_error_workflow(owner: AsyncClient, name: str = "Alerts") -> str:
    """A succeeding Workflow, enabled, so it can receive Error runs."""
    workflow_id = await publish_workflow(owner, graph([node("alert", output="sent")]), name=name)
    response = await owner.post(f"{WORKFLOWS}/{workflow_id}/enable")
    assert response.status_code == 200, response.text
    return workflow_id


async def _failing_workflow(owner: AsyncClient, name: str = "Failing") -> str:
    return await publish_workflow(
        owner, graph([node("a", outcome="fail", error_class="boom")]), name=name
    )


async def _warnings(client: AsyncClient, run_id: str) -> list[str]:
    events = (await client.get(f"/api/v1/runs/{run_id}/events")).json()["items"]
    return [
        event["data"]["message"]
        for event in events
        if event["kind"] == "log" and event["data"].get("level") == "warning"
    ]


async def test_failed_root_run_fires_the_error_workflow_once_with_the_spec_payload(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)
    alerts_id = await _published_error_workflow(owner)
    failing_id = await _failing_workflow(owner)
    await _set_error_workflow(owner, alerts_id)

    run_id = await _start(owner, failing_id)
    await engine_harness.run_until_idle()

    failed = await _run(owner, run_id)
    assert failed["status"] == "failed"
    fired = await _runs_of(owner, alerts_id)
    assert len(fired) == 1
    error_run = fired[0]
    assert error_run["trigger_kind"] == "error_workflow"
    assert error_run["status"] == "succeeded"
    payload = dict(error_run["trigger_payload"])
    # The same instant as the Run's own finished_at, in ISO 8601 (the API writes it with "Z").
    assert datetime.fromisoformat(payload.pop("finished_at")) == datetime.fromisoformat(
        failed["finished_at"]
    )
    assert payload == {
        "run_id": run_id,
        "workflow": {"id": failing_id, "name": "Failing", "version": 1},
        "failure_reason": "step_failed",
        "failed_steps": [{"key": "a", "error_class": "boom", "message": "scripted failure"}],
        "run_url": f"{PUBLIC_BASE_URL}/runs/{run_id}",
    }

    # The key is error:{run_id}: starting a manual Run with it returns the Run already made.
    repeat = await owner.post(
        f"{WORKFLOWS}/{alerts_id}/runs",
        json={"payload": {}, "idempotency_key": f"error:{run_id}"},
    )
    assert repeat.status_code == 200, repeat.text
    assert repeat.json()["id"] == error_run["id"]

    # Draining again creates nothing more.
    await engine_harness.run_until_idle()
    assert len(await _runs_of(owner, alerts_id)) == 1


async def test_failed_steps_list_only_the_unhandled_failures(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)
    alerts_id = await _published_error_workflow(owner)
    # "a" fails but is handled by its error edge; "b" is an unhandled failure that fails the Run.
    draft = graph(
        [
            node("a", outcome="fail", error_class="soft"),
            node("h", "test.echo"),
            node("b", outcome="fail", error_class="hard"),
        ],
        [edge("e_err", "a", "h", port="error")],
    )
    failing_id = await publish_workflow(owner, draft, name="Mixed")
    await _set_error_workflow(owner, alerts_id)

    run_id = await _start(owner, failing_id)
    await engine_harness.run_until_idle()

    assert (await _run(owner, run_id))["status"] == "failed"
    [error_run] = await _runs_of(owner, alerts_id)
    assert error_run["trigger_payload"]["failed_steps"] == [
        {"key": "b", "error_class": "hard", "message": "scripted failure"}
    ]


async def test_a_succeeded_run_does_not_fire(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)
    alerts_id = await _published_error_workflow(owner)
    healthy_id = await publish_workflow(owner, graph([node("a")]), name="Healthy")
    await _set_error_workflow(owner, alerts_id)

    run_id = await _start(owner, healthy_id)
    await engine_harness.run_until_idle()

    assert (await _run(owner, run_id))["status"] == "succeeded"
    assert await _runs_of(owner, alerts_id) == []


async def test_a_failing_error_workflow_run_does_not_fire_itself(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)
    # The error workflow itself fails, so its Run fails with trigger_kind error_workflow.
    alerts_id = await _failing_workflow(owner, name="Broken alerts")
    assert (await owner.post(f"{WORKFLOWS}/{alerts_id}/enable")).status_code == 200
    failing_id = await _failing_workflow(owner)
    await _set_error_workflow(owner, alerts_id)

    run_id = await _start(owner, failing_id)
    await engine_harness.run_until_idle()

    assert (await _run(owner, run_id))["status"] == "failed"
    [error_run] = await _runs_of(owner, alerts_id)
    assert error_run["trigger_kind"] == "error_workflow"
    assert error_run["status"] == "failed"
    # Its own failure fired nothing: still exactly one Run of the error workflow.
    assert len(await _runs_of(owner, alerts_id)) == 1


async def test_a_failed_manual_run_of_the_error_workflow_does_not_fire_itself(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)
    alerts_id = await _failing_workflow(owner, name="Self-failing alerts")
    assert (await owner.post(f"{WORKFLOWS}/{alerts_id}/enable")).status_code == 200
    await _set_error_workflow(owner, alerts_id)

    run_id = await _start(owner, alerts_id)
    await engine_harness.run_until_idle()

    assert (await _run(owner, run_id))["status"] == "failed"
    assert [item["id"] for item in await _runs_of(owner, alerts_id)] == [run_id]


async def test_a_disabled_error_workflow_is_skipped_and_the_run_still_fails(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)
    # Published but never enabled.
    alerts_id = await publish_workflow(owner, graph([node("alert")]), name="Disabled alerts")
    failing_id = await _failing_workflow(owner)
    await _set_error_workflow(owner, alerts_id)

    run_id = await _start(owner, failing_id)
    await engine_harness.run_until_idle()

    assert (await _run(owner, run_id))["status"] == "failed"
    assert await _runs_of(owner, alerts_id) == []
    assert any("error workflow" in message for message in await _warnings(owner, run_id))


async def test_an_archived_error_workflow_is_skipped(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)
    alerts_id = await _published_error_workflow(owner)
    failing_id = await _failing_workflow(owner)
    await _set_error_workflow(owner, alerts_id)
    assert (await owner.delete(f"{WORKFLOWS}/{alerts_id}")).status_code == 204

    run_id = await _start(owner, failing_id)
    await engine_harness.run_until_idle()

    assert (await _run(owner, run_id))["status"] == "failed"
    assert await _runs_of(owner, alerts_id) == []
    assert any("error workflow" in message for message in await _warnings(owner, run_id))


async def test_a_cancelled_run_does_not_fire(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """A Run cancelled while its executor runs does not fire the error workflow, even though the
    executor then returns a failure: that completion is fenced on the lease the cancel revoked,
    so the Run never finishes `failed`."""
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)
    alerts_id = await _published_error_workflow(owner)
    await _set_error_workflow(owner, alerts_id)
    blocking_id = await publish_workflow(owner, graph([hook_node("a")]), name="Blocking")
    started = asyncio.Event()
    release = asyncio.Event()

    async def hook(ctx: StepContext) -> NodeResult:
        started.set()
        await release.wait()
        return Fail("boom", "failed after the cancel", retryable=False)

    run_id = await _start(owner, blocking_id)
    HookNode.hook = hook
    worker = asyncio.create_task(drain(engine_harness.worker))
    try:
        await asyncio.wait_for(started.wait(), 5)
        cancelled = await owner.post(f"{RUNS}/{run_id}/cancel")
        assert cancelled.status_code == 200, cancelled.text
        release.set()
        await asyncio.wait_for(worker, 5)
    finally:
        HookNode.hook = None

    assert (await _run(owner, run_id))["status"] == "cancelled"
    assert await _runs_of(owner, alerts_id) == []
