"""Cascading cancellation and deadlines to Child Runs (ticket 53, spec "Cancellation, Replay and
Re-run", engine-design.md "Lock order").

Ending a Run (cancel by API, a timeout, or any other end_run) enqueues one `cancel_run` Job per
non-terminal Child Run, in the same transaction. The Job locks only its child and ends it as
cancelled, which in turn enqueues Jobs for the grandchildren. A Child Run that finishes after its
parent was cancelled finds the parent Step terminal and changes nothing.

Everything goes through the HTTP API and the in-process engine. Time moves with db.advance_time.
"""

from datetime import timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy import text

from tests.faults.support import attempt_outcomes, get_run, steps_by_key
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import graph, node

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
ECHO = "test.echo"
# Long enough that the Delay Step never wakes during a test unless the test moves the clock.
LONG_DELAY_S = 3600
ONE_MINUTE_S = 60


def sub(key: str, workflow_id: str) -> dict[str, Any]:
    return node(key, "subworkflow", workflow_id=workflow_id, input=None)


def delay(key: str) -> dict[str, Any]:
    return node(key, "delay", duration_s=LONG_DELAY_S)


async def _client(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws = await workspace_factory.create()
    return await as_workspace(ws.id, "editor")


async def _published(client: AsyncClient, draft: dict[str, Any], name: str) -> str:
    created = await client.post(WORKFLOWS, json={"name": name, "draft": draft})
    assert created.status_code == 201, created.text
    workflow_id: str = created.json()["id"]
    published = await client.post(f"{WORKFLOWS}/{workflow_id}/publish")
    assert published.status_code == 201, published.text
    return workflow_id


async def _start(client: AsyncClient, workflow_id: str) -> str:
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id


async def _child_runs(client: AsyncClient, workflow_id: str) -> list[dict[str, Any]]:
    response = await client.get(f"{WORKFLOWS}/{workflow_id}/runs")
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return [item for item in items if item["trigger_kind"] == "child"]


async def _status_of(client: AsyncClient, run_id: str) -> str:
    status: str = (await get_run(client, run_id))["status"]
    return status


async def _cancel_jobs(db: TestDatabase) -> list[tuple[str, str]]:
    """(status, dedupe_key) of every cancel_run Job, read as the owner."""
    async with db.owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT status, dedupe_key FROM jobs WHERE kind = 'cancel_run' "
                    "ORDER BY dedupe_key"
                )
            )
        ).all()
    return [(row.status, row.dedupe_key) for row in rows]


async def _three_levels(client: AsyncClient) -> tuple[str, str, str]:
    """parent -> child -> grandchild, each waiting on a Delay Step (grandchild) or on its child."""
    grandchild_id = await _published(client, graph([delay("wait")]), "Grandchild")
    child_id = await _published(client, graph([sub("inner", grandchild_id)]), "Child")
    parent_id = await _published(client, graph([sub("call", child_id)]), "Parent")
    return parent_id, child_id, grandchild_id


async def test_cancelling_a_parent_enqueues_a_cancel_job_and_drains_to_its_child_and_grandchild(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    parent_id, child_id, grandchild_id = await _three_levels(client)
    run_id = await _start(client, parent_id)
    await engine_harness.run_until_idle()
    [child] = await _child_runs(client, child_id)
    [grandchild] = await _child_runs(client, grandchild_id)
    assert child["status"] == "running"
    assert grandchild["status"] == "running"

    cancelled = await client.post(f"{RUNS}/{run_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text

    # The parent ended at once, but its children are still running until their Jobs run.
    assert (await get_run(client, run_id))["status"] == "cancelled"
    assert await _status_of(client, child["id"]) == "running"
    assert await _cancel_jobs(db) == [("queued", f"cancel_run:{child['id']}")]

    await engine_harness.run_until_idle()

    assert await _status_of(client, child["id"]) == "cancelled"
    assert await _status_of(client, grandchild["id"]) == "cancelled"
    assert await _cancel_jobs(db) == [
        ("succeeded", f"cancel_run:{child['id']}"),
        ("succeeded", f"cancel_run:{grandchild['id']}"),
    ]
    steps = await steps_by_key(client, run_id)
    assert steps["call"]["status"] == "cancelled"
    assert await attempt_outcomes(client, run_id, steps["call"]["id"]) == ["suspended"]


async def test_a_parent_timeout_cascades_to_a_child_that_the_scheduler_could_not_lock(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """The scheduler skips a Run another transaction holds (SKIP LOCKED), so this child is still
    running when its parent times out. The parent's cancel transaction enqueues the child's
    cancel_run Job, and the Job ends the child once the lock is gone."""
    client = await _client(workspace_factory, as_workspace)
    child_id = await _published(client, graph([delay("wait")]), "Child")
    parent_id = await _published(client, graph([sub("call", child_id)]), "Parent")
    response = await client.patch(f"{WORKFLOWS}/{parent_id}", json={"run_timeout_s": ONE_MINUTE_S})
    assert response.status_code == 200, response.text
    run_id = await _start(client, parent_id)
    await engine_harness.run_until_idle()
    [child] = await _child_runs(client, child_id)

    db.advance_time(timedelta(seconds=ONE_MINUTE_S))
    async with db.owner_engine.begin() as conn:
        await conn.execute(
            text("SELECT 1 FROM runs WHERE id = :id FOR UPDATE"), {"id": child["id"]}
        )
        assert await engine_harness.scheduler_tick() == 1
        assert await _status_of(client, child["id"]) == "running"

    parent = await get_run(client, run_id)
    assert parent["status"] == "failed"
    assert parent["failure_reason"] == "timeout"

    # Jobs only: run_until_idle would time the child out first, since its deadline has passed too.
    await engine_harness.run_jobs_until_idle()

    assert await _status_of(client, child["id"]) == "cancelled"
    assert await _cancel_jobs(db) == [("succeeded", f"cancel_run:{child['id']}")]


async def test_a_child_that_finishes_after_its_parent_was_cancelled_changes_nothing(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """The cancel_run Job is still queued when the child completes. Steps run before Jobs, so the
    child's Delay ends first: its completion finds the parent cancelled, and the Job then finds
    the child terminal. Nothing is written twice and nothing errors."""
    client = await _client(workspace_factory, as_workspace)
    child_id = await _published(client, graph([delay("wait")]), "Child")
    parent_id = await _published(client, graph([sub("call", child_id)]), "Parent")
    run_id = await _start(client, parent_id)
    await engine_harness.run_until_idle()
    [child] = await _child_runs(client, child_id)
    parent_step = (await steps_by_key(client, run_id))["call"]

    assert (await client.post(f"{RUNS}/{run_id}/cancel")).status_code == 200
    db.advance_time(timedelta(seconds=LONG_DELAY_S + 1))
    await engine_harness.run_until_idle()

    assert await _status_of(client, child["id"]) == "succeeded"
    assert (await get_run(client, run_id))["status"] == "cancelled"
    step_after = (await steps_by_key(client, run_id))["call"]
    assert step_after["status"] == "cancelled"
    assert step_after["attempt"] == parent_step["attempt"]
    assert await attempt_outcomes(client, run_id, parent_step["id"]) == ["suspended"]
    assert await _cancel_jobs(db) == [("succeeded", f"cancel_run:{child['id']}")]
