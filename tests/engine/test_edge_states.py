"""Edge states, ports and trigger rules, end to end (ticket 19, ADR-0003).

Every test builds a Workflow through the API, runs it with `run_until_idle` (or stepped
`run_once` calls) and reads the outcome back through `GET /runs/{id}` and `GET /runs/{id}/steps`.
Scripted Nodes choose each Step's outcome: `outcome="fail"` fails it, `port=...` picks the port
it emits, `output=...` is its output.
"""

import asyncio
from datetime import datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
TERMINAL = frozenset(("succeeded", "failed", "skipped", "upstream_failed", "cancelled"))

FIRED = "fired"
SKIPPED = "skipped"
UPSTREAM_FAILED = "upstream_failed"


async def _start(client: AsyncClient, workflow_id: str) -> str:
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}})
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


def _with_rule(step: dict[str, Any], rule: str) -> dict[str, Any]:
    return {**step, "trigger_rule": rule}


# ---- ports ----------------------------------------------------------------------------------


async def test_emitting_alt_fires_alt_edges_and_skips_main_edges(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [node("a", port="alt"), node("b", output="B"), node("c", output="C")],
        [edge("e1", "a", "b", port="alt"), edge("e2", "a", "c", port="main")],
    )
    run_id = await _start(client, await publish_workflow(client, draft))

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["a"]["status"] == "succeeded"
    assert steps["a"]["emitted_port"] == "alt"
    assert steps["b"]["status"] == "succeeded"
    assert steps["b"]["edge_states"] == {"e1": "fired"}
    assert steps["c"]["status"] == "skipped"
    assert steps["c"]["edge_states"] == {"e2": "skipped"}
    assert (await _run(client, run_id))["status"] == "succeeded"


# ---- trigger rules over a 2-input merge -----------------------------------------------------

# Each incoming Edge of the merge is made by a root Step, in one of three ways:
#   F  the root emits `main`, so its Edge to the merge fires
#   S  the root emits `alt`, so its Edge to the merge (on `main`) is skipped
#   U  the root fails, unhandled, so its Edge is upstream_failed
F, S, U = "F", "S", "U"
COMBOS: list[tuple[str, str]] = [(F, F), (F, S), (S, S), (F, U), (S, U)]
_EDGE_STATE_FOR_KIND = {F: FIRED, S: SKIPPED, U: UPSTREAM_FAILED}

# The merge Step's status per trigger rule and input combo, written out from the rule
# definitions in docs/agents/engine-design.md ("Propagation").
EXPECTED_MERGE: dict[str, dict[tuple[str, str], str]] = {
    "none_failed_min_one_success": {
        (F, F): "succeeded",
        (F, S): "succeeded",
        (S, S): "skipped",
        (F, U): "upstream_failed",
        (S, U): "upstream_failed",
    },
    "all_success": {
        (F, F): "succeeded",
        (F, S): "skipped",
        (S, S): "skipped",
        (F, U): "upstream_failed",
        (S, U): "upstream_failed",
    },
    "all_done": {
        (F, F): "succeeded",
        (F, S): "succeeded",
        (S, S): "succeeded",
        (F, U): "succeeded",
        (S, U): "succeeded",
    },
    "one_success": {
        (F, F): "succeeded",
        (F, S): "succeeded",
        (S, S): "skipped",
        (F, U): "succeeded",
        (S, U): "upstream_failed",
    },
}


def _input_node(key: str, kind: str) -> dict[str, Any]:
    if kind == F:
        return node(key, output=key)
    if kind == S:
        return node(key, port="alt", output=key)
    return node(key, outcome="fail")


