"""The AW_QUOTA_* settings are the values enforced (spec "Quotas per Workspace", ticket 37). Each
test overrides one or more quotas in settings and shows the new value is the one that applies.
Driven through the HTTP API, the engine harness and the scripted external server; no sleeps.
"""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from httpx import AsyncClient

from autoworkflows.infra.settings import Settings
from tests.faults.support import steps_by_key
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.http_server import FAKE_DNS, FakeResolver, ScriptedHttpServer
from tests.harness.workflows import graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
HTTP_PER_MIN = 2
WEBHOOK_PER_MIN = 2
LOOP_ITEMS = 3
MIN_INTERVAL_S = 600
MAX_RUN_TIMEOUT_S = 3600
# A second host name that resolves to the scripted server, so two hosts share one Workspace.
OTHER_HOST = "other.scripted.test"


@pytest.fixture
def settings(db: TestDatabase, tmp_path: Path) -> Settings:
    # Overrides the conftest fixture for this module. _env_file=None keeps a local .env out.
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=db.owner_url,
        spa_dist_dir=tmp_path / "no-such-dist",
        aw_quota_http_per_min=HTTP_PER_MIN,
        aw_quota_webhook_per_min=WEBHOOK_PER_MIN,
        aw_quota_loop_items=LOOP_ITEMS,
        aw_quota_min_schedule_interval_s=MIN_INTERVAL_S,
        aw_quota_max_run_timeout_s=MAX_RUN_TIMEOUT_S,
    )


@pytest.fixture
def fake_dns() -> FakeResolver:
    return FakeResolver(records={**FAKE_DNS, OTHER_HOST: ["127.0.0.1"]})


async def _editor(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws = await workspace_factory.create()
    return await as_workspace(ws.id, "editor")


async def test_outbound_http_is_limited_per_workspace_across_hosts(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    """Two Steps on one host and one on another share the Workspace's bucket of
    `aw_quota_http_per_min` tokens, so the third Step is deferred."""
    client = await _editor(workspace_factory, as_workspace)
    for path in ("/a", "/b", "/c"):
        scripted_http.echo(path)
    other = f"http://{OTHER_HOST}:{scripted_http.port}"
    workflow_id = await publish_workflow(
        client,
        graph(
            [
                node("a", "http", url=scripted_http.url("/a")),
                node("b", "http", url=f"{other}/b"),
                node("c", "http", url=scripted_http.url("/c")),
            ]
        ),
        name="Outbound",
    )
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}})
    assert response.status_code == 201, response.text
    run_id = response.json()["id"]

    await engine_harness.run_until_idle()

    steps = await steps_by_key(client, run_id)
    deferred = [key for key, step in steps.items() if step["deferrals"] == 1]
    succeeded = [key for key, step in steps.items() if step["status"] == "succeeded"]
    assert len(deferred) == 1, steps
    assert len(succeeded) == HTTP_PER_MIN


