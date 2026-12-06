"""Publish, Versions, rollback, enable and disable, and archive, through the HTTP API.

The one database peek is the immutability test: it runs an UPDATE through the api role to show
that the trigger, not the API, is what refuses it.
"""

import hashlib
import json
from datetime import datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from autoworkflows.infra.tenancy import tenant_transaction
from tests.harness.auth import AsWorkspace, CreatedWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase

API = "/api/v1/workflows"
AUDIT_URL = "/api/v1/audit-log"


def _node(key: str, **extra: Any) -> dict[str, Any]:
    return {
        "key": key,
        "type": "test.scripted",
        "type_version": 1,
        "config": {"outcome": "succeed"},
        **extra,
    }


def _draft(nodes: list[dict[str, Any]]) -> dict[str, Any]:
    return {"schema_version": 1, "nodes": nodes, "edges": []}


def _url(workflow_id: str, *parts: str) -> str:
    return "/".join([API, workflow_id, *parts])


async def _create(client: AsyncClient, name: str = "Versioned") -> dict[str, Any]:
    response = await client.post(API, json={"name": name})
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


async def _set_draft(client: AsyncClient, workflow_id: str, draft: dict[str, Any]) -> None:
    response = await client.patch(f"{API}/{workflow_id}", json={"draft": draft})
    assert response.status_code == 200, response.text


async def _publish(client: AsyncClient, workflow_id: str) -> dict[str, Any]:
    response = await client.post(_url(workflow_id, "publish"))
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


async def _publish_draft(
    client: AsyncClient, workflow_id: str, draft: dict[str, Any]
) -> dict[str, Any]:
    await _set_draft(client, workflow_id, draft)
    return await _publish(client, workflow_id)


async def _workflow(client: AsyncClient, workflow_id: str) -> dict[str, Any]:
    response = await client.get(f"{API}/{workflow_id}")
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def _audit_for(owner: AsyncClient, workflow_id: str) -> list[dict[str, Any]]:
    """Audit entries about one Workflow, oldest first."""
    response = await owner.get(AUDIT_URL, params={"limit": "200"})
    assert response.status_code == 200, response.text
    items = [i for i in response.json()["items"] if i["target_id"] == workflow_id]
    return list(reversed(items))


def _error_codes(body: dict[str, Any]) -> list[str]:
    return [e["code"] for e in body["errors"]]


# ---- publish ---------------------------------------------------------------------------


