"""The space guard (ticket 31, spec "Data limits and storage"): above 70% of DB_STORAGE_BUDGET no
new Guest Workspaces, above 90% no new Runs. The used size is injected through settings in tests
(`db_storage_used_override`); production measures pg_database_size."""

from typing import Any

from httpx import AsyncClient

from autoworkflows.infra.settings import Settings
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.workflows import edge, graph, node, publish_workflow

GUESTS = "/api/v1/auth/guest"
WORKFLOWS = "/api/v1/workflows"


def _chain() -> dict[str, Any]:
    return graph([node("a"), node("b")], [edge("e", "a", "b")])


def _set_usage(settings: Settings, used: int) -> None:
    settings.db_storage_budget = 1000
    settings.db_storage_used_override = used


async def test_guest_creation_is_refused_above_seventy_percent(
    app_client: AsyncClient, settings: Settings
) -> None:
    _set_usage(settings, 701)

    response = await app_client.post(GUESTS)

    assert response.status_code == 503, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "storage_pressure"


async def test_guest_creation_is_allowed_at_seventy_percent(
    app_client: AsyncClient, settings: Settings
) -> None:
    _set_usage(settings, 700)

    response = await app_client.post(GUESTS)

    assert response.status_code == 201, response.text


async def test_runs_are_refused_above_ninety_percent_and_create_nothing(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    settings: Settings,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "owner")
    workflow_id = await publish_workflow(client, _chain())
    _set_usage(settings, 901)

    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}})

    assert response.status_code == 503, response.text
    assert response.json()["code"] == "storage_full"
    listed = await client.get(f"{WORKFLOWS}/{workflow_id}/runs")
    assert listed.json()["items"] == []


async def test_runs_are_accepted_at_ninety_percent(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    settings: Settings,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "owner")
    workflow_id = await publish_workflow(client, _chain())
    _set_usage(settings, 900)

    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}})

    assert response.status_code == 201, response.text


async def test_runs_are_still_accepted_above_seventy_percent(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    settings: Settings,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "owner")
    workflow_id = await publish_workflow(client, _chain())
    _set_usage(settings, 800)

    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}})

    assert response.status_code == 201, response.text
