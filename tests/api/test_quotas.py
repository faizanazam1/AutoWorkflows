"""Per-Workspace quotas (ADR-0018): Runs per hour, Steps per minute, Workflows, Credentials and the
shortest Trigger interval. Every quota is off unless its QUOTA_* setting is set; this module sets
them. Driven through the HTTP API, webhook intake, run_until_idle and db.advance_time only.
"""

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
import pytest_asyncio
from httpx import AsyncClient

from autoworkflows.infra.settings import Settings
from autoworkflows.runs import quotas
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import graph, node, publish_workflow

API = "/api/v1"
WORKFLOWS = f"{API}/workflows"
RUNS = f"{API}/runs"
CREDENTIALS = f"{API}/credentials"


@pytest.fixture
def settings(db: TestDatabase, tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=db.owner_url,
        spa_dist_dir=tmp_path / "no-such-dist",
        quota_max_workflows=3,
        quota_max_credentials=2,
        quota_min_trigger_interval_s=900,
    )


@pytest.fixture
def engine_quotas() -> Iterator[None]:
    """Two Runs an hour and two Steps a minute per Workspace, for this test only."""
    quotas.configure(quotas.EngineQuotas(runs_per_hour=2, steps_per_minute=2))
    yield
    quotas.configure(quotas.EngineQuotas())


@pytest_asyncio.fixture(loop_scope="function")
async def editor(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws = await workspace_factory.create()
    return await as_workspace(ws.id, "editor")


@pytest_asyncio.fixture(loop_scope="function")
async def owner(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws = await workspace_factory.create()
    return await as_workspace(ws.id, "owner")


async def _start(client: AsyncClient, workflow_id: str) -> Any:
    return await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={})


async def _new_workflow(client: AsyncClient, name: str = "Flow") -> Any:
    return await client.post(WORKFLOWS, json={"name": name})


# ---- Runs per hour ------------------------------------------------------------------------------


async def test_runs_over_the_hourly_quota_are_refused_until_it_refills(
    editor: AsyncClient, db: TestDatabase, engine_quotas: None
) -> None:
    workflow_id = await publish_workflow(editor, graph([node("e", "test.echo")]))
    assert (await _start(editor, workflow_id)).status_code == 201
    assert (await _start(editor, workflow_id)).status_code == 201

    refused = await _start(editor, workflow_id)
    assert refused.status_code == 429
    assert refused.json()["code"] == "run_quota"
    assert "2 Runs for the hour" in refused.json()["detail"]
    listed = await editor.get(RUNS, params={"workflow_id": workflow_id})
    assert len(listed.json()["items"]) == 2

    # Two Runs an hour is one every 30 minutes.
    db.advance_time(timedelta(minutes=30))
    assert (await _start(editor, workflow_id)).status_code == 201
    assert (await _start(editor, workflow_id)).status_code == 429


async def test_the_run_quota_is_per_workspace(
    editor: AsyncClient,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_quotas: None,
) -> None:
    workflow_id = await publish_workflow(editor, graph([node("e", "test.echo")]))
    for _ in range(2):
        assert (await _start(editor, workflow_id)).status_code == 201
    assert (await _start(editor, workflow_id)).status_code == 429

    other = await as_workspace((await workspace_factory.create()).id, "editor")
    theirs = await publish_workflow(other, graph([node("e", "test.echo")]))
    assert (await _start(other, theirs)).status_code == 201


async def test_a_webhook_over_the_run_quota_gets_429(
    editor: AsyncClient, app_client: AsyncClient, engine_quotas: None
) -> None:
    workflow_id = await publish_workflow(editor, graph([node("e", "test.echo")]))
    assert (await editor.post(f"{WORKFLOWS}/{workflow_id}/enable")).status_code == 200
    created = await editor.post(
        f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "webhook", "config": {}}
    )
    assert created.status_code == 201, created.text
    path = urlsplit(created.json()["url"]).path

    responses = [await app_client.post(path, json={"n": n}) for n in range(3)]

    assert [r.status_code for r in responses] == [202, 202, 429]
    assert responses[2].json()["code"] == "run_quota"


