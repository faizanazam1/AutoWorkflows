"""The Condition Node and branch merging, driven through the API and `run_until_idle`.

A Condition emits `true` or `false`; the Steps on the branch not taken are Skipped, and a merge
Step under the default trigger rule runs after whichever branch ran.
"""

from typing import Any

import pytest
from httpx import AsyncClient

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.engine import EngineHarness
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"


async def _start(client: AsyncClient, workflow_id: str, payload: Any) -> str:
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


def _branching(expression: str) -> dict[str, Any]:
    """Condition `c` with a true-branch Step `t` and a false-branch Step `f`."""
    return graph(
        [
            node("c", "condition", expression=expression),
            node("t", output="T"),
            node("f", output="F"),
        ],
        [edge("e_t", "c", "t", port="true"), edge("e_f", "c", "f", port="false")],
    )


# ---- branching ------------------------------------------------------------------------------


async def test_a_true_condition_runs_the_true_branch_and_skips_the_false_branch(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(client, _branching("trigger.amount > 100"))
    run_id = await _start(client, workflow_id, {"amount": 150})

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["c"]["status"] == "succeeded"
    assert steps["c"]["emitted_port"] == "true"
    assert steps["c"]["output"] == {"result": True}
    assert steps["t"]["status"] == "succeeded"
    assert steps["f"]["status"] == "skipped"
    assert steps["f"]["edge_states"] == {"e_f": "skipped"}
    assert (await _run(client, run_id))["status"] == "succeeded"


async def test_a_false_condition_runs_the_false_branch_and_skips_the_true_branch(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(client, _branching("trigger.amount > 100"))
    run_id = await _start(client, workflow_id, {"amount": 50})

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["c"]["emitted_port"] == "false"
    assert steps["c"]["output"] == {"result": False}
    assert steps["t"]["status"] == "skipped"
    assert steps["t"]["edge_states"] == {"e_t": "skipped"}
    assert steps["f"]["status"] == "succeeded"
    assert (await _run(client, run_id))["status"] == "succeeded"


# ---- truthiness, by JSONata's own rules -----------------------------------------------------

TRUTHINESS: list[tuple[str, dict[str, Any], bool]] = [
    ("empty_string", {"v": ""}, False),
    ("non_empty_string", {"v": "x"}, True),
    ("zero", {"v": 0}, False),
    ("non_zero", {"v": 7}, True),
    ("empty_array", {"v": []}, False),
    ("non_empty_array", {"v": [1]}, True),
    ("empty_object", {"v": {}}, False),
    ("non_empty_object", {"v": {"k": 1}}, True),
    ("null", {"v": None}, False),
    ("missing_path", {}, False),
]


@pytest.mark.parametrize(
    "payload,expected",
    [(p, e) for _, p, e in TRUTHINESS],
    ids=[name for name, _, _ in TRUTHINESS],
)
async def test_the_condition_follows_jsonata_truthiness(
    payload: dict[str, Any],
    expected: bool,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(client, _branching("trigger.v"))
    run_id = await _start(client, workflow_id, payload)

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["c"]["output"] == {"result": expected}
    assert steps["c"]["emitted_port"] == ("true" if expected else "false")
    assert (await _run(client, run_id))["status"] == "succeeded"


# ---- diamond: Condition -> A / B -> merge ---------------------------------------------------


# A Step that never ran reads as null (story 34). Per the spec, `??` defaults a missing value and
# `?:` a null one, so the merge uses `?:`; the truthiness form covers the same merge.
ELVIS = "steps.a.output ?: steps.b.output"
TRUTHY = "steps.a.output ? steps.a.output : steps.b.output"


def _diamond(merge_expression: str) -> dict[str, Any]:
    return graph(
        [
            node("c", "condition", expression="trigger.amount > 100"),
            node("a", output="A"),
            node("b", output="B"),
            node("m", "transform", expression=merge_expression),
        ],
        [
            edge("e_ca", "c", "a", port="true"),
            edge("e_cb", "c", "b", port="false"),
            edge("e_am", "a", "m"),
            edge("e_bm", "b", "m"),
        ],
    )


@pytest.mark.parametrize(
    "merge_expression,amount,taken,untaken",
    [
        pytest.param(ELVIS, 150, "a", "b", id="elvis-true_branch"),
        pytest.param(ELVIS, 50, "b", "a", id="elvis-false_branch"),
        pytest.param(TRUTHY, 150, "a", "b", id="truthy-true_branch"),
        pytest.param(TRUTHY, 50, "b", "a", id="truthy-false_branch"),
    ],
)
async def test_the_merge_after_a_diamond_outputs_whichever_branch_ran(
    merge_expression: str,
    amount: int,
    taken: str,
    untaken: str,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(client, _diamond(merge_expression))
    run_id = await _start(client, workflow_id, {"amount": amount})

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps[taken]["status"] == "succeeded"
    assert steps[untaken]["status"] == "skipped"
    merge = steps["m"]
    assert merge["status"] == "succeeded"
    assert merge["output"] == steps[taken]["output"]
    assert merge["output"] == ("A" if taken == "a" else "B")
    assert (await _run(client, run_id))["status"] == "succeeded"


# ---- failure --------------------------------------------------------------------------------


async def test_an_expression_error_fails_the_condition_fatally(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    # Comparing a number with a string is a JSONata type error.
    workflow_id = await publish_workflow(client, _branching('trigger.amount > "x"'))
    run_id = await _start(client, workflow_id, {"amount": 150})

    await engine_harness.run_until_idle()

    assert (await _run(client, run_id))["status"] == "failed"
    step = (await _steps(client, run_id))["c"]
    assert step["status"] == "failed"
    assert step["attempt"] == 1
    assert step["error"]["error_class"] == "expression_error"
    assert step["error"]["attempt"] == 1


# ---- graph validation -----------------------------------------------------------------------


async def test_a_condition_edge_from_the_main_port_is_rejected(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [
            node("c", "condition", expression="trigger.amount > 100"),
            node("t", output="T"),
        ],
        [edge("e1", "c", "t", port="main")],
    )

    response = await client.post(WORKFLOWS, json={"name": "Bad port", "draft": draft})

    # Saved so the author can fix it. Publishing it is refused (see test_workflow_versions).
    assert response.status_code == 201, response.text
    invalid = [e for e in response.json()["draft_issues"] if e["code"] == "invalid_port"]
    assert len(invalid) == 1
    assert invalid[0]["edge_id"] == "e1"