@pytest.mark.parametrize("rule", list(EXPECTED_MERGE))
@pytest.mark.parametrize("combo", COMBOS, ids=lambda c: "".join(c))
async def test_trigger_rule_decides_the_merge_for_each_input_combination(
    rule: str,
    combo: tuple[str, str],
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    left, right = combo
    draft = graph(
        [
            _input_node("x", left),
            _input_node("y", right),
            _with_rule(node("m", output="M"), rule),
        ],
        [edge("e_x", "x", "m"), edge("e_y", "y", "m")],
    )
    run_id = await _start(client, await publish_workflow(client, draft))

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    merge = steps["m"]
    assert merge["status"] == EXPECTED_MERGE[rule][combo], (rule, combo)
    assert merge["edge_states"] == {
        "e_x": _EDGE_STATE_FOR_KIND[left],
        "e_y": _EDGE_STATE_FOR_KIND[right],
    }
    assert merge["attempt"] == (1 if merge["status"] == "succeeded" else 0)
    # A failing input makes the Run fail; the merge's own status does not change that.
    expected_run = "failed" if U in combo else "succeeded"
    run = await _run(client, run_id)
    assert run["status"] == expected_run
    assert run["pending_steps"] == 0


# ---- spread ---------------------------------------------------------------------------------


async def test_skipped_spreads_down_a_chain_of_three(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [
            node("root", port="alt"),
            node("s1", output=1),
            node("s2", output=2),
            node("s3", output=3),
        ],
        [edge("e1", "root", "s1"), edge("e2", "s1", "s2"), edge("e3", "s2", "s3")],
    )
    run_id = await _start(client, await publish_workflow(client, draft))

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["root"]["status"] == "succeeded"
    assert steps["s1"]["edge_states"] == {"e1": "skipped"}
    assert steps["s2"]["edge_states"] == {"e2": "skipped"}
    assert steps["s3"]["edge_states"] == {"e3": "skipped"}
    for key in ("s1", "s2", "s3"):
        assert steps[key]["status"] == "skipped", key
        assert steps[key]["attempt"] == 0, key
    run = await _run(client, run_id)
    assert run["status"] == "succeeded"
    assert run["pending_steps"] == 0


async def test_upstream_failed_spreads_down_a_chain_of_three(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [
            node("root", outcome="fail"),
            node("s1", output=1),
            node("s2", output=2),
            node("s3", output=3),
        ],
        [edge("e1", "root", "s1"), edge("e2", "s1", "s2"), edge("e3", "s2", "s3")],
    )
    run_id = await _start(client, await publish_workflow(client, draft))

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["root"]["status"] == "failed"
    assert steps["s1"]["edge_states"] == {"e1": "upstream_failed"}
    assert steps["s2"]["edge_states"] == {"e2": "upstream_failed"}
    assert steps["s3"]["edge_states"] == {"e3": "upstream_failed"}
    for key in ("s1", "s2", "s3"):
        assert steps[key]["status"] == "upstream_failed", key
        assert steps[key]["attempt"] == 0, key
    assert (await _run(client, run_id))["status"] == "failed"


async def test_all_done_after_an_upstream_failed_chain_still_runs(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [
            node("root", outcome="fail"),
            node("s1", output=1),
            node("s2", output=2),
            _with_rule(node("cleanup", output="CLEAN"), "all_done"),
        ],
        [
            edge("e1", "root", "s1"),
            edge("e2", "s1", "s2"),
            edge("e3", "s2", "cleanup"),
        ],
    )
    run_id = await _start(client, await publish_workflow(client, draft))

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["s2"]["status"] == "upstream_failed"
    assert steps["cleanup"]["status"] == "succeeded"
    assert steps["cleanup"]["output"] == "CLEAN"
    assert steps["cleanup"]["edge_states"] == {"e3": "upstream_failed"}
    assert (await _run(client, run_id))["status"] == "failed"


# ---- unhandled failure and finalization -----------------------------------------------------


async def test_independent_branch_finishes_and_the_run_fails_only_when_everything_is_terminal(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [
            node("root"),
            node("bad", outcome="fail"),
            node("bad_next", output="BN"),
            node("good", output="G"),
            node("good_next", output="GN"),
        ],
        [
            edge("e_rb", "root", "bad"),
            edge("e_bn", "bad", "bad_next"),
            edge("e_rg", "root", "good"),
            edge("e_gn", "good", "good_next"),
        ],
    )
    run_id = await _start(client, await publish_workflow(client, draft))

    last_completion = None
    while True:
        db.advance_time(timedelta(seconds=1))
        completed_at = db.clock.now()
        if not await engine_harness.worker.run_once():
            break
        last_completion = completed_at
        # After every completion: the Run stays running while any Step is non-terminal, and
        # the pending counter matches the non-terminal Steps exactly.
        steps = await _steps(client, run_id)
        open_steps = [key for key, step in steps.items() if step["status"] not in TERMINAL]
        run = await _run(client, run_id)
        assert run["pending_steps"] == len(open_steps)
        if open_steps:
            assert run["status"] == "running"

    steps = await _steps(client, run_id)
    assert steps["good"]["status"] == "succeeded"
    assert steps["good_next"]["status"] == "succeeded"
    assert steps["good_next"]["output"] == "GN"
    assert steps["bad"]["status"] == "failed"
    assert steps["bad_next"]["status"] == "upstream_failed"

    run = await _run(client, run_id)
    assert run["status"] == "failed"
    assert run["failure_reason"] == "step_failed"
    assert run["pending_steps"] == 0
    # finished_at is the instant of the completion that finalized the Run: the last one.
    assert last_completion is not None
    assert datetime.fromisoformat(run["finished_at"]) == last_completion


async def test_pending_steps_tracks_non_terminal_steps_when_one_completion_ends_many(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """A failing root marks six chains, and the merge after them, terminal in one transaction.
    pending_steps must drop by exactly that many, after every completion."""
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    nodes = [node("root", outcome="fail"), node("ok", output="OK")]
    edges = []
    for i in range(6):
        nodes += [node(f"c{i}", output=i), node(f"g{i}", output=i)]
        edges += [edge(f"e_rc{i}", "root", f"c{i}"), edge(f"e_cg{i}", f"c{i}", f"g{i}")]
        edges.append(edge(f"e_gm{i}", f"g{i}", "merge"))
    nodes.append(node("merge", output="M"))
    edges.append(edge("e_okm", "ok", "merge"))
    nodes.append(node("after", output="A"))
    edges.append(edge("e_ma", "merge", "after"))
    run_id = await _start(client, await publish_workflow(client, graph(nodes, edges)))

    while await engine_harness.worker.run_once():
        db.advance_time(timedelta(seconds=1))
        steps = await _steps(client, run_id)
        open_steps = [key for key, step in steps.items() if step["status"] not in TERMINAL]
        assert (await _run(client, run_id))["pending_steps"] == len(open_steps)

    steps = await _steps(client, run_id)
    assert len(steps) == 16
    assert steps["merge"]["status"] == "upstream_failed"
    assert steps["after"]["status"] == "upstream_failed"
    assert steps["ok"]["status"] == "succeeded"
    run = await _run(client, run_id)
    assert run["status"] == "failed"
    assert run["pending_steps"] == 0


async def test_a_failed_step_with_a_succeeding_all_done_cleanup_still_fails_the_run(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """Story 35: cleanup runs and succeeds, but the Run is still failed by the failed Step."""
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [node("work", outcome="fail"), _with_rule(node("cleanup", output="C"), "all_done")],
        [edge("e_wc", "work", "cleanup")],
    )
    run_id = await _start(client, await publish_workflow(client, draft))

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["work"]["status"] == "failed"
    assert steps["cleanup"]["status"] == "succeeded"
    assert steps["cleanup"]["edge_states"] == {"e_wc": "upstream_failed"}
    run = await _run(client, run_id)
    assert run["status"] == "failed"
    assert run["failure_reason"] == "step_failed"


# ---- pending_deps: exactly once per target --------------------------------------------------


async def test_merge_after_twenty_parallel_branches_runs_exactly_once_under_concurrent_drains(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    nodes = [node("root", output="R")]
    edges = []
    for i in range(20):
        nodes.append(node(f"p{i}", output=i))
        edges += [edge(f"e_rp{i}", "root", f"p{i}"), edge(f"e_pm{i}", f"p{i}", "merge")]
    nodes.append(node("merge", output="M"))
    workflow_id = await publish_workflow(client, graph(nodes, edges))

    for _ in range(10):
        run_id = await _start(client, workflow_id)

        processed = await asyncio.gather(*(engine_harness.run_until_idle() for _ in range(4)))

        # 1 root, 20 branches, 1 merge: each Step is claimed and run exactly once.
        assert sum(processed) == 22
        run = await _run(client, run_id)
        assert run["status"] == "succeeded"
        assert run["pending_steps"] == 0
        steps = await _steps(client, run_id)
        assert len(steps) == 22
        assert all(step["status"] == "succeeded" for step in steps.values())
        assert {step["attempt"] for step in steps.values()} == {1}
        assert steps["merge"]["edge_states"] == {f"e_pm{i}": "fired" for i in range(20)}


# ---- routing through a diamond --------------------------------------------------------------


async def test_diamond_with_a_condition_like_root_runs_the_merge_after_the_taken_branch(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [
            node("root", port="alt"),
            node("a_branch", output="A"),
            node("b_branch", output="B"),
            node("merge", output="M"),
        ],
        [
            edge("e_rA", "root", "a_branch", port="main"),
            edge("e_rB", "root", "b_branch", port="alt"),
            edge("e_Am", "a_branch", "merge"),
            edge("e_Bm", "b_branch", "merge"),
        ],
    )
    run_id = await _start(client, await publish_workflow(client, draft))

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["a_branch"]["status"] == "skipped"
    assert steps["a_branch"]["edge_states"] == {"e_rA": "skipped"}
    assert steps["b_branch"]["status"] == "succeeded"
    assert steps["b_branch"]["edge_states"] == {"e_rB": "fired"}
    assert steps["merge"]["status"] == "succeeded"
    assert steps["merge"]["edge_states"] == {"e_Am": "skipped", "e_Bm": "fired"}
    assert (await _run(client, run_id))["status"] == "succeeded"


# ---- all incoming skipped -------------------------------------------------------------------


async def test_all_success_node_with_only_skipped_inputs_is_skipped_and_so_are_its_descendants(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [
            node("r1", port="alt"),
            node("r2", port="alt"),
            _with_rule(node("x", output="X"), "all_success"),
            node("y", output="Y"),
            node("z", output="Z"),
        ],
        [
            edge("e_r1x", "r1", "x"),
            edge("e_r2x", "r2", "x"),
            edge("e_xy", "x", "y"),
            edge("e_yz", "y", "z"),
        ],
    )
    run_id = await _start(client, await publish_workflow(client, draft))

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["x"]["status"] == "skipped"
    assert steps["x"]["edge_states"] == {"e_r1x": "skipped", "e_r2x": "skipped"}
    assert steps["y"]["status"] == "skipped"
    assert steps["y"]["edge_states"] == {"e_xy": "skipped"}
    assert steps["z"]["status"] == "skipped"
    assert steps["z"]["edge_states"] == {"e_yz": "skipped"}
    run = await _run(client, run_id)
    assert run["status"] == "succeeded"
    assert run["failure_reason"] is None
    assert run["pending_steps"] == 0


# ---- the error port is not handled yet (ticket 21) ------------------------------------------


async def test_error_edge_of_a_successful_step_is_skipped(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [node("a", output="A"), node("b", output="B"), node("h", output="H")],
        [edge("e_ab", "a", "b"), edge("e_err", "a", "h", port="error")],
    )
    run_id = await _start(client, await publish_workflow(client, draft))

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["a"]["status"] == "succeeded"
    assert steps["b"]["status"] == "succeeded"
    assert steps["h"]["edge_states"] == {"e_err": "skipped"}
    assert steps["h"]["status"] == "skipped"
    assert (await _run(client, run_id))["status"] == "succeeded"


async def test_error_edge_of_an_unhandled_failed_step_is_upstream_failed(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """Until ticket 21, a failure is never routed through the error port: it is unhandled, so
    the error Edge is upstream_failed like every other outgoing Edge."""
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [node("a", outcome="fail"), node("b", output="B"), node("h", output="H")],
        [edge("e_ab", "a", "b"), edge("e_err", "a", "h", port="error")],
    )
    run_id = await _start(client, await publish_workflow(client, draft))

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["a"]["status"] == "failed"
    assert steps["a"]["emitted_port"] is None
    assert steps["h"]["edge_states"] == {"e_err": "upstream_failed"}
    assert steps["h"]["status"] == "upstream_failed"
    assert steps["b"]["status"] == "upstream_failed"
    run = await _run(client, run_id)
    assert run["status"] == "failed"
    assert run["pending_steps"] == 0
