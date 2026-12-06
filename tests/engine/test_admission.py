"""Admission and concurrency caps (ticket 30, spec "Versions, Admission and Workflow settings").

A Workflow may cap how many of its Runs run at once (`max_concurrent_runs`, null is unlimited).
Over the cap, `on_limit: queue` holds the Run as one `queued` row with no Steps, and `drop`
refuses it with 429 `concurrency_limit` and creates nothing. Finalizing a Run admits the oldest
queued Run of the same Workflow. Everything goes through the HTTP API, the webhook intake and
the worker harness; nothing calls admission directly. Time only moves through the fake clock.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from httpx import AsyncClient

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness, drain
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
T0 = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
RUN_TIMEOUT_S = 86400


def _chain(length: int) -> dict[str, Any]:
    nodes = [node(f"c{i}") for i in range(length)]
    edges = [edge(f"e{i}", f"c{i}", f"c{i + 1}") for i in range(length - 1)]
    return graph(nodes, edges)


async def _capped(client: AsyncClient, cap: int | None, on_limit: str = "queue") -> str:
    """A published two-Step Workflow with the given concurrency settings."""
    workflow_id = await publish_workflow(client, _chain(2), name="Capped")
    patched = await client.patch(
        f"{WORKFLOWS}/{workflow_id}", json={"max_concurrent_runs": cap, "on_limit": on_limit}
    )
    assert patched.status_code == 200, patched.text
    return workflow_id


async def _start(client: AsyncClient, workflow_id: str) -> Any:
    return await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}})


async def _run(client: AsyncClient, run_id: str) -> dict[str, Any]:
    response = await client.get(f"{RUNS}/{run_id}")
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def _started(client: AsyncClient, workflow_id: str) -> str:
    response = await _start(client, workflow_id)
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id


async def _run_ids(client: AsyncClient, workflow_id: str) -> list[str]:
    response = await client.get(f"{WORKFLOWS}/{workflow_id}/runs")
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["items"]]


def _assert_concurrency_429(response: Any) -> dict[str, Any]:
    assert response.status_code == 429, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    body: dict[str, Any] = response.json()
    assert body["code"] == "concurrency_limit"
    assert body["detail"]
    return body


async def test_queue_holds_the_second_run_until_the_first_finishes(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    db.set_time(T0)
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await _capped(client, cap=1)

    first = await _started(client, workflow_id)
    queued = await _start(client, workflow_id)
    assert queued.status_code == 201, queued.text
    second = queued.json()["id"]
    assert queued.json()["status"] == "queued"

    # A queued Run is one row: no Steps, no start, no deadline yet.
    row = await _run(client, second)
    assert row["status"] == "queued"
    assert row["started_at"] is None
    assert row["deadline_at"] is None
    assert row["pending_steps"] == 0
    assert (await client.get(f"{RUNS}/{second}/steps")).json()["items"] == []

    # One Step of the first Run is not enough to finish it, so the second stays queued.
    await engine_harness.worker.run_once()
    assert (await _run(client, first))["status"] == "running"
    assert (await _run(client, second))["status"] == "queued"

    await engine_harness.run_until_idle()
    assert (await _run(client, first))["status"] == "succeeded"
    second_row = await _run(client, second)
    assert second_row["status"] == "succeeded"
    assert second_row["started_at"] is not None
    steps = (await client.get(f"{RUNS}/{second}/steps")).json()["items"]
    assert [step["status"] for step in steps] == ["succeeded"] * 2


async def test_a_cap_of_two_runs_two_at_once_and_queues_the_third(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    db.set_time(T0)
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await _capped(client, cap=2)

    ids = [await _started(client, workflow_id) for _ in range(3)]

    assert [(await _run(client, run_id))["status"] for run_id in ids] == [
        "running",
        "running",
        "queued",
    ]
    await engine_harness.run_until_idle()
    assert [(await _run(client, run_id))["status"] for run_id in ids] == ["succeeded"] * 3


async def test_drop_refuses_the_over_limit_run_and_creates_nothing(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    db.set_time(T0)
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await _capped(client, cap=1, on_limit="drop")
    first = await _started(client, workflow_id)

    refused = await _start(client, workflow_id)

    _assert_concurrency_429(refused)
    assert await _run_ids(client, workflow_id) == [first]

    await engine_harness.run_until_idle()
    # The slot is free again once the first Run has finished.
    assert (await _start(client, workflow_id)).status_code == 201


async def test_drop_refusal_on_webhook_intake_has_the_same_code(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
) -> None:
    db.set_time(T0)
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await _capped(client, cap=1, on_limit="drop")
    assert (await client.post(f"{WORKFLOWS}/{workflow_id}/enable")).status_code == 200
    created = await client.post(
        f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "webhook", "config": {}}
    )
    assert created.status_code == 201, created.text
    hook_path = urlsplit(created.json()["url"]).path
    first = await _started(client, workflow_id)

    hook = await app_client.post(hook_path, json={"order": 1})

    _assert_concurrency_429(hook)
    assert await _run_ids(client, workflow_id) == [first]


async def test_concurrent_starts_cannot_both_take_the_last_slot(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    db.set_time(T0)
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await _capped(client, cap=1, on_limit="drop")

    first, second = await asyncio.gather(_start(client, workflow_id), _start(client, workflow_id))

    assert sorted([first.status_code, second.status_code]) == [201, 429]
    assert len(await _run_ids(client, workflow_id)) == 1


async def test_concurrent_queued_starts_leave_one_running_and_one_queued(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    db.set_time(T0)
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await _capped(client, cap=1)

    first, second = await asyncio.gather(_start(client, workflow_id), _start(client, workflow_id))

    assert first.status_code == 201 and second.status_code == 201
    statuses = sorted([first.json()["status"], second.json()["status"]])
    assert statuses == ["queued", "running"]


async def test_raising_the_cap_admits_queued_runs_at_once(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    db.set_time(T0)
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await _capped(client, cap=1)
    first = await _started(client, workflow_id)
    second = await _started(client, workflow_id)
    assert (await _run(client, second))["status"] == "queued"

    patched = await client.patch(f"{WORKFLOWS}/{workflow_id}", json={"max_concurrent_runs": 2})
    assert patched.status_code == 200, patched.text

    assert (await _run(client, second))["status"] == "running"
    await engine_harness.run_until_idle()
    assert (await _run(client, first))["status"] == "succeeded"
    assert (await _run(client, second))["status"] == "succeeded"


async def test_clearing_the_cap_admits_every_queued_run(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    db.set_time(T0)
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await _capped(client, cap=1)
    ids = [await _started(client, workflow_id) for _ in range(3)]

    patched = await client.patch(f"{WORKFLOWS}/{workflow_id}", json={"max_concurrent_runs": None})
    assert patched.status_code == 200, patched.text

    assert [(await _run(client, run_id))["status"] for run_id in ids] == ["running"] * 3
    await engine_harness.run_until_idle()
    assert [(await _run(client, run_id))["status"] for run_id in ids] == ["succeeded"] * 3


async def test_a_workflow_without_a_cap_never_queues(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    db.set_time(T0)
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(client, _chain(2), name="Uncapped")

    ids = [await _started(client, workflow_id) for _ in range(4)]

    assert [(await _run(client, run_id))["status"] for run_id in ids] == ["running"] * 4


async def test_a_queued_run_starts_its_deadline_when_admitted(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    db.set_time(T0)
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await _capped(client, cap=1)
    await _started(client, workflow_id)
    queued = await _started(client, workflow_id)

    # An hour passes while the second Run waits. Its clock starts at admission, not creation.
    db.advance_time(timedelta(hours=1))
    await engine_harness.run_until_idle()

    row = await _run(client, queued)
    assert row["status"] == "succeeded"
    started = datetime.fromisoformat(row["started_at"])
    assert started == T0 + timedelta(hours=1)
    assert datetime.fromisoformat(row["deadline_at"]) == started + timedelta(seconds=RUN_TIMEOUT_S)


async def test_concurrent_finalizes_of_one_workflow_admit_without_deadlock(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """Four workers finish Runs of one capped Workflow at the same time. Each finalize takes its
    Run lock, then the Workflow lock, and admits the next queued Run. A lock-order cycle would
    surface here as a deadlock error; every Run must instead finish exactly once."""
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await _capped(client, cap=3)
    run_ids = [await _started(client, workflow_id) for _ in range(8)]

    workers = [engine_harness.new_worker(f"finalizer-{index}") for index in range(4)]
    for _ in range(10):
        await asyncio.gather(*(drain(worker) for worker in workers))

    statuses = [(await _run(client, run_id))["status"] for run_id in run_ids]
    assert statuses == ["succeeded"] * len(run_ids)
