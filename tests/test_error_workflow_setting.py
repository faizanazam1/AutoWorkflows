"""The Workspace setting `error_workflow_id` (ticket 29, spec "Error workflow"): owners name a
published, non-archived Workflow of their Workspace, or clear it. Changes are audited."""

import uuid

from httpx import AsyncClient, Response

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.workflows import graph, node, publish_workflow

PATCH_URL = "/api/v1/workspace"
AUDIT_URL = "/api/v1/audit-log"
WORKFLOWS = "/api/v1/workflows"


async def _published(client: AsyncClient, name: str = "Alerts") -> str:
    return await publish_workflow(client, graph([node("a")]), name=name)


async def _set_error_workflow(client: AsyncClient, workflow_id: str | None) -> Response:
    return await client.patch(PATCH_URL, json={"settings": {"error_workflow_id": workflow_id}})


async def test_owner_names_a_published_workflow_and_the_audit_records_it(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)
    alerts_id = await _published(owner)

    response = await _set_error_workflow(owner, alerts_id)
    assert response.status_code == 200, response.text
    assert response.json()["settings"] == {"error_workflow_id": alerts_id}

    current = await owner.get(PATCH_URL)
    assert current.json()["settings"] == {"error_workflow_id": alerts_id}

    audit = (await owner.get(AUDIT_URL)).json()["items"]
    settings_entries = [e for e in audit if "settings.error_workflow_id" in e["diff"]]
    assert len(settings_entries) == 1
    assert settings_entries[0]["diff"] == {
        "settings.error_workflow_id": {"from": None, "to": alerts_id}
    }


async def test_null_clears_the_error_workflow(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)
    alerts_id = await _published(owner)
    assert (await _set_error_workflow(owner, alerts_id)).status_code == 200

    response = await _set_error_workflow(owner, None)
    assert response.status_code == 200, response.text
    assert response.json()["settings"] == {"error_workflow_id": None}


async def test_a_draft_only_workflow_is_refused(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)
    created = await owner.post(WORKFLOWS, json={"name": "Draft only", "draft": graph([node("a")])})
    assert created.status_code == 201, created.text

    response = await _set_error_workflow(owner, created.json()["id"])
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "error_workflow_invalid"
    assert (await owner.get(PATCH_URL)).json()["settings"] == {"error_workflow_id": None}


async def test_an_archived_workflow_is_refused(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)
    alerts_id = await _published(owner)
    assert (await owner.delete(f"{WORKFLOWS}/{alerts_id}")).status_code == 204

    response = await _set_error_workflow(owner, alerts_id)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "error_workflow_invalid"


async def test_an_unknown_workflow_is_refused(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)

    response = await _set_error_workflow(owner, str(uuid.uuid4()))
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "error_workflow_invalid"


async def test_a_workflow_of_another_workspace_is_refused(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws_a = await workspace_factory.create()
    ws_b = await workspace_factory.create()
    owner_a = await as_workspace(ws_a.id, "owner", user_id=ws_a.owner_user_id)
    owner_b = await as_workspace(ws_b.id, "owner", user_id=ws_b.owner_user_id)
    foreign_id = await _published(owner_b, name="Foreign")

    response = await _set_error_workflow(owner_a, foreign_id)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "error_workflow_invalid"


async def test_only_owners_may_set_the_error_workflow(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)
    editor = await as_workspace(ws.id, "editor")
    alerts_id = await _published(owner)

    response = await _set_error_workflow(editor, alerts_id)
    assert response.status_code == 403, response.text
