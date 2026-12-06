"""The Dead-letter queue API (ticket 21, spec "Cancellation, Replay and Re-run").

Items are Unhandled failures in failed Runs that no replay has been made of. The replay row
is inserted by the owner engine because no replay API exists yet (ticket 28).
"""

from typing import Any

from httpx import AsyncClient
from sqlalchemy import insert, text

from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import runs
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
DEAD_LETTER = "/api/v1/dead-letter"


async def _start(client: AsyncClient, workflow_id: str) -> dict[str, Any]:
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}})
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


async def _run(client: AsyncClient, run_id: str) -> dict[str, Any]:
    response = await client.get(f"{RUNS}/{run_id}")
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def _dead_letter(client: AsyncClient, **params: str) -> dict[str, Any]:
    response = await client.get(DEAD_LETTER, params=params)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def _failing_run(client: AsyncClient, name: str = "Tracer") -> dict[str, Any]:
    """A Run with one unhandled failure: the failing Step has no error Edge."""
    draft = graph([node("a", outcome="fail", error_class="boom")])
    workflow_id = await publish_workflow(client, draft, name=name)
    return await _start(client, workflow_id)


async def test_unhandled_failures_of_a_failed_run_are_listed_one_per_step(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [node("f1", outcome="fail", error_class="boom"), node("f2", outcome="fail")],
    )
    workflow_id = await publish_workflow(client, draft, name="Orders")
    started = await _start(client, workflow_id)
    await engine_harness.run_until_idle()
    run = await _run(client, started["id"])
    assert run["status"] == "failed"

    body = await _dead_letter(client)

    assert body["next_cursor"] is None
    items = body["items"]
    assert sorted(item["node_key"] for item in items) == ["f1", "f2"]
    for item in items:
        assert item["run_id"] == started["id"]
        assert item["workflow_id"] == workflow_id
        assert item["workflow_name"] == "Orders"
        assert item["node_type"] == "test.scripted"
        assert item["attempt"] == 1
        assert item["failed_at"] is not None
        assert item["run_created_at"] == run["created_at"]
        assert item["error"]["message"] == "scripted failure"
    first = next(item for item in items if item["node_key"] == "f1")
    assert first["error"]["error_class"] == "boom"


async def test_a_handled_failure_is_not_listed(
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
    started = await _start(client, await publish_workflow(client, draft))
    await engine_harness.run_until_idle()
    assert (await _run(client, started["id"]))["status"] == "succeeded"

    assert (await _dead_letter(client))["items"] == []


async def test_a_succeeded_run_is_not_listed(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph([node("a", output="A")])
    await _start(client, await publish_workflow(client, draft))
    await engine_harness.run_until_idle()

    assert (await _dead_letter(client))["items"] == []


async def test_a_replayed_run_drops_out_of_the_queue(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    original = await _failing_run(client)
    await engine_harness.run_until_idle()
    assert len((await _dead_letter(client))["items"]) == 1

    # Setup peek: a replay row referencing the failed Run, written as the owner. No replay API
    # exists yet (ticket 28).
    failed = await _run(client, original["id"])
    async with db.owner_engine.begin() as conn:
        await conn.execute(
            insert(runs).values(
                id=new_id(),
                workspace_id=ws.id,
                workflow_id=failed["workflow_id"],
                workflow_version_id=failed["workflow_version_id"],
                status="running",
                trigger_kind="replay",
                trigger_payload={},
                lineage_id=new_id(),
                replay_of_run_id=original["id"],
                deadline_at=text("app_now()"),
            )
        )

    assert (await _dead_letter(client))["items"] == []


async def test_another_workspace_sees_none_of_these_items(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws_a = await workspace_factory.create()
    ws_b = await workspace_factory.create()
    client_a = await as_workspace(ws_a.id, "editor")
    client_b = await as_workspace(ws_b.id, "viewer")
    await _failing_run(client_a)
    await engine_harness.run_until_idle()

    assert len((await _dead_letter(client_a))["items"]) == 1
    assert (await _dead_letter(client_b))["items"] == []


async def test_the_queue_is_paged_newest_first(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "viewer")
    editor = await as_workspace(ws.id, "editor")
    for _ in range(3):
        await _failing_run(editor)
    await engine_harness.run_until_idle()

    everything = (await _dead_letter(client))["items"]
    assert len(everything) == 3
    ids = [item["step_id"] for item in everything]
    assert ids == sorted(ids, reverse=True)

    first = await _dead_letter(client, limit="2")
    assert [item["step_id"] for item in first["items"]] == ids[:2]
    assert first["next_cursor"] == ids[1]

    second = await _dead_letter(client, limit="2", cursor=first["next_cursor"])
    assert [item["step_id"] for item in second["items"]] == ids[2:]
    assert second["next_cursor"] is None
