"""Sample Workflows in every new Guest Workspace (ticket 47).

Through the HTTP API and the engine harness only. A guest gets four published Workflows that run
with no credentials, email or outbound network. Each one is a Test Run here, and time moves only
through db.advance_time (the Delay sample waits three seconds).
"""

from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness

GUEST = "/api/v1/auth/guest"
WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
SETUP_FREE_NODE_TYPES = {"transform", "condition", "delay", "subworkflow"}
FINISHED = {"succeeded", "failed", "cancelled"}
SAMPLE_NAMES = {"Hello, world", "Order router", "Slow and steady", "Parent and child"}


@pytest_asyncio.fixture(loop_scope="function")
async def https_client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Cookie-carrying client on https://, so the Secure session cookie is kept and sent."""
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="https://test",
        headers={"X-Requested-With": "test"},
    ) as client:
        yield client


async def _guest(client: AsyncClient) -> str:
    """Start a Guest Workspace on this client and return its Workspace id."""
    response = await client.post(GUEST)
    assert response.status_code == 201, response.text
    workspace_id: str = response.json()["workspace"]["id"]
    return workspace_id


async def _samples(client: AsyncClient) -> dict[str, dict[str, Any]]:
    """The guest's Workflows, keyed by name."""
    response = await client.get(WORKFLOWS)
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return {item["name"]: item for item in items}


async def _finish(
    client: AsyncClient, db: TestDatabase, engine_harness: EngineHarness, run_id: str
) -> dict[str, Any]:
    """Drive the engine until the Run is finished, moving the clock past any Delay."""
    for _ in range(10):
        await engine_harness.run_until_idle()
        run: dict[str, Any] = (await client.get(f"{RUNS}/{run_id}")).json()
        if run["status"] in FINISHED:
            return run
        db.advance_time(timedelta(seconds=5))
    raise AssertionError(f"run {run_id} did not finish")


async def _step_outputs(client: AsyncClient, run_id: str) -> dict[str, Any]:
    steps = (await client.get(f"{RUNS}/{run_id}/steps")).json()["items"]
    return {step["node_key"]: step["output"] for step in steps}


async def _test_run(
    client: AsyncClient,
    workflow_id: str,
    payload: dict[str, Any] | None = None,
) -> str:
    response = await client.post(
        f"{WORKFLOWS}/{workflow_id}/test-runs", json={"payload": payload or {}}
    )
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id


async def test_a_new_guest_workspace_starts_with_published_samples(
    https_client: AsyncClient,
) -> None:
    await _guest(https_client)

    samples = await _samples(https_client)

    assert set(samples) == SAMPLE_NAMES
    for name, sample in samples.items():
        assert sample["active_version_id"] is not None, name
        detail = (await https_client.get(f"{WORKFLOWS}/{sample['id']}")).json()
        assert detail["draft_issues"] == [], name

        versions = (await https_client.get(f"{WORKFLOWS}/{sample['id']}/versions")).json()
        assert len(versions["items"]) == 1, name
        version = versions["items"][0]
        assert version["is_active"] is True, name
        assert version["id"] == sample["active_version_id"], name


async def test_samples_need_no_credentials_email_or_outbound_network(
    https_client: AsyncClient,
) -> None:
    await _guest(https_client)

    samples = await _samples(https_client)

    for name, sample in samples.items():
        detail = (await https_client.get(f"{WORKFLOWS}/{sample['id']}")).json()
        types = {node["type"] for node in detail["draft"]["nodes"]}
        assert types <= SETUP_FREE_NODE_TYPES, name


async def test_every_sample_test_run_succeeds(
    https_client: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
) -> None:
    await _guest(https_client)
    samples = await _samples(https_client)

    run_ids = {
        name: await _test_run(https_client, sample["id"]) for name, sample in samples.items()
    }
    for name, run_id in run_ids.items():
        run = await _finish(https_client, db, engine_harness, run_id)
        assert run["status"] == "succeeded", name


async def test_hello_world_greets_the_payload_name_or_the_world(
    https_client: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
) -> None:
    await _guest(https_client)
    hello = (await _samples(https_client))["Hello, world"]

    named = await _finish(
        https_client,
        db,
        engine_harness,
        await _test_run(https_client, hello["id"], {"name": "Ada"}),
    )
    anonymous = await _finish(
        https_client, db, engine_harness, await _test_run(https_client, hello["id"])
    )

    assert named["status"] == "succeeded"
    assert (await _step_outputs(https_client, named["id"]))["greet"] == {"greeting": "Hello, Ada!"}
    assert (await _step_outputs(https_client, anonymous["id"]))["greet"] == {
        "greeting": "Hello, world!"
    }


async def test_order_router_takes_one_branch_and_merges(
    https_client: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
) -> None:
    await _guest(https_client)
    router = (await _samples(https_client))["Order router"]

    large = await _finish(
        https_client,
        db,
        engine_harness,
        await _test_run(https_client, router["id"], {"total": 250}),
    )
    small = await _finish(
        https_client, db, engine_harness, await _test_run(https_client, router["id"], {"total": 20})
    )

    assert large["status"] == "succeeded"
    large_steps = await _step_outputs(https_client, large["id"])
    assert large_steps["merge"] == {"route": "priority", "total": 250}
    assert large_steps.get("small") is None
    assert small["status"] == "succeeded"
    small_steps = await _step_outputs(https_client, small["id"])
    assert small_steps["merge"] == {"route": "standard", "total": 20}
    assert small_steps.get("large") is None


async def test_slow_and_steady_waits_then_finishes(
    https_client: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
) -> None:
    await _guest(https_client)
    steady = (await _samples(https_client))["Slow and steady"]
    run_id = await _test_run(https_client, steady["id"])

    await engine_harness.run_until_idle()
    waiting = (await https_client.get(f"{RUNS}/{run_id}")).json()
    assert waiting["status"] == "running"

    finished = await _finish(https_client, db, engine_harness, run_id)
    assert finished["status"] == "succeeded"
    assert (await _step_outputs(https_client, run_id))["report"] == {
        "finished": True,
        "waited_s": 3,
    }


async def test_parent_and_child_runs_the_hello_world_body(
    https_client: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
) -> None:
    await _guest(https_client)
    parent = (await _samples(https_client))["Parent and child"]

    run = await _finish(
        https_client, db, engine_harness, await _test_run(https_client, parent["id"])
    )

    assert run["status"] == "succeeded"
    outputs = await _step_outputs(https_client, run["id"])
    # The parent's input reaches the child as its trigger.input.
    assert outputs["call"] == {"greeting": "Hello, from the parent!"}


async def test_a_normal_workspace_starts_without_samples(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    """Only Guest Workspaces are seeded. An ordinary Workspace starts empty."""
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")

    response = await client.get(WORKFLOWS)

    assert response.status_code == 200
    assert response.json()["items"] == []
