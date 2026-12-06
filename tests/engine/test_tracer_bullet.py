"""The first end-to-end Run through the Postgres queue (ticket 13).

Everything is driven through the HTTP API and `run_until_idle` (or drained workers). Nothing
calls the claim query or the transition helpers. Time only moves through the fake clock.
"""

import asyncio
from datetime import datetime
from typing import Any

from httpx import AsyncClient

from autoworkflows.infra.ids import new_id
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness, drain
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"


async def _start(client: AsyncClient, workflow_id: str, payload: Any = None) -> dict[str, Any]:
    body: dict[str, Any] = {"payload": {"hello": "world"} if payload is None else payload}
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json=body)
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


async def _run(client: AsyncClient, run_id: str) -> dict[str, Any]:
    response = await client.get(f"/api/v1/runs/{run_id}")
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def _steps(client: AsyncClient, run_id: str) -> dict[str, dict[str, Any]]:
    response = await client.get(f"/api/v1/runs/{run_id}/steps")
    assert response.status_code == 200, response.text
    return {step["node_key"]: step for step in response.json()["items"]}


def _instant(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _linear_graph() -> dict[str, Any]:
    return graph(
        [node("a", output="A"), node("b", output="B"), node("c", output="C")],
        [edge("e_ab", "a", "b"), edge("e_bc", "b", "c")],
    )


def _wide_graph(branches: int = 10) -> dict[str, Any]:
    nodes = [node("root", output="R")]
    edges = []
    for i in range(branches):
        key = f"p{i}"
        nodes.append(node(key, output=i))
        edges.append(edge(f"e_root_{key}", "root", key))
        edges.append(edge(f"e_{key}_merge", key, "merge"))
    nodes.append(node("merge", "test.echo"))
    return graph(nodes, edges)


# ---- linear run -----------------------------------------------------------------------------


async def test_linear_run_succeeds_and_steps_run_in_order(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(client, _linear_graph())

    # A manual Run does not need the Workflow to be enabled.
    workflow = (await client.get(f"{WORKFLOWS}/{workflow_id}")).json()
    assert workflow["enabled"] is False

    started = await _start(client, workflow_id)
    assert started["status"] == "running"
    run_id = started["id"]

    before = await _steps(client, run_id)
    assert before["a"]["status"] == "queued"
    assert before["b"]["status"] == "pending"
    assert before["c"]["status"] == "pending"

    processed = await engine_harness.run_until_idle()
    assert processed == 3

    run = await _run(client, run_id)
    assert run["status"] == "succeeded"
    assert run["failure_reason"] is None
    assert run["pending_steps"] == 0
    assert run["trigger_kind"] == "manual"
    assert run["trigger_payload"] == {"hello": "world"}
    assert _instant(run["finished_at"]) == db.clock.now()

    steps = await _steps(client, run_id)
    for key, value in (("a", "A"), ("b", "B"), ("c", "C")):
        step = steps[key]
        assert step["status"] == "succeeded", key
        assert step["output"] == value
        assert step["attempt"] == 1
        assert step["finished_at"] is not None
    assert steps["a"]["emitted_port"] == "main"
    assert steps["a"]["input"] == {"output": "A"}
    assert steps["b"]["edge_states"] == {"e_ab": "fired"}
    assert _instant(steps["c"]["finished_at"]) == db.clock.now()


async def test_list_runs_is_newest_first_and_paged(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(client, _linear_graph())
    first = (await _start(client, workflow_id))["id"]
    second = (await _start(client, workflow_id))["id"]

    response = await client.get(f"{WORKFLOWS}/{workflow_id}/runs", params={"limit": "1"})
    assert response.status_code == 200
    page_one = response.json()
    assert [item["id"] for item in page_one["items"]] == [max(first, second)]
    assert page_one["next_cursor"] is not None

    response = await client.get(
        f"{WORKFLOWS}/{workflow_id}/runs", params={"cursor": page_one["next_cursor"]}
    )
    assert [item["id"] for item in response.json()["items"]] == [min(first, second)]


# ---- data flow ------------------------------------------------------------------------------


async def test_downstream_step_sees_trigger_and_upstream_outputs(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """a emits `alt`, so b (on main) is skipped and reads as {"output": null}; c is fed by a's
    alt edge and by b. The default trigger rule lets c run."""
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [
            node("a", output="A!", port="alt"),
            node("b", output="B!"),
            node("c", "test.echo"),
        ],
        [
            edge("e_a_main", "a", "b", port="main"),
            edge("e_a_alt", "a", "c", port="alt"),
            edge("e_b_c", "b", "c", port="main"),
        ],
    )
    workflow_id = await publish_workflow(client, draft)
    run_id = (await _start(client, workflow_id, {"order": 42}))["id"]

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["b"]["status"] == "skipped"
    assert steps["c"]["status"] == "succeeded"
    assert steps["c"]["output"] == {
        "trigger": {"order": 42},
        "steps": {
            "a": {"output": "A!"},
            "b": {"output": None},
            "c": {"output": None},
        },
    }
    assert (await _run(client, run_id))["status"] == "succeeded"


# ---- failure --------------------------------------------------------------------------------


async def test_failed_step_fails_the_run_and_upstream_failed_spreads(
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
    workflow_id = await publish_workflow(client, draft)
    run_id = (await _start(client, workflow_id))["id"]

    await engine_harness.run_until_idle()

    run = await _run(client, run_id)
    assert run["status"] == "failed"
    assert run["failure_reason"] == "step_failed"
    assert run["pending_steps"] == 0

    steps = await _steps(client, run_id)
    assert steps["a"]["status"] == "failed"
    assert steps["a"]["error"] == {
        "error_class": "boom",
        "message": "scripted failure",
        "attempt": 1,
    }
    assert steps["a"]["output"] is None
    assert steps["b"]["status"] == "upstream_failed"
    assert steps["b"]["edge_states"] == {"e_ab": "upstream_failed"}
    assert steps["b"]["attempt"] == 0


async def test_independent_branch_finishes_before_a_failed_run_is_finalized(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """No fail-fast: a failing branch does not stop an independent one."""
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [node("root"), node("bad", outcome="fail"), node("good", output="G")],
        [edge("e1", "root", "bad"), edge("e2", "root", "good")],
    )
    workflow_id = await publish_workflow(client, draft)
    run_id = (await _start(client, workflow_id))["id"]

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["good"]["status"] == "succeeded"
    assert steps["good"]["output"] == "G"
    assert (await _run(client, run_id))["status"] == "failed"


# ---- port routing ---------------------------------------------------------------------------


async def test_emitting_a_port_fires_only_its_edges(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [node("a", port="alt"), node("b", output="B"), node("c", output="C")],
        [edge("e_main", "a", "b", port="main"), edge("e_alt", "a", "c", port="alt")],
    )
    workflow_id = await publish_workflow(client, draft)
    run_id = (await _start(client, workflow_id))["id"]

    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["a"]["emitted_port"] == "alt"
    assert steps["a"]["edge_states"] == {}
    assert steps["b"]["status"] == "skipped"
    assert steps["b"]["edge_states"] == {"e_main": "skipped"}
    assert steps["c"]["status"] == "succeeded"
    assert steps["c"]["edge_states"] == {"e_alt": "fired"}
    assert (await _run(client, run_id))["status"] == "succeeded"


# ---- concurrency: fencing and exactly-once finalize -----------------------------------------


async def test_two_concurrent_drains_run_each_step_once_and_finalize_once(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(client, _wide_graph())
    run_id = (await _start(client, workflow_id))["id"]

    await asyncio.gather(engine_harness.run_until_idle(), engine_harness.run_until_idle())

    run = await _run(client, run_id)
    assert run["status"] == "succeeded"
    assert run["pending_steps"] == 0
    assert _instant(run["finished_at"]) == db.clock.now()

    steps = await _steps(client, run_id)
    assert len(steps) == 12
    assert {step["attempt"] for step in steps.values()} == {1}
    assert all(step["status"] == "succeeded" for step in steps.values())
    merge_output = steps["merge"]["output"]
    assert sorted(merge_output["steps"]) == [
        "merge",
        "p0",
        "p1",
        "p2",
        "p3",
        "p4",
        "p5",
        "p6",
        "p7",
        "p8",
        "p9",
        "root",
    ]


async def test_four_workers_drain_a_wide_run_with_exactly_once_completion(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(client, _wide_graph(branches=12))
    run_id = (await _start(client, workflow_id))["id"]

    workers = [engine_harness.new_worker(f"w{i}") for i in range(4)]
    processed = await asyncio.gather(*(drain(worker) for worker in workers))

    assert sum(processed) == 14  # root, 12 branches, merge
    run = await _run(client, run_id)
    assert run["status"] == "succeeded"
    assert run["pending_steps"] == 0
    steps = await _steps(client, run_id)
    assert {step["attempt"] for step in steps.values()} == {1}
    assert all(step["status"] == "succeeded" for step in steps.values())


# ---- idempotency ----------------------------------------------------------------------------


async def test_a_repeated_idempotency_key_returns_the_same_run_with_200(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(client, _linear_graph())
    url = f"{WORKFLOWS}/{workflow_id}/runs"

    first = await client.post(url, json={"payload": {"n": 1}, "idempotency_key": "order-7"})
    second = await client.post(url, json={"payload": {"n": 2}, "idempotency_key": "order-7"})

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    runs_listed = (await client.get(f"{WORKFLOWS}/{workflow_id}/runs")).json()["items"]
    assert len(runs_listed) == 1
    assert runs_listed[0]["trigger_payload"] == {"n": 1}


async def test_the_same_key_on_another_workflow_starts_a_new_run(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    first_wf = await publish_workflow(client, _linear_graph(), name="one")
    second_wf = await publish_workflow(client, _linear_graph(), name="two")

    a = await client.post(f"{WORKFLOWS}/{first_wf}/runs", json={"idempotency_key": "k"})
    b = await client.post(f"{WORKFLOWS}/{second_wf}/runs", json={"idempotency_key": "k"})

    assert a.status_code == 201
    assert b.status_code == 201
    assert a.json()["id"] != b.json()["id"]


# ---- refusals and tenancy -------------------------------------------------------------------


async def test_a_workflow_with_no_active_version_is_not_published(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    created = await client.post(WORKFLOWS, json={"name": "Draft only"})
    workflow_id = created.json()["id"]

    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={})

    assert response.status_code == 409
    assert response.json()["code"] == "not_published"


async def test_an_archived_workflow_refuses_new_runs(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(client, _linear_graph())

    archived = await client.delete(f"{WORKFLOWS}/{workflow_id}")
    assert archived.status_code == 204

    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={})

    assert response.status_code == 409
    assert response.json()["code"] == "workflow_archived"


async def test_a_viewer_cannot_start_a_run_but_can_read_it(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    viewer = await as_workspace(ws.id, "viewer")
    workflow_id = await publish_workflow(editor, _linear_graph())

    refused = await viewer.post(f"{WORKFLOWS}/{workflow_id}/runs", json={})
    assert refused.status_code == 403

    run_id = (await _start(editor, workflow_id))["id"]
    await engine_harness.run_until_idle()
    assert (await _run(viewer, run_id))["status"] == "succeeded"


async def test_another_workspace_cannot_see_or_start_runs(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws_a = await workspace_factory.create()
    ws_b = await workspace_factory.create()
    client_a = await as_workspace(ws_a.id, "editor")
    client_b = await as_workspace(ws_b.id, "editor")
    workflow_id = await publish_workflow(client_a, _linear_graph())
    run_id = (await _start(client_a, workflow_id))["id"]
    await engine_harness.run_until_idle()

    assert (await client_b.get(f"/api/v1/runs/{run_id}")).status_code == 404
    assert (await client_b.get(f"/api/v1/runs/{run_id}/steps")).status_code == 404
    assert (await client_b.get(f"{WORKFLOWS}/{workflow_id}/runs")).json()["items"] == []
    refused = await client_b.post(f"{WORKFLOWS}/{workflow_id}/runs", json={})
    assert refused.status_code == 404


async def test_an_unknown_run_is_not_found(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "viewer")
    assert (await client.get(f"/api/v1/runs/{new_id()}")).status_code == 404
