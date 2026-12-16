"""Audit log: entries written with workspace setting changes, read API, rollback and isolation."""

from datetime import datetime

from httpx import AsyncClient

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.workflows import graph, node, publish_workflow

PATCH_URL = "/api/v1/workspace"
AUDIT_URL = "/api/v1/audit-log"


async def _rename(client: AsyncClient, name: str) -> None:
    response = await client.patch(PATCH_URL, json={"name": name})
    assert response.status_code == 200, response.text


async def _audit_items(client: AsyncClient, **params: str) -> list[dict]:
    response = await client.get(AUDIT_URL, params=params)
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def test_owner_rename_writes_one_audit_entry(
    db: TestDatabase, workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create(name="Test Workspace")
    owner = await as_workspace(ws.id)

    response = await owner.patch(PATCH_URL, json={"name": "Renamed"})
    assert response.status_code == 200
    assert response.json()["name"] == "Renamed"

    response = await owner.get(AUDIT_URL)
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    entry = items[0]
    assert entry["actor"] == "local"
    assert entry["action"] == "workspace.settings_changed"
    assert entry["target_type"] == "workspace"
    assert entry["target_id"] == str(ws.id)
    assert entry["diff"] == {"name": {"from": "Test Workspace", "to": "Renamed"}}
    assert datetime.fromisoformat(entry["created_at"]) == db.clock.now()
    assert response.json()["next_cursor"] is None


async def test_settings_change_is_audited_with_flat_field_names(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id)
    workflow_id = await publish_workflow(owner, graph([node("a")]))

    response = await owner.patch(PATCH_URL, json={"settings": {"error_workflow_id": workflow_id}})
    assert response.status_code == 200
    assert response.json()["settings"] == {"error_workflow_id": workflow_id}

    # Publishing the Workflow is audited too; only the settings change is checked here.
    items = [
        item for item in await _audit_items(owner) if item["action"] == "workspace.settings_changed"
    ]
    assert len(items) == 1
    assert items[0]["diff"] == {"settings.error_workflow_id": {"from": None, "to": workflow_id}}


async def test_noop_patch_writes_no_audit_entry(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create(name="Same")
    owner = await as_workspace(ws.id)

    response = await owner.patch(PATCH_URL, json={"name": "Same"})
    assert response.status_code == 200
    assert await _audit_items(owner) == []


async def test_name_too_long_is_rejected_and_audit_entry_rolls_back(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create(name="Original")
    owner = await as_workspace(ws.id)

    response = await owner.patch(PATCH_URL, json={"name": "x" * 150})
    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "name_too_long"

    current = await owner.get(PATCH_URL)
    assert current.json()["name"] == "Original"
    assert await _audit_items(owner) == []


async def test_audit_log_is_limited_to_the_current_workspace(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws_a = await workspace_factory.create(name="A")
    ws_b = await workspace_factory.create(name="B")
    owner_a = await as_workspace(ws_a.id)
    owner_b = await as_workspace(ws_b.id)

    await _rename(owner_a, "A renamed")
    await _rename(owner_b, "B renamed")
    await _rename(owner_b, "B renamed again")

    items_a = await _audit_items(owner_a)
    assert len(items_a) == 1
    assert items_a[0]["target_id"] == str(ws_a.id)

    items_b = await _audit_items(owner_b)
    assert len(items_b) == 2
    assert {item["target_id"] for item in items_b} == {str(ws_b.id)}


async def test_audit_log_pages_newest_first_with_cursor(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create(name="Start")
    owner = await as_workspace(ws.id)
    names = [f"name-{i}" for i in range(1, 6)]
    for name in names:
        await _rename(owner, name)

    seen: list[dict] = []
    cursor: str | None = None
    pages = 0
    while True:
        params = {"limit": "2"}
        if cursor is not None:
            params["cursor"] = cursor
        response = await owner.get(AUDIT_URL, params=params)
        assert response.status_code == 200
        body = response.json()
        assert len(body["items"]) <= 2
        seen.extend(body["items"])
        pages += 1
        cursor = body["next_cursor"]
        if cursor is None:
            break

    assert pages == 3
    assert [item["diff"]["name"]["to"] for item in seen] == list(reversed(names))
