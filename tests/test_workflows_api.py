"""Workflow CRUD, Draft validation and tenant isolation through the HTTP API."""

import uuid
from datetime import datetime, timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy import update

from autoworkflows.infra.schema import APP_NOW, workflows
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase

API = "/api/v1/workflows"
DEFAULT_DRAFT = {"schema_version": 1, "nodes": [], "edges": []}


def _node(key: str, **extra: Any) -> dict[str, Any]:
    return {
        "key": key,
        "type": "test.scripted",
        "type_version": 1,
        "config": {"outcome": "succeed"},
        **extra,
    }


def _edge(edge_id: str, src: str, port: str, dst: str) -> dict[str, Any]:
    return {"id": edge_id, "from": src, "port": port, "to": dst}


def _draft(
    nodes: list[dict[str, Any]], edges: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    return {"schema_version": 1, "nodes": nodes, "edges": edges or []}


async def _create(client: AsyncClient, name: str = "Workflow", **body: Any) -> dict[str, Any]:
    response = await client.post(API, json={"name": name, **body})
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


def _error_codes(response_body: dict[str, Any]) -> list[str]:
    return [e["code"] for e in response_body["errors"]]


# ---- create ----------------------------------------------------------------------------


async def test_create_without_draft_stores_the_default_empty_draft(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")

    created = await _create(client, name="Nightly sync")

    assert created["name"] == "Nightly sync"
    assert created["draft"] == DEFAULT_DRAFT
    assert created["enabled"] is False
    assert created["archived_at"] is None
    assert created["active_version_id"] is None
    assert created["max_concurrent_runs"] is None
    assert created["on_limit"] == "queue"
    assert created["run_timeout_s"] == 86400
    assert set(created) == {
        "id",
        "name",
        "draft",
        "enabled",
        "archived_at",
        "active_version_id",
        "max_concurrent_runs",
        "on_limit",
        "run_timeout_s",
        "output_expression",
        "created_at",
        "updated_at",
        "draft_issues",
    }
    # The empty default Draft has no nodes, so it is saved with one issue.
    assert [i["code"] for i in created["draft_issues"]] == ["node_count"]


async def test_valid_draft_is_saved_and_returned_unchanged_with_from_alias(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = _draft(
        [_node("start"), _node("finish", name="Finish", timeout_s=30)],
        [_edge("e1", "start", "alt", "finish")],
    )

    created = await _create(client, draft=draft)
    assert created["draft"] == draft

    fetched = (await client.get(f"{API}/{created['id']}")).json()
    assert fetched["draft"] == draft
    assert fetched["draft"]["edges"][0]["from"] == "start"


async def test_invalid_draft_saves_with_all_its_issues_and_reloads_with_them(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = _draft(
        [_node("Bad-Key"), _node("a"), _node("a"), {**_node("c"), "type": "nope"}],
        [
            _edge("e1", "a", "main", "missing"),
            _edge("e2", "a", "bogus", "a"),
        ],
    )

    response = await client.post(API, json={"name": "Broken", "draft": draft})

    assert response.status_code == 201, response.text
    created = response.json()
    assert created["draft"] == draft
    codes = {e["code"] for e in created["draft_issues"]}
    assert {
        "invalid_key",
        "duplicate_key",
        "unknown_node_type",
        "unknown_node",
        "invalid_port",
        "self_loop",
    } <= codes
    by_code = {e["code"]: e for e in created["draft_issues"]}
    assert by_code["invalid_key"]["node_key"] == "Bad-Key"
    assert by_code["invalid_key"]["path"] == "/nodes/0/key"
    assert by_code["unknown_node"]["edge_id"] == "e1"
    assert by_code["unknown_node"]["path"] == "/edges/0/to"
    assert by_code["invalid_port"]["edge_id"] == "e2"
    assert by_code["unknown_node_type"]["node_key"] == "c"

    fetched = (await client.get(f"{API}/{created['id']}")).json()
    assert fetched["draft_issues"] == created["draft_issues"]
    listed = (await client.get(API)).json()
    assert [w["id"] for w in listed["items"]] == [created["id"]]


async def test_invalid_config_saves_and_points_at_the_config_field(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = _draft([_node("a", config={"outcome": "maybe"})])

    created = await _create(client, name="Config", draft=draft)

    assert created["draft"] == draft
    issues = created["draft_issues"]
    assert issues[0]["code"] == "invalid_config"
    assert issues[0]["path"] == "/nodes/0/config/outcome"
    assert issues[0]["node_key"] == "a"


async def test_non_object_draft_is_graph_invalid_with_shape_error(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")

    response = await client.post(API, json={"name": "Shape", "draft": ["not", "a", "graph"]})

    assert response.status_code == 422
    assert response.json()["code"] == "graph_invalid"
    assert _error_codes(response.json()) == ["invalid_shape"]


async def test_oversized_draft_is_refused_on_create_and_on_patch(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    big = "x" * (512 * 1024)
    draft = _draft([_node("a", config={"outcome": "succeed", "output": big})])

    response = await client.post(API, json={"name": "Huge", "draft": draft})

    assert response.status_code == 422
    assert response.json()["code"] == "graph_invalid"
    assert "graph_too_large" in _error_codes(response.json())
    assert (await client.get(API)).json()["items"] == []

    kept = await _create(client, name="Small", draft=_draft([_node("ok")]))
    patched = await client.patch(f"{API}/{kept['id']}", json={"draft": draft})
    assert patched.status_code == 422
    assert "graph_too_large" in _error_codes(patched.json())
    fetched = (await client.get(f"{API}/{kept['id']}")).json()
    assert fetched["draft"] == _draft([_node("ok")])


async def test_name_is_required_and_bounded(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")

    empty = await client.post(API, json={"name": ""})
    too_long = await client.post(API, json={"name": "n" * 101})
    missing = await client.post(API, json={})

    assert empty.status_code == 422
    assert too_long.status_code == 422
    assert missing.status_code == 422
    assert empty.json()["code"] == "request_invalid"


# ---- roles -----------------------------------------------------------------------------


async def test_viewer_can_read_but_not_create_or_patch(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    viewer = await as_workspace(ws.id, "viewer")
    created = await _create(editor)

    assert (await viewer.post(API, json={"name": "Nope"})).status_code == 403
    patch = await viewer.patch(f"{API}/{created['id']}", json={"name": "Renamed"})
    assert patch.status_code == 403
    assert patch.json()["code"] == "forbidden"

    assert (await viewer.get(API)).status_code == 200
    assert (await viewer.get(f"{API}/{created['id']}")).status_code == 200


# ---- read and pagination ---------------------------------------------------------------


async def test_list_is_newest_first_and_paginates_by_cursor(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    created = [await _create(client, name=f"wf-{i}") for i in range(3)]

    first = (await client.get(API, params={"limit": 2})).json()
    assert [item["id"] for item in first["items"]] == [created[2]["id"], created[1]["id"]]
    assert first["next_cursor"] == created[1]["id"]

    second = (await client.get(API, params={"limit": 2, "cursor": first["next_cursor"]})).json()
    assert [item["id"] for item in second["items"]] == [created[0]["id"]]
    assert second["next_cursor"] is None


async def test_archived_workflows_are_excluded_unless_requested(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    live = await _create(client, name="live")
    archived = await _create(client, name="archived")
    async with db.owner_engine.begin() as conn:
        await conn.execute(
            update(workflows)
            .where(workflows.c.id == uuid.UUID(archived["id"]))
            .values(archived_at=APP_NOW)
        )

    default_ids = [i["id"] for i in (await client.get(API)).json()["items"]]
    with_archived = (await client.get(API, params={"include_archived": "true"})).json()

    assert default_ids == [live["id"]]
    assert {i["id"] for i in with_archived["items"]} == {live["id"], archived["id"]}


async def test_get_unknown_workflow_is_404_not_found(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "viewer")

    response = await client.get(f"{API}/0190f2a0-0000-7000-8000-000000000000")

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


async def test_workspace_b_cannot_see_or_change_workspace_a_workflows(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws_a = await workspace_factory.create(name="A")
    ws_b = await workspace_factory.create(name="B")
    a_editor = await as_workspace(ws_a.id, "editor")
    b_editor = await as_workspace(ws_b.id, "editor")
    a_workflow = await _create(a_editor, name="A's workflow")

    assert (await b_editor.get(f"{API}/{a_workflow['id']}")).status_code == 404
    patch = await b_editor.patch(f"{API}/{a_workflow['id']}", json={"name": "hijacked"})
    assert patch.status_code == 404
    assert [i["id"] for i in (await b_editor.get(API)).json()["items"]] == []

    still_a = (await a_editor.get(f"{API}/{a_workflow['id']}")).json()
    assert still_a["name"] == "A's workflow"


# ---- patch -----------------------------------------------------------------------------


async def test_patch_updates_settings_and_moves_updated_at(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    created = await _create(client)

    db.advance_time(timedelta(minutes=5))
    response = await client.patch(
        f"{API}/{created['id']}",
        json={
            "name": "Renamed",
            "max_concurrent_runs": 3,
            "on_limit": "drop",
            "run_timeout_s": 600,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Renamed"
    assert body["max_concurrent_runs"] == 3
    assert body["on_limit"] == "drop"
    assert body["run_timeout_s"] == 600
    assert body["created_at"] == created["created_at"]
    assert datetime.fromisoformat(body["updated_at"]) > datetime.fromisoformat(
        created["updated_at"]
    )


async def test_patch_null_max_concurrent_runs_clears_the_cap(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    created = await _create(client, max_concurrent_runs=2)

    response = await client.patch(f"{API}/{created['id']}", json={"max_concurrent_runs": None})

    assert response.status_code == 200
    assert response.json()["max_concurrent_runs"] is None


async def test_patch_valid_draft_is_saved_and_returned_unchanged(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    created = await _create(client)
    draft = _draft([_node("a"), _node("b")], [_edge("e1", "a", "main", "b")])

    response = await client.patch(f"{API}/{created['id']}", json={"draft": draft})

    assert response.status_code == 200
    assert response.json()["draft"] == draft
    fetched = (await client.get(f"{API}/{created['id']}")).json()
    assert fetched["draft"] == draft


async def test_patch_invalid_draft_saves_and_reloads_with_its_cycle(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    created = await _create(client, name="Keep me", draft=_draft([_node("ok")]))
    bad = _draft(
        [_node("a"), _node("b")],
        [_edge("e1", "a", "main", "b"), _edge("e2", "b", "main", "a")],
    )

    response = await client.patch(f"{API}/{created['id']}", json={"name": "Changed", "draft": bad})

    assert response.status_code == 200, response.text
    body = response.json()
    cycle_nodes = sorted(e["node_key"] for e in body["draft_issues"] if e["code"] == "cycle")
    assert cycle_nodes == ["a", "b"]

    fetched = (await client.get(f"{API}/{created['id']}")).json()
    assert fetched["name"] == "Changed"
    assert fetched["draft"] == bad
    assert fetched["draft_issues"] == body["draft_issues"]


async def test_a_valid_draft_has_no_issues(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    created = await _create(client, draft=_draft([_node("a")]))

    assert created["draft_issues"] == []
    patched = await client.patch(f"{API}/{created['id']}", json={"draft": _draft([_node("b")])})
    assert patched.json()["draft_issues"] == []


async def test_patch_rejects_explicit_nulls_on_required_fields(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    created = await _create(client)

    for body in ({"name": None}, {"draft": None}, {"on_limit": None}, {"run_timeout_s": None}):
        response = await client.patch(f"{API}/{created['id']}", json=body)
        assert response.status_code == 422, body
        assert response.json()["code"] == "request_invalid"


async def test_patch_rejects_out_of_range_settings(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    created = await _create(client)

    for body in (
        {"on_limit": "sometimes"},
        {"run_timeout_s": 0},
        {"run_timeout_s": 604801},
        {"max_concurrent_runs": 0},
    ):
        response = await client.patch(f"{API}/{created['id']}", json=body)
        assert response.status_code == 422, body


# ---- expressions and templates (rule 7) ------------------------------------------------


def _fan_out(b_config: dict[str, Any]) -> dict[str, Any]:
    """a -> b and a -> c. b is configured by b_config; c is b's sibling."""
    return _draft(
        [_node("a"), _node("b", config=b_config), _node("c")],
        [_edge("e1", "a", "main", "b"), _edge("e2", "a", "main", "c")],
    )


async def test_template_referencing_a_sibling_is_rejected_at_the_field(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = _fan_out({"outcome": "succeed", "params": {"msg": "hi {{ steps.c.output }}"}})

    response = await client.post(API, json={"name": "Sibling", "draft": draft})

    assert response.status_code == 201, response.text
    [error] = response.json()["draft_issues"]
    assert error["code"] == "template_non_ancestor"
    assert error["path"] == "/nodes/1/config/params/msg"
    assert error["node_key"] == "b"


async def test_template_referencing_an_ancestor_saves(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = _fan_out({"outcome": "succeed", "params": {"msg": "{{ steps.a.output }}"}})

    created = await _create(client, name="Ancestor", draft=draft)

    assert created["draft"] == draft


async def test_template_syntax_error_is_rejected_at_the_field(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = _fan_out({"outcome": "succeed", "params": {"msg": "oops {{ steps.a.output"}})

    response = await client.post(API, json={"name": "Unclosed", "draft": draft})

    assert response.status_code == 201, response.text
    assert [e["code"] for e in response.json()["draft_issues"]] == ["template_syntax"]
    assert response.json()["draft_issues"][0]["path"] == "/nodes/1/config/params/msg"


async def test_expression_field_syntax_error_is_rejected_at_the_field(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    draft = _draft([_node("a", config={"outcome": "succeed", "expression": "steps.a +"})])

    response = await client.post(API, json={"name": "Expr", "draft": draft})

    assert response.status_code == 201, response.text
    assert [e["code"] for e in response.json()["draft_issues"]] == ["expression_syntax"]
    assert response.json()["draft_issues"][0]["path"] == "/nodes/0/config/expression"


async def test_regex_re2_cannot_compile_is_unsupported_feature(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    expr = "$match(trigger.text, /(a)\\1/)"
    draft = _draft([_node("a", config={"outcome": "succeed", "expression": expr})])

    response = await client.post(API, json={"name": "Regex", "draft": draft})

    assert response.status_code == 201, response.text
    assert [e["code"] for e in response.json()["draft_issues"]] == ["unsupported_feature"]