async def test_a_loop_over_the_items_quota_fails_the_step(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _editor(workspace_factory, as_workspace)
    body_id = await publish_workflow(client, graph([node("echo", "test.echo")]), name="Body")
    parent_id = await publish_workflow(
        client,
        graph([node("loop", "loop", workflow_id=body_id, items=f"[1..{LOOP_ITEMS + 1}]")]),
        name="Parent",
    )
    response = await client.post(f"{WORKFLOWS}/{parent_id}/runs", json={"payload": {}})
    assert response.status_code == 201, response.text
    run_id = response.json()["id"]

    await engine_harness.run_until_idle()

    step = (await steps_by_key(client, run_id))["loop"]
    assert step["error"]["error_class"] == "loop_items_too_many"


async def test_webhook_deliveries_over_the_quota_are_refused_per_minute(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
) -> None:
    client = await _editor(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(client, graph([node("e", "test.echo")]), name="Hook")
    enabled = await client.post(f"{WORKFLOWS}/{workflow_id}/enable")
    assert enabled.status_code == 200, enabled.text
    created = await client.post(
        f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "webhook", "config": {}}
    )
    assert created.status_code == 201, created.text
    path = urlsplit(created.json()["url"]).path

    for number in range(WEBHOOK_PER_MIN):
        accepted = await app_client.post(path, json={"n": number})
        assert accepted.status_code == 202, accepted.text
    refused = await app_client.post(path, json={"n": WEBHOOK_PER_MIN})
    assert refused.status_code == 429, refused.text


async def test_a_cron_schedule_under_the_interval_quota_is_refused(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    client = await _editor(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(client, graph([node("e", "test.echo")]), name="Cron")
    triggers = f"{WORKFLOWS}/{workflow_id}/triggers"

    short = await client.post(
        triggers, json={"kind": "cron", "config": {"expression": "*/5 * * * *"}}
    )
    assert short.status_code == 422, short.text
    fine = await client.post(
        triggers, json={"kind": "cron", "config": {"expression": "*/10 * * * *"}}
    )
    assert fine.status_code == 201, fine.text


async def test_a_poll_interval_under_the_quota_is_refused(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    scripted_http: ScriptedHttpServer,
) -> None:
    client = await _editor(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(client, graph([node("e", "test.echo")]), name="Poll")
    triggers = f"{WORKFLOWS}/{workflow_id}/triggers"

    def config(interval_s: int) -> dict[str, Any]:
        return {
            "request": {"url": scripted_http.url("/items")},
            "items": "items",
            "dedupe_key": "id",
            "interval_s": interval_s,
        }

    short = await client.post(triggers, json={"kind": "poll", "config": config(MIN_INTERVAL_S - 1)})
    assert short.status_code == 422, short.text
    fine = await client.post(triggers, json={"kind": "poll", "config": config(MIN_INTERVAL_S)})
    assert fine.status_code == 201, fine.text


async def test_a_run_timeout_over_the_quota_is_refused_with_422(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    client = await _editor(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(client, graph([node("e", "test.echo")]), name="Timeout")
    url = f"{WORKFLOWS}/{workflow_id}"

    over = await client.patch(url, json={"run_timeout_s": MAX_RUN_TIMEOUT_S + 1})
    assert over.status_code == 422, over.text
    assert over.json()["errors"][0]["path"] == "/run_timeout_s"
    accepted = await client.patch(url, json={"run_timeout_s": MAX_RUN_TIMEOUT_S})
    assert accepted.status_code == 200, accepted.text


async def test_raising_the_interval_quota_keeps_existing_cron_triggers_firing(
    db: TestDatabase,
    settings: Settings,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """The interval quota is checked when a Trigger is saved. Raising it later must not stop a
    Trigger that was valid when it was saved."""
    client = await _editor(workspace_factory, as_workspace)
    db.set_time(datetime(2026, 1, 1, 0, 1, tzinfo=UTC))
    workflow_id = await publish_workflow(client, graph([node("e", "test.echo")]), name="Cron")
    assert (await client.post(f"{WORKFLOWS}/{workflow_id}/enable")).status_code == 200
    created = await client.post(
        f"{WORKFLOWS}/{workflow_id}/triggers",
        json={"kind": "cron", "config": {"expression": "*/10 * * * *"}},
    )
    assert created.status_code == 201, created.text

    raised = settings.model_copy(update={"aw_quota_min_schedule_interval_s": 2 * MIN_INTERVAL_S})
    worker = engine_harness.new_worker("raised-quota", quotas=raised.quotas())
    db.set_time(datetime(2026, 1, 1, 0, 10, tzinfo=UTC))
    await worker.scheduler_tick()

    runs = (await client.get(f"{WORKFLOWS}/{workflow_id}/runs")).json()["items"]
    assert [run["trigger_kind"] for run in runs] == ["cron"]
