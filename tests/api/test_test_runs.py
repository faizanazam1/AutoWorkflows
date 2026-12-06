"""Test Runs (ticket 46), through the HTTP API and the engine harness.

A Test Run snapshots the Draft into a hidden `kind=test` Version. These tests check that it runs
like any Run, that the Version is deduplicated by content hash, and that it never shows in
version history or becomes the active Version. Nothing is written to the database directly.
"""

import asyncio
from typing import Any

from httpx import AsyncClient

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.engine import EngineHarness
from tests.harness.workflows import edge, graph, node

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"


def _linear() -> dict[str, Any]:
    return graph(
        [node("a"), node("b")],
        [edge("e_ab", "a", "b")],
    )


async def _create(client: AsyncClient, draft: dict[str, Any] | None = None) -> str:
    body: dict[str, Any] = {"name": "Draft"}
    if draft is not None:
        body["draft"] = draft
    response = await client.post(WORKFLOWS, json=body)
    assert response.status_code == 201, response.text
    workflow_id: str = response.json()["id"]
    return workflow_id


async def _save(client: AsyncClient, workflow_id: str, draft: dict[str, Any]) -> None:
    response = await client.patch(f"{WORKFLOWS}/{workflow_id}", json={"draft": draft})
    assert response.status_code == 200, response.text


async def _test_run(
    client: AsyncClient, workflow_id: str, payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    response = await client.post(
        f"{WORKFLOWS}/{workflow_id}/test-runs",
        json={"payload": {"hello": "world"} if payload is None else payload},
    )
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


async def _run(client: AsyncClient, run_id: str) -> dict[str, Any]:
    response = await client.get(f"{RUNS}/{run_id}")
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def test_test_run_executes_and_finishes_on_an_unpublished_draft(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await _create(client, _linear())

    started = await _test_run(client, workflow_id, {"order": 7})
    assert started["status"] == "running"
    assert started["trigger_kind"] == "test"
    assert started["trigger_payload"] == {"order": 7}

    await engine_harness.run_until_idle()

    finished = await _run(client, started["id"])
    assert finished["status"] == "succeeded"
    steps = (await client.get(f"{RUNS}/{started['id']}/steps")).json()["items"]
    assert {step["node_key"]: step["status"] for step in steps} == {
        "a": "succeeded",
        "b": "succeeded",
    }

    # Nothing was published, and a Test Run does not need the Workflow to be enabled.
    workflow = (await client.get(f"{WORKFLOWS}/{workflow_id}")).json()
    assert workflow["active_version_id"] is None
    assert workflow["enabled"] is False


async def test_same_draft_reuses_one_test_version(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await _create(client, _linear())

    first = await _test_run(client, workflow_id)
    second = await _test_run(client, workflow_id)
    await engine_harness.run_until_idle()

    assert first["id"] != second["id"]
    assert first["workflow_version_id"] == second["workflow_version_id"]


async def test_concurrent_test_runs_of_one_draft_share_one_version(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await _create(client, _linear())

    first, second = await asyncio.gather(
        _test_run(client, workflow_id), _test_run(client, workflow_id)
    )
    await engine_harness.run_until_idle()

    assert first["workflow_version_id"] == second["workflow_version_id"]


async def test_changed_draft_gets_a_new_test_version(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await _create(client, _linear())

    before = await _test_run(client, workflow_id)
    await _save(
        client, workflow_id, graph([node("a"), node("b"), node("c")], [edge("e_ab", "a", "b")])
    )
    after = await _test_run(client, workflow_id)
    await engine_harness.run_until_idle()

    assert before["workflow_version_id"] != after["workflow_version_id"]


async def test_test_versions_are_absent_from_version_history_and_never_active(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await _create(client, _linear())

    # A published Version first, so the active Version is one that a test run must not replace.
    published = await client.post(f"{WORKFLOWS}/{workflow_id}/publish")
    assert published.status_code == 201, published.text
    published_id = published.json()["id"]

    await _save(client, workflow_id, graph([node("a")]))
    test_run = await _test_run(client, workflow_id)
    await engine_harness.run_until_idle()
    test_version_id = test_run["workflow_version_id"]
    assert test_version_id != published_id

    versions = (await client.get(f"{WORKFLOWS}/{workflow_id}/versions")).json()["items"]
    assert [v["id"] for v in versions] == [published_id]
    assert all(v["kind"] == "published" for v in versions)

    direct = await client.get(f"{WORKFLOWS}/{workflow_id}/versions/{test_version_id}")
    assert direct.status_code == 404

    workflow = (await client.get(f"{WORKFLOWS}/{workflow_id}")).json()
    assert workflow["active_version_id"] == published_id

    # A rollback can only target published Versions.
    rollback = await client.post(
        f"{WORKFLOWS}/{workflow_id}/rollback", json={"version_id": test_version_id}
    )
    assert rollback.status_code == 404


async def test_invalid_draft_is_refused_with_problems(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    # Drafts may be saved invalid, so the save succeeds and the Test Run refuses it.
    workflow_id = await _create(client, graph([node("a", "no.such.type")]))

    response = await client.post(f"{WORKFLOWS}/{workflow_id}/test-runs", json={"payload": {}})

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "graph_invalid"
    assert body["errors"], body
    assert body["errors"][0]["node_key"] == "a"


async def test_archived_workflow_refuses_a_test_run(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await _create(client, _linear())
    archived = await client.delete(f"{WORKFLOWS}/{workflow_id}")
    assert archived.status_code == 204

    response = await client.post(f"{WORKFLOWS}/{workflow_id}/test-runs", json={"payload": {}})

    assert response.status_code == 409
    assert response.json()["code"] == "workflow_archived"


async def test_test_runs_appear_in_run_lists_and_filter_by_trigger_kind(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await _create(client, _linear())
    test_run = await _test_run(client, workflow_id)
    # A manual Run needs a published Version, so publish the same Draft first.
    published = await client.post(f"{WORKFLOWS}/{workflow_id}/publish")
    assert published.status_code == 201, published.text
    manual = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}})
    assert manual.status_code == 201, manual.text
    await engine_harness.run_until_idle()

    everything = (await client.get(f"{WORKFLOWS}/{workflow_id}/runs")).json()["items"]
    assert {run["trigger_kind"] for run in everything} == {"test", "manual"}

    only_tests = (
        await client.get(f"{WORKFLOWS}/{workflow_id}/runs", params={"trigger_kind": "test"})
    ).json()["items"]
    assert [run["id"] for run in only_tests] == [test_run["id"]]

    only_manual = (
        await client.get(f"{WORKFLOWS}/{workflow_id}/runs", params={"trigger_kind": "manual"})
    ).json()["items"]
    assert [run["id"] for run in only_manual] == [manual.json()["id"]]
