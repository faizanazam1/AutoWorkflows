"""Run events: the timeline of a Run, its Step status changes and its log lines (ticket 14).

Everything goes through the HTTP API and `run_until_idle`. Nothing calls the claim query or the
transition helpers.
"""

from typing import Any

from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.exc import DBAPIError

from autoworkflows.engine.logs import LIMIT_MESSAGE, MAX_LINE_BYTES, TRUNCATION_MARK
from autoworkflows.infra.schema import run_events
from autoworkflows.infra.tenancy import tenant_transaction
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"


async def _start(client: AsyncClient, workflow_id: str) -> str:
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id


async def _events(client: AsyncClient, run_id: str, **params: str) -> dict[str, Any]:
    response = await client.get(f"{RUNS}/{run_id}/events", params={"limit": "500", **params})
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def _all_events(client: AsyncClient, run_id: str) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = (await _events(client, run_id))["items"]
    return result


async def _step_ids(client: AsyncClient, run_id: str) -> dict[str, str]:
    response = await client.get(f"{RUNS}/{run_id}/steps")
    return {step["node_key"]: step["id"] for step in response.json()["items"]}


def _summary(events: list[dict[str, Any]]) -> list[tuple[str, str | None, str]]:
    """(kind, node_key, status) for every non-log event, in timeline order."""
    return [
        (event["kind"], event["node_key"], event["data"]["status"])
        for event in events
        if event["kind"] != "log"
    ]


def _linear_graph() -> dict[str, Any]:
    return graph(
        [node("a", output="A"), node("b", output="B"), node("c", output="C")],
        [edge("e_ab", "a", "b"), edge("e_bc", "b", "c")],
    )


async def test_linear_run_timeline_is_ordered_and_contiguous(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(client, _linear_graph())
    run_id = await _start(client, workflow_id)
    await engine_harness.run_until_idle()

    events = await _all_events(client, run_id)
    assert _summary(events) == [
        ("run_status", None, "running"),
        ("step_status", "a", "queued"),
        ("step_status", "a", "running"),
        ("step_status", "a", "succeeded"),
        ("step_status", "b", "queued"),
        ("step_status", "b", "running"),
        ("step_status", "b", "succeeded"),
        ("step_status", "c", "queued"),
        ("step_status", "c", "running"),
        ("step_status", "c", "succeeded"),
        ("run_status", None, "succeeded"),
    ]
    assert [event["seq"] for event in events] == list(range(1, 12))
    assert all(event["data"].keys() >= {"status"} for event in events)

    succeeded_a = next(
        e for e in events if e["node_key"] == "a" and e["data"]["status"] == "succeeded"
    )
    assert succeeded_a["attempt"] == 1
    assert succeeded_a["step_id"] == (await _step_ids(client, run_id))["a"]
    assert events[-1]["data"] == {"status": "succeeded"}


async def test_timeline_pages_with_after_and_limit(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    run_id = await _start(client, await publish_workflow(client, _linear_graph()))
    await engine_harness.run_until_idle()

    first = await _events(client, run_id, limit="4")
    assert [e["seq"] for e in first["items"]] == [1, 2, 3, 4]
    assert first["next_cursor"] == "4"

    second = await _events(client, run_id, after="4", limit="4")
    assert [e["seq"] for e in second["items"]] == [5, 6, 7, 8]
    assert second["next_cursor"] == "8"

    last = await _events(client, run_id, after="8", limit="4")
    assert [e["seq"] for e in last["items"]] == [9, 10, 11]
    assert last["next_cursor"] is None


async def test_skipped_step_gets_a_status_event(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    # a emits "alt", so the edge a -> b on "main" is skipped and so is b.
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [node("a", port="alt"), node("b")],
        [edge("e_ab", "a", "b", port="main")],
    )
    run_id = await _start(client, await publish_workflow(client, draft))
    await engine_harness.run_until_idle()

    summary = _summary(await _all_events(client, run_id))
    assert ("step_status", "b", "skipped") in summary
    assert summary[-1] == ("run_status", None, "succeeded")


async def test_failure_marks_downstream_upstream_failed_and_run_failed(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph(
        [node("a", outcome="fail", error_class="boom"), node("b")],
        [edge("e_ab", "a", "b")],
    )
    run_id = await _start(client, await publish_workflow(client, draft))
    await engine_harness.run_until_idle()

    events = await _all_events(client, run_id)
    assert _summary(events) == [
        ("run_status", None, "running"),
        ("step_status", "a", "queued"),
        ("step_status", "a", "running"),
        ("step_status", "a", "failed"),
        ("step_status", "b", "upstream_failed"),
        ("run_status", None, "failed"),
    ]
    failed_a = events[3]
    assert failed_a["data"] == {"status": "failed", "error_class": "boom"}
    assert events[-1]["data"] == {"status": "failed", "failure_reason": "step_failed"}


async def test_logs_are_events_with_their_step_and_attempt(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph([node("log", "test.logger", lines=3)])
    run_id = await _start(client, await publish_workflow(client, draft))
    await engine_harness.run_until_idle()

    events = await _all_events(client, run_id)
    logs = [e for e in events if e["kind"] == "log"]
    assert [e["data"]["message"] for e in logs] == ["line 0 ", "line 1 ", "line 2 "]
    assert all(e["data"]["level"] == "info" for e in logs)
    assert all(e["node_key"] == "log" and e["attempt"] == 1 for e in logs)
    log_step_id = (await _step_ids(client, run_id))["log"]
    assert all(e["step_id"] == log_step_id for e in logs)

    # The lines are in the timeline before the Step's own completion.
    succeeded = next(i for i, e in enumerate(events) if e["data"] == {"status": "succeeded"})
    assert all(events.index(e) < succeeded for e in logs)


async def test_an_attempt_keeps_200_lines_then_one_limit_warning(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph([node("log", "test.logger", lines=250)])
    run_id = await _start(client, await publish_workflow(client, draft))
    await engine_harness.run_until_idle()

    logs = [e for e in await _all_events(client, run_id) if e["kind"] == "log"]
    assert len(logs) == 201
    assert [e["data"]["message"] for e in logs[:200]] == [f"line {n} " for n in range(200)]
    assert logs[200]["data"] == {"level": "warning", "message": LIMIT_MESSAGE}


async def test_a_long_log_line_is_truncated_with_a_marker(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = graph([node("log", "test.logger", lines=1, line_size=5000)])
    run_id = await _start(client, await publish_workflow(client, draft))
    await engine_harness.run_until_idle()

    (log,) = [e for e in await _all_events(client, run_id) if e["kind"] == "log"]
    message: str = log["data"]["message"]
    assert len(message.encode()) <= MAX_LINE_BYTES
    assert message.endswith(TRUNCATION_MARK)
    assert message.startswith("line 0 xxx")


async def test_other_workspace_cannot_read_a_runs_events(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    owner = await workspace_factory.create()
    other = await workspace_factory.create()
    owner_client = await as_workspace(owner.id, "editor")
    run_id = await _start(owner_client, await publish_workflow(owner_client, _linear_graph()))
    await engine_harness.run_until_idle()

    other_client = await as_workspace(other.id, "owner")
    response = await other_client.get(f"{RUNS}/{run_id}/events")
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


async def test_run_events_are_append_only(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    await _start(client, await publish_workflow(client, _linear_graph()))

    try:
        async with tenant_transaction(db.api_engine, ws.id) as conn:
            await conn.execute(update(run_events).values(data={"status": "forged"}))
    except DBAPIError as exc:
        assert "append-only" in str(exc)
    else:
        raise AssertionError("an UPDATE of run_events was accepted")