async def test_publish_creates_version_one_and_makes_it_active(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    created = await _create(client)
    draft = _draft([_node("start")])

    version = await _publish_draft(client, created["id"], draft)

    assert version["version_no"] == 1
    assert version["kind"] == "published"
    assert version["workflow_id"] == created["id"]
    assert version["graph"] == draft
    assert version["output_expression"] is None
    canonical = json.dumps(
        {"graph": draft, "output_expression": None}, sort_keys=True, separators=(",", ":")
    )
    assert version["content_hash"] == hashlib.sha256(canonical.encode()).hexdigest()
    assert set(version) == {
        "id",
        "workflow_id",
        "version_no",
        "kind",
        "content_hash",
        "created_at",
        "graph",
        "output_expression",
    }

    workflow = await _workflow(client, created["id"])
    assert workflow["active_version_id"] == version["id"]


async def test_edit_and_republish_makes_version_two_active_and_lists_newest_first(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    created = await _create(client)
    first = await _publish_draft(client, created["id"], _draft([_node("a")]))
    second = await _publish_draft(client, created["id"], _draft([_node("b")]))

    assert second["version_no"] == 2
    assert (await _workflow(client, created["id"]))["active_version_id"] == second["id"]

    listing = (await client.get(_url(created["id"], "versions"))).json()
    assert [item["id"] for item in listing["items"]] == [second["id"], first["id"]]
    assert [item["is_active"] for item in listing["items"]] == [True, False]
    assert all("graph" not in item for item in listing["items"])

    paged = (await client.get(_url(created["id"], "versions"), params={"limit": 1})).json()
    assert [item["id"] for item in paged["items"]] == [second["id"]]
    assert paged["next_cursor"] == second["id"]
    rest = (
        await client.get(
            _url(created["id"], "versions"),
            params={"limit": 1, "cursor": paged["next_cursor"]},
        )
    ).json()
    assert [item["id"] for item in rest["items"]] == [first["id"]]
    assert rest["next_cursor"] is None

    old = (await client.get(_url(created["id"], "versions", first["id"]))).json()
    assert old["graph"] == _draft([_node("a")])
    assert old["is_active"] is False


async def test_version_numbers_are_per_workflow(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    first_wf = await _create(client, name="first")
    second_wf = await _create(client, name="second")

    await _publish_draft(client, first_wf["id"], _draft([_node("a")]))
    other = await _publish_draft(client, second_wf["id"], _draft([_node("a")]))

    assert other["version_no"] == 1


async def test_invalid_draft_publish_is_422_and_creates_no_version(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    created = await _create(client)

    # A new Workflow has the empty default Draft, which violates rule 1.
    response = await client.post(_url(created["id"], "publish"))

    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["code"] == "graph_invalid"
    assert "node_count" in _error_codes(body)

    listing = (await client.get(_url(created["id"], "versions"))).json()
    assert listing["items"] == []
    assert (await _workflow(client, created["id"]))["active_version_id"] is None


async def test_an_invalid_draft_saves_but_cannot_be_published(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    cyclic = {
        "schema_version": 1,
        "nodes": [_node("a"), _node("b")],
        "edges": [
            {"id": "e1", "from": "a", "port": "main", "to": "b"},
            {"id": "e2", "from": "b", "port": "main", "to": "a"},
        ],
    }
    created = await _create(client)

    saved = await client.patch(_url(created["id"]), json={"draft": cyclic})
    assert saved.status_code == 200, saved.text
    assert {e["code"] for e in saved.json()["draft_issues"]} == {"cycle"}

    published = await client.post(_url(created["id"], "publish"))
    assert published.status_code == 422
    assert published.json()["code"] == "graph_invalid"
    assert {e["code"] for e in published.json()["errors"]} == {"cycle"}

    listing = (await client.get(_url(created["id"], "versions"))).json()
    assert listing["items"] == []
    reloaded = await _workflow(client, created["id"])
    assert reloaded["draft"] == cyclic
    assert reloaded["active_version_id"] is None


# ---- immutability ----------------------------------------------------------------------


async def test_versions_cannot_be_updated_even_through_the_api_role(
    db: TestDatabase, workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    created = await _create(client)
    version = await _publish_draft(client, created["id"], _draft([_node("a")]))

    with pytest.raises(DBAPIError, match="workflow versions are immutable"):
        async with tenant_transaction(db.api_engine, ws.id) as conn:
            await conn.execute(
                text("UPDATE workflow_versions SET content_hash = 'tampered' WHERE id = :id"),
                {"id": version["id"]},
            )

    stored = (await client.get(_url(created["id"], "versions", version["id"]))).json()
    assert stored["content_hash"] == version["content_hash"]


# ---- rollback --------------------------------------------------------------------------


async def test_rollback_points_active_at_an_older_version_without_a_new_row(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    created = await _create(client)
    first = await _publish_draft(client, created["id"], _draft([_node("a")]))
    await _publish_draft(client, created["id"], _draft([_node("b")]))

    response = await client.post(_url(created["id"], "rollback"), json={"version_id": first["id"]})

    assert response.status_code == 200, response.text
    assert response.json()["active_version_id"] == first["id"]
    assert (await _workflow(client, created["id"]))["active_version_id"] == first["id"]
    listing = (await client.get(_url(created["id"], "versions"))).json()
    assert len(listing["items"]) == 2
    assert [item["is_active"] for item in listing["items"]] == [False, True]


async def test_rollback_to_unknown_or_foreign_version_is_404(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    one = await _create(client, name="one")
    two = await _create(client, name="two")
    other_version = await _publish_draft(client, two["id"], _draft([_node("a")]))
    await _publish_draft(client, one["id"], _draft([_node("a")]))

    foreign = await client.post(
        _url(one["id"], "rollback"), json={"version_id": other_version["id"]}
    )
    missing = await client.post(
        _url(one["id"], "rollback"), json={"version_id": "0190f2a0-0000-7000-8000-000000000000"}
    )

    assert foreign.status_code == 404
    assert missing.status_code == 404
    assert foreign.json()["code"] == "not_found"


# ---- enable and disable ----------------------------------------------------------------


async def test_enable_needs_a_published_version(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    created = await _create(client)

    response = await client.post(_url(created["id"], "enable"))

    assert response.status_code == 409
    assert response.json()["code"] == "not_published"
    assert (await _workflow(client, created["id"]))["enabled"] is False


async def test_enable_and_disable_toggle_and_only_real_changes_are_audited(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)
    created = await _create(owner)
    await _publish_draft(owner, created["id"], _draft([_node("a")]))

    enabled = await owner.post(_url(created["id"], "enable"))
    again = await owner.post(_url(created["id"], "enable"))
    disabled = await owner.post(_url(created["id"], "disable"))
    disabled_again = await owner.post(_url(created["id"], "disable"))

    assert enabled.json()["enabled"] is True
    assert again.status_code == 200
    assert again.json()["enabled"] is True
    assert disabled.json()["enabled"] is False
    assert disabled_again.json()["enabled"] is False
    assert (await _workflow(owner, created["id"]))["enabled"] is False

    actions = [e["action"] for e in await _audit_for(owner, created["id"])]
    assert actions == ["workflow.published", "workflow.enabled", "workflow.disabled"]


# ---- archive ---------------------------------------------------------------------------


async def test_archive_soft_deletes_and_blocks_further_changes(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    created = await _create(client)
    first = await _publish_draft(client, created["id"], _draft([_node("a")]))
    await _publish_draft(client, created["id"], _draft([_node("b")]))
    await client.post(_url(created["id"], "enable"))

    deleted = await client.delete(f"{API}/{created['id']}")
    again = await client.delete(f"{API}/{created['id']}")

    assert deleted.status_code == 204
    assert again.status_code == 204
    fetched = await _workflow(client, created["id"])
    assert fetched["archived_at"] is not None
    assert fetched["enabled"] is False

    patch = await client.patch(f"{API}/{created['id']}", json={"name": "Renamed"})
    assert patch.status_code == 409
    assert patch.json()["code"] == "workflow_archived"
    assert (await client.post(_url(created["id"], "publish"))).status_code == 409
    assert (await client.post(_url(created["id"], "enable"))).status_code == 409
    rollback = await client.post(_url(created["id"], "rollback"), json={"version_id": first["id"]})
    assert rollback.status_code == 409
    assert rollback.json()["code"] == "workflow_archived"

    default_ids = [i["id"] for i in (await client.get(API)).json()["items"]]
    assert created["id"] not in default_ids
    with_archived = (await client.get(API, params={"include_archived": "true"})).json()
    assert created["id"] in [i["id"] for i in with_archived["items"]]


async def test_archive_is_audited_once(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)
    created = await _create(owner)

    await owner.delete(f"{API}/{created['id']}")
    await owner.delete(f"{API}/{created['id']}")

    actions = [e["action"] for e in await _audit_for(owner, created["id"])]
    assert actions == ["workflow.archived"]


# ---- roles -----------------------------------------------------------------------------


async def test_viewer_can_read_versions_but_not_mutate(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    viewer = await as_workspace(ws.id, "viewer")
    created = await _create(editor)
    version = await _publish_draft(editor, created["id"], _draft([_node("a")]))
    wf = created["id"]

    assert (await viewer.post(_url(wf, "publish"))).status_code == 403
    rollback = await viewer.post(_url(wf, "rollback"), json={"version_id": version["id"]})
    assert rollback.status_code == 403
    assert rollback.json()["code"] == "forbidden"
    assert (await viewer.post(_url(wf, "enable"))).status_code == 403
    assert (await viewer.post(_url(wf, "disable"))).status_code == 403
    assert (await viewer.delete(f"{API}/{wf}")).status_code == 403

    assert (await viewer.get(_url(wf, "versions"))).status_code == 200
    assert (await viewer.get(_url(wf, "versions", version["id"]))).status_code == 200
    assert (await _workflow(viewer, wf))["archived_at"] is None


# ---- tenancy ---------------------------------------------------------------------------


async def test_workspace_b_gets_404_on_workspace_a_version_routes(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws_a: CreatedWorkspace = await workspace_factory.create(name="A")
    ws_b: CreatedWorkspace = await workspace_factory.create(name="B")
    a_editor = await as_workspace(ws_a.id, "editor")
    b_editor = await as_workspace(ws_b.id, "editor")
    created = await _create(a_editor)
    version = await _publish_draft(a_editor, created["id"], _draft([_node("a")]))
    wf = created["id"]

    assert (await b_editor.get(_url(wf, "versions"))).status_code == 404
    assert (await b_editor.get(_url(wf, "versions", version["id"]))).status_code == 404
    assert (await b_editor.post(_url(wf, "publish"))).status_code == 404
    rollback = await b_editor.post(_url(wf, "rollback"), json={"version_id": version["id"]})
    assert rollback.status_code == 404
    assert (await b_editor.post(_url(wf, "enable"))).status_code == 404
    assert (await b_editor.post(_url(wf, "disable"))).status_code == 404
    assert (await b_editor.delete(f"{API}/{wf}")).status_code == 404

    still = await _workflow(a_editor, wf)
    assert still["active_version_id"] == version["id"]
    assert still["archived_at"] is None


async def test_version_of_another_workflow_is_404(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    one = await _create(client, name="one")
    two = await _create(client, name="two")
    version = await _publish_draft(client, one["id"], _draft([_node("a")]))

    response = await client.get(_url(two["id"], "versions", version["id"]))

    assert response.status_code == 404


# ---- audit -----------------------------------------------------------------------------


async def test_audit_entries_record_publish_rollback_enable_disable_and_archive(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)
    created = await _create(owner)
    wf = created["id"]
    first = await _publish_draft(owner, wf, _draft([_node("a")]))
    second = await _publish_draft(owner, wf, _draft([_node("b")]))
    await owner.post(_url(wf, "rollback"), json={"version_id": first["id"]})
    await owner.post(_url(wf, "enable"))
    await owner.post(_url(wf, "disable"))
    await owner.delete(f"{API}/{wf}")

    entries = await _audit_for(owner, wf)

    assert [e["action"] for e in entries] == [
        "workflow.published",
        "workflow.published",
        "workflow.rolled_back",
        "workflow.enabled",
        "workflow.disabled",
        "workflow.archived",
    ]
    assert entries[0]["diff"] == {"version_no": 1, "version_id": first["id"]}
    assert entries[1]["diff"] == {"version_no": 2, "version_id": second["id"]}
    assert entries[2]["diff"] == {
        "from_version_id": second["id"],
        "to_version_id": first["id"],
    }
    assert entries[3]["diff"] == {"enabled": {"from": False, "to": True}}
    assert entries[4]["diff"] == {"enabled": {"from": True, "to": False}}
    assert entries[5]["diff"] == {"archived": {"from": False, "to": True}}
    for entry in entries:
        assert entry["actor_user_id"] == str(ws.owner_user_id)
        assert entry["actor_api_key_id"] is None
        assert entry["target_type"] == "workflow"


async def test_rollback_to_the_active_version_writes_no_audit(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)
    created = await _create(owner)
    wf = created["id"]
    current = await _publish_draft(owner, wf, _draft([_node("a")]))

    response = await owner.post(_url(wf, "rollback"), json={"version_id": current["id"]})

    assert response.status_code == 200
    assert [e["action"] for e in await _audit_for(owner, wf)] == ["workflow.published"]


async def test_publish_times_come_from_the_database_clock(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    created = await _create(client)

    first = await _publish_draft(client, created["id"], _draft([_node("a")]))
    db.advance_time(timedelta(minutes=10))
    second = await _publish_draft(client, created["id"], _draft([_node("b")]))

    gap = datetime.fromisoformat(second["created_at"]) - datetime.fromisoformat(first["created_at"])
    assert gap == timedelta(minutes=10)


# ---- author of a version, and Body Workflow updates (ticket 55) -------------------------------


async def test_version_listing_names_the_author_by_email(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor", user_id=ws.owner_user_id)
    created = await _create(client)
    version = await _publish_draft(client, created["id"], _draft([_node("a")]))

    listing = (await client.get(_url(created["id"], "versions"))).json()

    assert listing["items"][0]["id"] == version["id"]
    assert listing["items"][0]["created_by"] == str(ws.owner_user_id)
    assert listing["items"][0]["created_by_email"] == f"owner-{ws.owner_user_id}@example.test"


async def test_version_listing_has_no_author_for_a_version_without_one(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    created = await _create(client)
    await _publish_draft(client, created["id"], _draft([_node("a")]))

    listing = (await client.get(_url(created["id"], "versions"))).json()

    assert listing["items"][0]["created_by"] is None
    assert listing["items"][0]["created_by_email"] is None


def _body_draft(body_id: str) -> dict[str, Any]:
    node = {
        "key": "sub",
        "type": "subworkflow",
        "type_version": 1,
        "config": {"workflow_id": body_id},
    }
    return _draft([node])


async def test_body_updates_lists_a_body_whose_active_version_moved_on(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    body = await _create(client, name="Body")
    await _publish_draft(client, body["id"], _draft([_node("a")]))
    parent = await _create(client, name="Parent")
    await _publish_draft(client, parent["id"], _body_draft(body["id"]))

    assert (await client.get(_url(parent["id"], "body-updates"))).json() == []

    await _publish_draft(client, body["id"], _draft([_node("b")]))
    response = await client.get(_url(parent["id"], "body-updates"))

    assert response.status_code == 200, response.text
    assert response.json() == [
        {
            "workflow_id": body["id"],
            "name": "Body",
            "pinned_version_no": 1,
            "active_version_no": 2,
        }
    ]


async def test_body_updates_is_empty_once_the_parent_is_republished(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    body = await _create(client, name="Body")
    await _publish_draft(client, body["id"], _draft([_node("a")]))
    parent = await _create(client, name="Parent")
    await _publish_draft(client, parent["id"], _body_draft(body["id"]))
    await _publish_draft(client, body["id"], _draft([_node("b")]))

    await _publish(client, parent["id"])

    assert (await client.get(_url(parent["id"], "body-updates"))).json() == []


async def test_body_updates_is_empty_for_an_unpublished_parent_and_for_no_bodies(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    unpublished = await _create(client, name="Draft only")
    plain = await _create(client, name="No bodies")
    await _publish_draft(client, plain["id"], _draft([_node("a")]))

    response = await client.get(_url(unpublished["id"], "body-updates"))
    assert response.status_code == 200
    assert response.json() == []
    assert (await client.get(_url(plain["id"], "body-updates"))).json() == []
