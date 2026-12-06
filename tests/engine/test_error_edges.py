"""Error edges: handled and unhandled failures, end to end (ticket 21, ADR-0003).

Every test builds a Workflow through the API and runs it with `run_until_idle`. A failing Step
with an `error` Edge is handled: it emits {error_class, message, attempt} on `error`, its output
is that same object, and the Run can still succeed. Without an `error` Edge the failure is
unhandled and fails the Run. Downstream Steps read the error object as steps.<key>.output.
"""

from typing import Any

from httpx import AsyncClient

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.engine import EngineHarness
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"

ERROR_OBJECT = {"error_class": "boom", "message": "scripted failure", "attempt": 1}


async def _start(client: AsyncClient, workflow_id: str) -> str:
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}})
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


async def test_handled_failure_routes_the_error_and_the_run_succeeds(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [
            node("a", outcome="fail", error_class="boom"),
            node("b", output="B"),
            node("h", "test.echo"),
        ],
        [edge("e_ab", "a", "b"), edge("e_err", "a", "h", port="error")],
    )
    run_id = await _start(client, await publish_workflow(client, draft))

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["a"]["status"] == "failed"
    assert steps["a"]["handled"] is True
    assert steps["a"]["emitted_port"] == "error"
    assert steps["a"]["error"] == ERROR_OBJECT
    assert steps["a"]["output"] == ERROR_OBJECT
    assert steps["a"]["edge_states"] == {}
    assert steps["h"]["edge_states"] == {"e_err": "fired"}
    assert steps["h"]["status"] == "succeeded"
    assert steps["h"]["output"]["steps"]["a"]["output"]["message"] == "scripted failure"
    assert steps["h"]["output"]["steps"]["a"]["output"]["error_class"] == "boom"
    assert steps["b"]["status"] == "skipped"
    assert steps["b"]["edge_states"] == {"e_ab": "skipped"}

    run = await _run(client, run_id)
    assert run["status"] == "succeeded"
    assert run["failure_reason"] is None
    assert run["pending_steps"] == 0


async def test_handled_failure_emits_a_step_status_event_marked_handled(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [node("a", outcome="fail"), node("h", output="H")],
        [edge("e_err", "a", "h", port="error")],
    )
    run_id = await _start(client, await publish_workflow(client, draft))

    await engine_harness.run_until_idle()

    response = await client.get(f"{RUNS}/{run_id}/events", params={"limit": "500"})
    assert response.status_code == 200, response.text
    failed = [
        event
        for event in response.json()["items"]
        if event["kind"] == "step_status"
        and event["node_key"] == "a"
        and event["data"].get("status") == "failed"
    ]
    assert len(failed) == 1
    assert failed[0]["data"]["handled"] is True


async def test_unhandled_failure_without_an_error_edge_fails_the_run(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [node("a", outcome="fail", error_class="boom"), node("b", output="B")],
        [edge("e_ab", "a", "b")],
    )
    run_id = await _start(client, await publish_workflow(client, draft))

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["a"]["status"] == "failed"
    assert steps["a"]["handled"] is False
    assert steps["a"]["emitted_port"] is None
    assert steps["a"]["output"] is None
    assert steps["a"]["error"] == ERROR_OBJECT
    assert steps["b"]["status"] == "upstream_failed"
    assert steps["b"]["edge_states"] == {"e_ab": "upstream_failed"}
    run = await _run(client, run_id)
    assert run["status"] == "failed"
    assert run["failure_reason"] == "step_failed"


async def test_a_failing_handler_is_an_unhandled_failure_and_fails_the_run(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [node("a", outcome="fail"), node("h", outcome="fail")],
        [edge("e_err", "a", "h", port="error")],
    )
    run_id = await _start(client, await publish_workflow(client, draft))

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["a"]["handled"] is True
    assert steps["h"]["status"] == "failed"
    assert steps["h"]["handled"] is False
    assert (await _run(client, run_id))["status"] == "failed"


async def test_error_edge_of_a_successful_step_is_skipped_and_the_run_succeeds(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [node("a", output="A"), node("h", output="H")],
        [edge("e_err", "a", "h", port="error")],
    )
    run_id = await _start(client, await publish_workflow(client, draft))

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["a"]["handled"] is None
    assert steps["h"]["status"] == "skipped"
    assert steps["h"]["edge_states"] == {"e_err": "skipped"}
    assert (await _run(client, run_id))["status"] == "succeeded"


async def test_merge_after_a_handled_failure_runs(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """The handler feeds a merge with the default rule, alongside an independent branch."""
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [
            node("a", outcome="fail"),
            node("h", output="H"),
            node("b", output="B"),
            node("m", "test.echo"),
        ],
        [
            edge("e_err", "a", "h", port="error"),
            edge("e_hm", "h", "m"),
            edge("e_bm", "b", "m"),
        ],
    )
    run_id = await _start(client, await publish_workflow(client, draft))

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["m"]["edge_states"] == {"e_hm": "fired", "e_bm": "fired"}
    assert steps["m"]["status"] == "succeeded"
    assert (await _run(client, run_id))["status"] == "succeeded"
