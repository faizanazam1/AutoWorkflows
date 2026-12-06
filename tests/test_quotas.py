"""Per-Workspace quotas (ticket 37, spec "Outbound integrations and protection").

Quotas are read from settings, so this module sets small values (runs per day 3, Steps per day
5, Workflows 2, Nodes per Workflow 4). Every test drives the HTTP API and `run_until_idle`, and
moves time with `db.advance_time` / `db.set_time`; nothing sleeps.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import ValidationError

from autoworkflows.infra.settings import Settings
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
RUNS_PER_DAY = 3
STEPS_PER_DAY = 5
WORKFLOWS_LIMIT = 2
NODES_LIMIT = 4
# Mid-afternoon UTC, so the next UTC midnight is 8h30m away (30600 s).
AFTERNOON = datetime(2026, 12, 6, 15, 30, tzinfo=UTC)
NEXT_MIDNIGHT = "2026-12-07T00:00:00+00:00"
SECONDS_TO_MIDNIGHT = 30600


@pytest.fixture
def settings(db: TestDatabase, tmp_path: Path) -> Settings:
    # Overrides the conftest fixture for this module only. _env_file=None keeps a local .env out.
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=db.owner_url,
        spa_dist_dir=tmp_path / "no-such-dist",
        aw_quota_workflows=WORKFLOWS_LIMIT,
        aw_quota_nodes_per_workflow=NODES_LIMIT,
        aw_quota_runs_per_day=RUNS_PER_DAY,
        aw_quota_steps_per_day=STEPS_PER_DAY,
    )


def _afternoon(db: TestDatabase) -> None:
    db.set_time(AFTERNOON)


async def _published(client: AsyncClient, nodes: int = 1) -> str:
    """A published Workflow of `nodes` independent test.scripted Steps (each one Step per Run)."""
    return await publish_workflow(
        client, graph([node(f"n{i}") for i in range(nodes)]), name=f"Quota {nodes}"
    )


def _chain(length: int) -> dict[str, Any]:
    nodes = [node(f"c{i}") for i in range(length)]
    edges = [edge(f"e{i}", f"c{i}", f"c{i + 1}") for i in range(length - 1)]
    return graph(nodes, edges)


async def _start(client: AsyncClient, workflow_id: str) -> Any:
    return await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}})


async def _run_status(client: AsyncClient, run_id: str) -> dict[str, Any]:
    response = await client.get(f"{RUNS}/{run_id}")
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


def _assert_quota_429(response: Any, quota: str, limit: int) -> dict[str, Any]:
    assert response.status_code == 429, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    body: dict[str, Any] = response.json()
    assert body["code"] == "quota_exceeded"
    assert body["quota"] == quota
    assert body["limit"] == limit
    assert quota in body["detail"]
    return body


async def test_fourth_manual_run_in_a_day_is_refused_and_resets_at_midnight(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    _afternoon(db)
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await _published(client)
    for _ in range(RUNS_PER_DAY):
        assert (await _start(client, workflow_id)).status_code == 201

    refused = await _start(client, workflow_id)

    body = _assert_quota_429(refused, "runs_per_day", RUNS_PER_DAY)
    assert body["resets_at"] == NEXT_MIDNIGHT
    assert refused.headers["Retry-After"] == str(SECONDS_TO_MIDNIGHT)
    assert "2026-12-07T00:00:00+00:00" in body["detail"]

    # The refused request left no count behind: it is still refused, and nothing was created.
    assert (await _start(client, workflow_id)).status_code == 429
    await engine_harness.run_until_idle()

    # Past midnight the day's count starts again.
    db.advance_time(timedelta(hours=9))
    allowed = await _start(client, workflow_id)
    assert allowed.status_code == 201, allowed.text
    await engine_harness.run_until_idle()
    run = await _run_status(client, allowed.json()["id"])
    assert run["status"] == "succeeded"


async def test_the_runs_quota_is_per_workspace(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    _afternoon(db)
    exhausted = await workspace_factory.create()
    other = await workspace_factory.create()
    client_a = await as_workspace(exhausted.id, "editor")
    client_b = await as_workspace(other.id, "editor")
    workflow_a = await _published(client_a)
    workflow_b = await _published(client_b)
    for _ in range(RUNS_PER_DAY):
        assert (await _start(client_a, workflow_a)).status_code == 201
    assert (await _start(client_a, workflow_a)).status_code == 429

    assert (await _start(client_b, workflow_b)).status_code == 201


async def test_webhook_intake_is_refused_with_the_same_body(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
) -> None:
    _afternoon(db)
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await _published(client)
    assert (await client.post(f"{WORKFLOWS}/{workflow_id}/enable")).status_code == 200
    created = await client.post(
        f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "webhook", "config": {}}
    )
    assert created.status_code == 201, created.text
    hook_path = urlsplit(created.json()["url"]).path
    for _ in range(RUNS_PER_DAY):
        assert (await _start(client, workflow_id)).status_code == 201
    manual = _assert_quota_429(await _start(client, workflow_id), "runs_per_day", RUNS_PER_DAY)

    hook = await app_client.post(hook_path, json={"order": 1})

    assert hook.status_code == 429, hook.text
    assert hook.headers["Retry-After"] == str(SECONDS_TO_MIDNIGHT)
    assert hook.json() == manual


async def test_steps_running_finish_and_the_next_run_is_refused(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    _afternoon(db)
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await _published(client)
    chain = await publish_workflow(client, _chain(3), name="Chain")

    # Three Steps each: the first Run reaches 3 of 5, so the second is still allowed. Its Steps
    # push the count to 6, past the quota, and they must all finish anyway.
    first = (await _start(client, chain)).json()["id"]
    await engine_harness.run_until_idle()
    second = (await _start(client, chain)).json()["id"]
    await engine_harness.run_until_idle()

    assert (await _run_status(client, first))["status"] == "succeeded"
    second_run = await _run_status(client, second)
    assert second_run["status"] == "succeeded"
    assert second_run["pending_steps"] == 0
    steps = await client.get(f"{RUNS}/{second}/steps")
    assert [s["status"] for s in steps.json()["items"]] == ["succeeded"] * 3

    refused = await _start(client, chain)
    body = _assert_quota_429(refused, "steps_per_day", STEPS_PER_DAY)
    assert body["resets_at"] == NEXT_MIDNIGHT
    assert refused.headers["Retry-After"] == str(SECONDS_TO_MIDNIGHT)
    # The Steps quota refuses any new Run, whichever Workflow it is for.
    assert (await _start(client, workflow_id)).status_code == 429


async def test_a_step_counts_once_across_the_run(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """A Step counts once, on its first Attempt (retries would not add to it; ticket 23 is not
    built yet, so only the first Attempt exists). A 3-Step Run then a 2-Step Run make 5, so a
    third Run is refused; a count that doubled on the first Run would have refused the second."""
    _afternoon(db)
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    three = await publish_workflow(client, _chain(3), name="Three")
    two = await publish_workflow(client, _chain(2), name="Two")

    assert (await _start(client, three)).status_code == 201
    await engine_harness.run_until_idle()
    accepted = await _start(client, two)
    assert accepted.status_code == 201, accepted.text
    await engine_harness.run_until_idle()

    assert (await _run_status(client, accepted.json()["id"]))["status"] == "succeeded"
    _assert_quota_429(await _start(client, three), "steps_per_day", STEPS_PER_DAY)


async def test_workflows_quota_refuses_the_third_and_archiving_frees_a_slot(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    created = []
    for name in ("first", "second"):
        response = await client.post(WORKFLOWS, json={"name": name})
        assert response.status_code == 201, response.text
        created.append(response.json()["id"])

    refused = await client.post(WORKFLOWS, json={"name": "third"})

    body = _assert_quota_429(refused, "workflows", WORKFLOWS_LIMIT)
    assert "resets_at" not in body
    assert "Retry-After" not in refused.headers

    archived = await client.delete(f"{WORKFLOWS}/{created[0]}")
    assert archived.status_code == 204
    again = await client.post(WORKFLOWS, json={"name": "third"})
    assert again.status_code == 201, again.text


async def test_saving_a_draft_over_the_node_quota_is_refused(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    five = graph([node(f"n{i}") for i in range(NODES_LIMIT + 1)])

    created = await client.post(WORKFLOWS, json={"name": "big", "draft": five})

    assert created.status_code == 422, created.text
    assert created.json()["code"] == "graph_invalid"
    errors = created.json()["errors"]
    assert errors == [
        {
            "path": "/nodes",
            "code": "node_quota",
            "message": errors[0]["message"],
        }
    ]

    workflow_id = await _published(client)
    patched = await client.patch(f"{WORKFLOWS}/{workflow_id}", json={"draft": five})
    assert patched.status_code == 422, patched.text
    assert patched.json()["errors"][0]["code"] == "node_quota"


async def test_publish_enforces_the_node_quota_when_it_is_lowered_after_saving(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app: FastAPI,
    settings: Settings,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await _published(client, nodes=NODES_LIMIT)  # saved and published at 4
    draft = graph([node(f"n{i}") for i in range(NODES_LIMIT)])
    saved = await client.patch(f"{WORKFLOWS}/{workflow_id}", json={"draft": draft})
    assert saved.status_code == 200, saved.text

    app.state.settings = settings.model_copy(update={"aw_quota_nodes_per_workflow": 3})
    published = await client.post(f"{WORKFLOWS}/{workflow_id}/publish")

    assert published.status_code == 422, published.text
    assert published.json()["errors"][0]["code"] == "node_quota"
    assert published.json()["errors"][0]["path"] == "/nodes"


def test_quota_values_must_be_positive_and_bounded() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_url="postgresql+asyncpg://x/y", aw_quota_runs_per_day=0)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            database_url="postgresql+asyncpg://x/y",
            aw_quota_steps_per_day=20001,  # over 10x the default of 2000
        )
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_url="postgresql+asyncpg://x/y", aw_quota_http_per_min=-1)  # type: ignore[call-arg]


def test_quota_overrides_reach_the_quota_values() -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url="postgresql+asyncpg://x/y",
        aw_quota_runs_per_day=7,
    )
    quotas = settings.quotas()
    assert quotas.runs_per_day == 7
    assert quotas.steps_per_day == 2000
    assert quotas.max_run_timeout_s == 604800
    assert quotas.min_schedule_interval_s == 300
    assert quotas.loop_items == 100
