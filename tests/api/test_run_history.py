"""The Run history across Workflows (ticket 45, spec story 66): `GET /api/v1/runs`.

Runs are listed newest first, one page at a time, with the Workflow's name. The list is limited
to the caller's Workspace, and can be narrowed by status and by Workflow. Only the HTTP API and
the engine harness are used.
"""

from typing import Any

from httpx import AsyncClient

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.engine import EngineHarness
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"


async def _start(client: AsyncClient, workflow_id: str) -> str:
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id


async def _list(client: AsyncClient, **params: Any) -> dict[str, Any]:
    response = await client.get(RUNS, params=params)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def test_runs_of_every_workflow_are_listed_newest_first_with_the_workflow_name(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    orders = await publish_workflow(client, graph([node("a")]), name="Orders")
    mail = await publish_workflow(client, graph([node("a")]), name="Mail")
    first = await _start(client, orders)
    second = await _start(client, mail)
    third = await _start(client, orders)
    await engine_harness.run_until_idle()

    body = await _list(client)

    assert body["next_cursor"] is None
    assert [item["id"] for item in body["items"]] == [third, second, first]
    names = {item["id"]: item["workflow_name"] for item in body["items"]}
    assert names == {first: "Orders", second: "Mail", third: "Orders"}
    assert all(item["status"] == "succeeded" for item in body["items"])
    assert all(item["trigger_kind"] == "manual" for item in body["items"])


async def test_runs_page_through_a_cursor(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(client, graph([node("a")]), name="Orders")
    started = [await _start(client, workflow_id) for _ in range(3)]
    await engine_harness.run_until_idle()

    seen: list[str] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 2}
        if cursor is not None:
            params["cursor"] = cursor
        body = await _list(client, **params)
        seen.extend(item["id"] for item in body["items"])
        cursor = body["next_cursor"]
        if cursor is None:
            break

    assert seen == list(reversed(started))


async def test_runs_can_be_filtered_by_status_and_workflow(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    ok = await publish_workflow(client, graph([node("a")]), name="Orders")
    broken = await publish_workflow(
        client,
        graph([node("f", outcome="fail", error_class="boom")]),
        name="Mail",
    )
    succeeded_run = await _start(client, ok)
    failed_run = await _start(client, broken)
    await engine_harness.run_until_idle()

    failed = await _list(client, status="failed")
    assert [item["id"] for item in failed["items"]] == [failed_run]

    only_orders = await _list(client, workflow_id=ok)
    assert [item["id"] for item in only_orders["items"]] == [succeeded_run]

    none = await _list(client, status="queued")
    assert none["items"] == []


async def test_run_history_is_limited_to_the_callers_workspace(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    mine = await workspace_factory.create()
    theirs = await workspace_factory.create()
    my_client = await as_workspace(mine.id, "editor")
    their_client = await as_workspace(theirs.id, "editor")
    my_workflow = await publish_workflow(my_client, graph([node("a")]), name="Mine")
    their_workflow = await publish_workflow(their_client, graph([node("a")]), name="Theirs")
    my_run = await _start(my_client, my_workflow)
    await _start(their_client, their_workflow)
    await engine_harness.run_until_idle()

    body = await _list(my_client)

    assert [item["id"] for item in body["items"]] == [my_run]


async def test_an_unknown_status_filter_is_refused(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "viewer")

    response = await client.get(RUNS, params={"status": "lost"})

    assert response.status_code == 422, response.text


async def test_a_run_is_listed_once_not_once_per_step(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """A Run with two Steps is one history item."""
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph([node("a"), node("b")], [edge("e_ab", "a", "b")])
    workflow_id = await publish_workflow(client, draft, name="Pair")
    run_id = await _start(client, workflow_id)
    await engine_harness.run_until_idle()

    body = await _list(client)

    assert [item["id"] for item in body["items"]] == [run_id]
