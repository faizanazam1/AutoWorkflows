"""Sub-workflow Node and Child Runs (ticket 51, ADR-0009).

A Sub-workflow Step creates one Child Run of a Body Workflow pinned at publish, suspends, and
resumes with `children_done` when the child finishes. Everything is driven through the HTTP API
and `run_until_idle`; time moves only through db.advance_time / db.set_time.
"""

import asyncio
from datetime import datetime, timedelta
from typing import Any

from httpx import AsyncClient

from tests.faults.support import attempt_outcomes, get_run, steps_by_key
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.engine import EngineHarness, drain
from tests.harness.workflows import edge, graph, node

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
WORKSPACE = "/api/v1/workspace"
ECHO = "test.echo"


def sub(key: str, workflow_id: str, input_value: Any = None) -> dict[str, Any]:
    return node(key, "subworkflow", workflow_id=workflow_id, input=input_value)


async def _client(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws = await workspace_factory.create()
    return await as_workspace(ws.id, "editor")


async def _create(client: AsyncClient, draft: dict[str, Any], name: str) -> str:
    created = await client.post(WORKFLOWS, json={"name": name, "draft": draft})
    assert created.status_code == 201, created.text
    workflow_id: str = created.json()["id"]
    return workflow_id


async def _patch(client: AsyncClient, workflow_id: str, **fields: Any) -> None:
    response = await client.patch(f"{WORKFLOWS}/{workflow_id}", json=fields)
    assert response.status_code == 200, response.text


async def _publish(client: AsyncClient, workflow_id: str) -> None:
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/publish")
    assert response.status_code == 201, response.text


async def _published(
    client: AsyncClient,
    draft: dict[str, Any],
    name: str,
    output_expression: str | None = None,
) -> str:
    workflow_id = await _create(client, draft, name)
    if output_expression is not None:
        await _patch(client, workflow_id, output_expression=output_expression)
    await _publish(client, workflow_id)
    return workflow_id


async def _start(client: AsyncClient, workflow_id: str) -> str:
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id


async def _child_runs(client: AsyncClient, body_id: str) -> list[dict[str, Any]]:
    response = await client.get(f"{WORKFLOWS}/{body_id}/runs")
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return [item for item in items if item["trigger_kind"] == "child"]


async def _publish_error(client: AsyncClient, workflow_id: str) -> list[str]:
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/publish")
    assert response.status_code == 422, response.text
    codes: list[str] = [error["code"] for error in response.json()["errors"]]
    return codes


# ---- the parent resumes with the child's output --------------------------------------------


async def test_a_sub_workflow_step_resumes_with_the_child_output_and_the_child_payload(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    body_id = await _published(
        client,
        graph([node("echo", ECHO)]),
        "Body",
        output_expression="trigger.input.x * 2",
    )
    parent_id = await _published(
        client,
        graph(
            [sub("call", body_id, {"x": 21}), node("after", ECHO)],
            [edge("e", "call", "after")],
        ),
        "Parent",
    )
    run_id = await _start(client, parent_id)

    await engine_harness.run_until_idle()

    run = await get_run(client, run_id)
    assert run["status"] == "succeeded"
    steps = await steps_by_key(client, run_id)
    assert steps["call"]["status"] == "succeeded"
    assert steps["call"]["output"] == 42
    assert steps["after"]["output"]["steps"]["call"]["output"] == 42
    assert await attempt_outcomes(client, run_id, steps["call"]["id"]) == ["suspended", "succeeded"]

    [child] = await _child_runs(client, body_id)
    assert child["parent_run_id"] == run_id
    assert child["parent_step_id"] == steps["call"]["id"]
    assert child["item_index"] == 0
    assert child["status"] == "succeeded"
    assert child["output"] == 42
    # Only the payload the Sub-workflow Step built reaches the child.
    child_run = await get_run(client, child["id"])
    assert child_run["trigger_payload"] == {"item": None, "index": 0, "input": {"x": 21}}


async def test_a_sub_workflow_without_an_output_expression_returns_null(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    body_id = await _published(client, graph([node("out", output="x")]), "Body")
    parent_id = await _published(client, graph([sub("call", body_id)]), "Parent")
    run_id = await _start(client, parent_id)

    await engine_harness.run_until_idle()

    assert (await get_run(client, run_id))["status"] == "succeeded"
    assert (await steps_by_key(client, run_id))["call"]["output"] is None


# ---- child failure ---------------------------------------------------------------------------


async def test_a_failing_child_fails_the_parent_step_as_child_failed_and_takes_its_error_edge(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    failing = node("boom", "test.scripted", outcome="fail", error_class="kaboom")
    body_id = await _published(client, graph([failing]), "Body")
    parent_id = await _published(
        client,
        graph(
            [sub("call", body_id), node("recover", output="handled")],
            [edge("ok", "call", "recover"), edge("err", "call", "recover", port="error")],
        ),
        "Parent",
    )
    run_id = await _start(client, parent_id)

    await engine_harness.run_until_idle()

    run = await get_run(client, run_id)
    assert run["status"] == "succeeded"
    steps = await steps_by_key(client, run_id)
    assert steps["call"]["status"] == "failed"
    assert steps["call"]["handled"] is True
    assert steps["call"]["error"]["error_class"] == "child_failed"
    assert steps["recover"]["status"] == "succeeded"
    [child] = await _child_runs(client, body_id)
    assert child["status"] == "failed"


async def test_an_unhandled_child_failure_fails_the_root_run_and_fires_the_error_workflow_once(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    owner_client = await as_workspace(ws.id, "owner")
    alerts_id = await _published(owner_client, graph([node("alert", output="sent")]), "Alerts")
    enabled = await owner_client.post(f"{WORKFLOWS}/{alerts_id}/enable")
    assert enabled.status_code == 200, enabled.text
    set_alerts = await owner_client.patch(
        WORKSPACE, json={"settings": {"error_workflow_id": alerts_id}}
    )
    assert set_alerts.status_code == 200, set_alerts.text

    failing = node("boom", "test.scripted", outcome="fail")
    body_id = await _published(client, graph([failing]), "Body")
    parent_id = await _published(client, graph([sub("call", body_id)]), "Parent")
    run_id = await _start(client, parent_id)

    await engine_harness.run_until_idle()

    assert (await get_run(client, run_id))["status"] == "failed"
    steps = await steps_by_key(client, run_id)
    assert steps["call"]["error"]["error_class"] == "child_failed"
    alerts_runs = (await owner_client.get(f"{WORKFLOWS}/{alerts_id}/runs")).json()["items"]
    error_runs = [item for item in alerts_runs if item["trigger_kind"] == "error_workflow"]
    # Once, for the root Run. The child's own failure fires nothing.
    assert len(error_runs) == 1


# ---- publish rejections ------------------------------------------------------------------------


async def test_publishing_a_reference_to_a_workflow_in_a_cycle_is_rejected(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    a_id = await _published(client, graph([node("n")]), "A")
    b_id = await _published(client, graph([sub("call", a_id)]), "B")
    await _patch(client, a_id, draft=graph([sub("back", b_id)]))

    assert "body_cycle" in await _publish_error(client, a_id)


async def test_a_workflow_that_references_itself_is_rejected(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    self_id = await _create(client, graph([node("n")]), "Self")
    await _patch(client, self_id, draft=graph([sub("me", self_id)]))

    assert "body_cycle" in await _publish_error(client, self_id)


async def test_a_chain_of_three_body_levels_publishes_and_four_is_rejected(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    level4 = await _published(client, graph([node("leaf")]), "L4")
    level3 = await _published(client, graph([sub("c", level4)]), "L3")
    level2 = await _published(client, graph([sub("c", level3)]), "L2")
    level1 = await _published(client, graph([sub("c", level2)]), "L1")

    # root -> L2 -> L3 -> L4 is three body levels: allowed.
    await _published(client, graph([sub("c", level2)]), "Three levels")
    # root -> L1 -> L2 -> L3 -> L4 is four body levels: rejected.
    root = await _create(client, graph([sub("c", level1)]), "Four levels")
    assert "body_too_deep" in await _publish_error(client, root)


async def test_publishing_a_reference_to_an_archived_workflow_is_rejected(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    body_id = await _published(client, graph([node("n")]), "Body")
    archived = await client.delete(f"{WORKFLOWS}/{body_id}")
    assert archived.status_code == 204, archived.text
    parent = await _create(client, graph([sub("call", body_id)]), "Parent")

    assert "body_archived" in await _publish_error(client, parent)


async def test_publishing_a_reference_to_an_unpublished_workflow_is_rejected(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    draft_only = await _create(client, graph([node("n")]), "Draft only")
    parent = await _create(client, graph([sub("call", draft_only)]), "Parent")

    assert "body_not_published" in await _publish_error(client, parent)


async def test_publishing_a_reference_to_a_missing_workflow_is_rejected(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    missing = "01900000-0000-7000-8000-000000000000"
    parent = await _create(client, graph([sub("call", missing)]), "Parent")

    assert "body_not_found" in await _publish_error(client, parent)


async def test_a_published_parent_keeps_the_body_version_it_pinned(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    body_id = await _published(
        client, graph([node("n", output=1)]), "Body", output_expression="steps.n.output"
    )
    parent_id = await _published(client, graph([sub("call", body_id)]), "Parent")
    # A newer body version does not reach the parent until the parent is published again.
    await _patch(client, body_id, draft=graph([node("n", output=2)]))
    await _publish(client, body_id)

    run_id = await _start(client, parent_id)
    await engine_harness.run_until_idle()

    assert (await steps_by_key(client, run_id))["call"]["output"] == 1
    [child] = await _child_runs(client, body_id)
    body = (await client.get(f"{WORKFLOWS}/{body_id}")).json()
    assert child["workflow_version_id"] != body["active_version_id"]


# ---- deadlines and limits ----------------------------------------------------------------------


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value)


async def test_a_child_deadline_is_the_body_timeout_when_that_is_earlier(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    body_id = await _published(client, graph([node("n")]), "Body")
    await _patch(client, body_id, run_timeout_s=3600)
    parent_id = await _published(client, graph([sub("call", body_id)]), "Parent")
    await _patch(client, parent_id, run_timeout_s=86400)
    run_id = await _start(client, parent_id)

    await engine_harness.run_until_idle()

    [child] = await _child_runs(client, body_id)
    assert _ts(child["deadline_at"]) == _ts(child["started_at"]) + timedelta(seconds=3600)
    assert _ts(child["deadline_at"]) < _ts((await get_run(client, run_id))["deadline_at"])


async def test_a_child_deadline_is_the_parent_deadline_when_that_is_earlier(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    body_id = await _published(client, graph([node("n")]), "Body")
    await _patch(client, body_id, run_timeout_s=3600)
    parent_id = await _published(client, graph([sub("call", body_id)]), "Parent")
    await _patch(client, parent_id, run_timeout_s=600)
    run_id = await _start(client, parent_id)

    await engine_harness.run_until_idle()

    [child] = await _child_runs(client, body_id)
    assert _ts(child["deadline_at"]) == _ts((await get_run(client, run_id))["deadline_at"])


async def test_a_child_ignores_the_body_concurrency_cap(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    body_id = await _published(client, graph([node("wait", "delay", duration_s=3600)]), "Body")
    await _patch(client, body_id, max_concurrent_runs=1, on_limit="drop")
    # A root Run of the body takes its only slot and keeps it.
    await _start(client, body_id)
    parent_id = await _published(client, graph([sub("call", body_id)]), "Parent")
    run_id = await _start(client, parent_id)

    await engine_harness.run_until_idle()
    assert (await steps_by_key(client, run_id))["call"]["status"] == "waiting"

    assert len(await _child_runs(client, body_id)) == 1


async def test_a_running_child_does_not_take_a_root_runs_slot_of_the_body(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """Only Root Runs count against `max_concurrent_runs`. A Child Run that is still running
    holds no slot, so a manual Root Run of the capped body is admitted at once."""
    client = await _client(workspace_factory, as_workspace)
    body_id = await _published(client, graph([node("wait", "delay", duration_s=3600)]), "Body")
    await _patch(client, body_id, max_concurrent_runs=1, on_limit="queue")
    parent_id = await _published(client, graph([sub("call", body_id)]), "Parent")
    await _start(client, parent_id)
    await engine_harness.run_until_idle()
    [child] = await _child_runs(client, body_id)
    assert child["status"] == "running"

    root_id = await _start(client, body_id)

    assert (await get_run(client, root_id))["status"] == "running"


# ---- lock order under concurrent child finishes -------------------------------------------------


async def test_two_parents_whose_children_finish_concurrently_both_succeed(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """Two workers finish children of two parents at once. Child -> parent locking keeps this
    from deadlocking; both parents must resume and succeed."""
    client = await _client(workspace_factory, as_workspace)
    body_id = await _published(client, graph([node("a"), node("b", output=1)]), "Body")
    parents = [
        await _published(client, graph([sub("call", body_id)]), f"Parent {index}")
        for index in range(2)
    ]
    run_ids = [await _start(client, parent) for parent in parents]
    second = engine_harness.new_worker("second")

    for _ in range(3):
        await asyncio.gather(drain(engine_harness.worker), drain(second))

    for run_id in run_ids:
        assert (await get_run(client, run_id))["status"] == "succeeded"


async def test_an_output_expression_that_does_not_parse_is_refused_on_save(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    workflow_id = await _create(client, graph([node("n")]), "Workflow")

    response = await client.patch(
        f"{WORKFLOWS}/{workflow_id}", json={"output_expression": "trigger.("}
    )

    assert response.status_code == 422, response.text
    assert response.json()["errors"][0]["path"] == "/output_expression"


async def test_an_output_expression_that_fails_to_evaluate_fails_the_run(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    # A string plus a number is an evaluation error, so the Run cannot produce its output.
    workflow_id = await _published(
        client, graph([node("n", output=1)]), "Workflow", output_expression='"a" + 1'
    )
    run_id = await _start(client, workflow_id)

    await engine_harness.run_until_idle()

    run = await get_run(client, run_id)
    assert run["status"] == "failed"
    assert run["failure_reason"] == "output_failed"
    assert run["output"] is None
