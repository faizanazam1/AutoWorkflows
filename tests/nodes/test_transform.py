"""The Transform Node and template resolution, driven through the API and `run_until_idle`.

Transform reads its Expression over {trigger, steps}. Template resolution is observed through the
input stored on each Step and through the fatal failures it can produce.
"""

from typing import Any

from httpx import AsyncClient

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.engine import EngineHarness
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
ITEMS = {"items": [{"price": 2}, {"price": 3}], "name": "Ada", "n": 3}


async def _start(client: AsyncClient, workflow_id: str, payload: Any = ITEMS) -> str:
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": payload})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id


async def _run(client: AsyncClient, run_id: str) -> dict[str, Any]:
    response = await client.get(f"/api/v1/runs/{run_id}")
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def _steps(client: AsyncClient, run_id: str) -> dict[str, dict[str, Any]]:
    response = await client.get(f"/api/v1/runs/{run_id}/steps")
    assert response.status_code == 200, response.text
    return {step["node_key"]: step for step in response.json()["items"]}


def _transform(key: str, expression: str, **extra: Any) -> dict[str, Any]:
    return {**node(key, "transform", expression=expression), **extra}


# ---- Transform -------------------------------------------------------------------------------


async def test_transform_completes_with_its_expression_over_the_trigger(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    expression = '{"total": $sum(trigger.items.price)}'
    workflow_id = await publish_workflow(client, graph([_transform("t", expression)]))
    run_id = await _start(client, workflow_id)

    await engine_harness.run_until_idle()

    assert (await _run(client, run_id))["status"] == "succeeded"
    step = (await _steps(client, run_id))["t"]
    assert step["status"] == "succeeded"
    assert step["output"] == {"total": 5}
    assert step["input"] == {"expression": expression}


async def test_a_downstream_transform_reads_the_upstream_output(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [
            _transform("a", '{"total": $sum(trigger.items.price)}'),
            _transform("b", "steps.a.output.total * 2"),
        ],
        [edge("e_ab", "a", "b")],
    )
    workflow_id = await publish_workflow(client, draft)
    run_id = await _start(client, workflow_id)

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert (await _run(client, run_id))["status"] == "succeeded"
    assert steps["b"]["output"] == 10


async def test_an_expression_error_fails_the_step_fatally_with_one_attempt(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(client, graph([_transform("t", '$number("x")')]))
    run_id = await _start(client, workflow_id)

    await engine_harness.run_until_idle()

    assert (await _run(client, run_id))["status"] == "failed"
    step = (await _steps(client, run_id))["t"]
    assert step["status"] == "failed"
    assert step["attempt"] == 1
    assert step["error"]["error_class"] == "expression_error"
    assert "x" in step["error"]["message"]
    assert step["error"]["attempt"] == 1


async def test_an_output_over_256_kb_fails_with_output_too_large(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(
        client, graph([_transform("big", '$pad("", 300000, "x")')])
    )
    run_id = await _start(client, workflow_id)

    await engine_harness.run_until_idle()

    assert (await _run(client, run_id))["status"] == "failed"
    step = (await _steps(client, run_id))["big"]
    assert step["status"] == "failed"
    assert step["output"] is None
    assert step["error"]["error_class"] == "output_too_large"
    assert step["error"]["message"] == "Step output is 300002 bytes; the limit is 262144"
    assert step["attempt"] == 1


async def test_an_output_under_256_kb_is_stored(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(client, graph([_transform("ok", '$pad("", 200000, "x")')]))
    run_id = await _start(client, workflow_id)

    await engine_harness.run_until_idle()

    step = (await _steps(client, run_id))["ok"]
    assert step["status"] == "succeeded"
    assert len(step["output"]) == 200000


async def test_a_skipped_step_reads_as_null_in_a_downstream_transform(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """a emits `alt`, so skipped_one is skipped. t runs under all_done and reads its output."""
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [
            node("a", port="alt", output="A"),
            node("skipped_one", output="S"),
            _transform(
                "t",
                '{"v": steps.skipped_one.output}',
                trigger_rule="all_done",
            ),
        ],
        [
            edge("e_a_skipped", "a", "skipped_one", port="main"),
            edge("e_a_t", "a", "t", port="alt"),
            edge("e_skipped_t", "skipped_one", "t", port="main"),
        ],
    )
    workflow_id = await publish_workflow(client, draft)
    run_id = await _start(client, workflow_id)

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["skipped_one"]["status"] == "skipped"
    assert steps["t"]["status"] == "succeeded"
    assert steps["t"]["output"] == {"v": None}
    assert (await _run(client, run_id))["status"] == "succeeded"


# ---- template resolution ---------------------------------------------------------------------


async def test_templates_resolve_before_execute_and_the_resolved_input_is_stored(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    params = {"msg": "Hello {{ trigger.name }}", "n": "{{ trigger.n }}"}
    workflow_id = await publish_workflow(client, graph([node("a", params=params)]))
    run_id = await _start(client, workflow_id)

    await engine_harness.run_until_idle()

    step = (await _steps(client, run_id))["a"]
    assert step["status"] == "succeeded"
    assert step["input"] == {"params": {"msg": "Hello Ada", "n": 3}}


async def test_an_undefined_template_in_interpolation_fails_naming_the_path(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    params = {"msg": "Hi {{ trigger.missing }}!"}
    workflow_id = await publish_workflow(client, graph([node("a", params=params)]))
    run_id = await _start(client, workflow_id)

    await engine_harness.run_until_idle()

    assert (await _run(client, run_id))["status"] == "failed"
    step = (await _steps(client, run_id))["a"]
    assert step["status"] == "failed"
    assert step["attempt"] == 1
    assert step["error"]["error_class"] == "template_undefined"
    assert "/params/msg" in step["error"]["message"]
    # Resolution failed, so the raw config is what the Step stored.
    assert step["input"] == {"params": params}