async def test_with_no_quota_set_runs_are_not_limited(editor: AsyncClient) -> None:
    workflow_id = await publish_workflow(editor, graph([node("e", "test.echo")]))
    for _ in range(5):
        assert (await _start(editor, workflow_id)).status_code == 201


# ---- Steps per minute ---------------------------------------------------------------------------


async def test_steps_over_the_per_minute_quota_wait_and_then_run(
    editor: AsyncClient, engine_harness: EngineHarness, db: TestDatabase, engine_quotas: None
) -> None:
    keys = ["a", "b", "c", "d"]
    workflow_id = await publish_workflow(editor, graph([node(key, "test.echo") for key in keys]))
    started = await _start(editor, workflow_id)
    assert started.status_code == 201
    run_id = started.json()["id"]

    await engine_harness.run_until_idle()
    steps = (await editor.get(f"{RUNS}/{run_id}/steps")).json()["items"]
    assert sum(step["status"] == "succeeded" for step in steps) == 2
    waiting = [step for step in steps if step["status"] == "queued"]
    assert len(waiting) == 2
    # Deferred, not failed: no Attempt began.
    assert all(step["attempt"] == 0 and step["deferrals"] == 1 for step in waiting)

    db.advance_time(timedelta(minutes=1))
    await engine_harness.run_until_idle()
    assert (await editor.get(f"{RUNS}/{run_id}")).json()["status"] == "succeeded"


# ---- Workflows and Credentials ------------------------------------------------------------------


async def test_a_workspace_may_hold_only_so_many_workflows(editor: AsyncClient) -> None:
    ids = []
    for n in range(3):
        created = await _new_workflow(editor, f"Flow {n}")
        assert created.status_code == 201, created.text
        ids.append(created.json()["id"])

    refused = await _new_workflow(editor, "One too many")
    assert refused.status_code == 409
    assert refused.json()["code"] == "quota_exceeded"
    assert "3 workflows" in refused.json()["title"]

    # Every other way of making a Workflow meets the same limit.
    duplicate = await editor.post(f"{WORKFLOWS}/{ids[0]}/duplicate")
    assert duplicate.status_code == 409
    document = (await editor.get(f"{WORKFLOWS}/{ids[0]}/export")).json()
    imported = await editor.post(f"{WORKFLOWS}/import", json=document)
    assert imported.status_code == 409
    starter = (await editor.get(f"{API}/starters")).json()[0]
    from_starter = await editor.post(f"{API}/starters/{starter['key']}/workflows")
    assert from_starter.status_code == 409

    # An archived Workflow frees its place.
    assert (await editor.delete(f"{WORKFLOWS}/{ids[0]}")).status_code == 204
    assert (await _new_workflow(editor, "Room again")).status_code == 201


async def test_a_workspace_may_hold_only_so_many_credentials(owner: AsyncClient) -> None:
    def body(name: str) -> dict[str, Any]:
        return {"name": name, "kind": "bearer", "secret": {"token": "t0ken-value"}}

    assert (await owner.post(CREDENTIALS, json=body("one"))).status_code == 201
    assert (await owner.post(CREDENTIALS, json=body("two"))).status_code == 201

    refused = await owner.post(CREDENTIALS, json=body("three"))
    assert refused.status_code == 409
    assert refused.json()["code"] == "quota_exceeded"


# ---- Trigger interval ---------------------------------------------------------------------------


async def test_a_cron_trigger_more_frequent_than_the_quota_is_refused(editor: AsyncClient) -> None:
    workflow_id = await publish_workflow(editor, graph([node("e", "test.echo")]))
    url = f"{WORKFLOWS}/{workflow_id}/triggers"

    every_minute = await editor.post(
        url, json={"kind": "cron", "config": {"expression": "* * * * *", "timezone": "UTC"}}
    )
    assert every_minute.status_code == 422
    assert every_minute.json()["errors"][0]["code"] == "cron_interval_too_short"

    quarter_hourly = await editor.post(
        url, json={"kind": "cron", "config": {"expression": "*/15 * * * *", "timezone": "UTC"}}
    )
    assert quarter_hourly.status_code == 201, quarter_hourly.text
