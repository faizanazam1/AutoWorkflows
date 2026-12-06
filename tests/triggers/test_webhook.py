"""Webhook Triggers (ticket 34): intake through /hooks/{token}, body handling, idempotency,
token rotation, the management API and tenancy. Driven through HTTP and run_until_idle only."""

import json
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import urlsplit

from httpx import AsyncClient

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.engine import EngineHarness
from tests.harness.workflows import graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
AUDIT = "/api/v1/audit-log"
MIB = 1024 * 1024


def _echo_graph() -> dict[str, Any]:
    return graph([node("e", "test.echo")])


async def _live_webhook(
    editor: AsyncClient, config: dict[str, Any] | None = None, name: str = "Hooked"
) -> tuple[str, dict[str, Any]]:
    """A published, enabled Workflow with one webhook Trigger. Returns (workflow_id, trigger)."""
    workflow_id = await publish_workflow(editor, _echo_graph(), name=name)
    enabled = await editor.post(f"{WORKFLOWS}/{workflow_id}/enable")
    assert enabled.status_code == 200, enabled.text
    created = await editor.post(
        f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "webhook", "config": config or {}}
    )
    assert created.status_code == 201, created.text
    trigger: dict[str, Any] = created.json()
    return workflow_id, trigger


def _path(url: str) -> str:
    return urlsplit(url).path


def _token(url: str) -> str:
    return _path(url).rsplit("/", 1)[1]


async def _steps(client: AsyncClient, run_id: str) -> dict[str, dict[str, Any]]:
    response = await client.get(f"{RUNS}/{run_id}/steps")
    assert response.status_code == 200, response.text
    return {step["node_key"]: step for step in response.json()["items"]}


async def _echo_trigger(
    editor: AsyncClient, engine_harness: EngineHarness, run_id: str
) -> dict[str, Any]:
    await engine_harness.run_until_idle()
    steps = await _steps(editor, run_id)
    output: dict[str, Any] = steps["e"]["output"]["trigger"]
    return output


async def _run_count(editor: AsyncClient, workflow_id: str) -> int:
    response = await editor.get(f"{WORKFLOWS}/{workflow_id}/runs")
    assert response.status_code == 200, response.text
    return len(response.json()["items"])


async def _chunked(total: int) -> AsyncIterator[bytes]:
    yield b"a" * total


# ---- intake: accepting deliveries -----------------------------------------------------------


async def test_create_returns_a_url_and_a_post_starts_a_run(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    workflow_id, trigger = await _live_webhook(editor)

    assert trigger["kind"] == "webhook"
    assert trigger["config"] == {
        "idempotency_header": None,
        "dedupe_on_body": False,
        "hmac": None,
    }
    assert _path(trigger["url"]).startswith("/hooks/")
    assert len(_token(trigger["url"])) == 43  # 32 random bytes, base64url, no padding

    response = await app_client.post(
        _path(trigger["url"]),
        json={"order": 7},
        headers={
            "Authorization": "Bearer should-not-leak",
            "Cookie": "aw_session=should-not-leak",
            "X-Forwarded-For": "203.0.113.9",
            "X-Custom": "kept",
        },
    )

    assert response.status_code == 202, response.text
    run_id = response.json()["run_id"]
    run = (await editor.get(f"{RUNS}/{run_id}")).json()
    assert run["trigger_kind"] == "webhook"
    assert run["workflow_id"] == workflow_id

    seen = await _echo_trigger(editor, engine_harness, run_id)
    assert seen["body"] == {"order": 7}
    assert seen["method"] == "POST"
    assert seen["query"] == {}
    assert seen["headers"]["x-custom"] == "kept"
    assert "authorization" not in seen["headers"]
    assert "cookie" not in seen["headers"]
    assert "x-forwarded-for" not in seen["headers"]
    assert (await editor.get(f"{RUNS}/{run_id}")).json()["status"] == "succeeded"


async def test_put_is_accepted_and_query_values_are_passed_through(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    _, trigger = await _live_webhook(editor)

    response = await app_client.put(_path(trigger["url"]) + "?a=1&a=2&b=x", json={"ok": True})

    assert response.status_code == 202, response.text
    seen = await _echo_trigger(editor, engine_harness, response.json()["run_id"])
    assert seen["method"] == "PUT"
    assert seen["query"] == {"a": ["1", "2"], "b": "x"}
    assert seen["body"] == {"ok": True}


async def test_form_text_and_empty_json_bodies_are_parsed(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    _, trigger = await _live_webhook(editor)
    url = _path(trigger["url"])

    form = await app_client.post(
        url,
        content=b"name=Ada&tag=x&tag=y",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    text_body = await app_client.post(
        url, content=b"hello there", headers={"Content-Type": "text/plain; charset=utf-8"}
    )
    empty_json = await app_client.post(
        url, content=b"", headers={"Content-Type": "application/json"}
    )

    assert form.status_code == text_body.status_code == empty_json.status_code == 202
    form_seen = await _echo_trigger(editor, engine_harness, form.json()["run_id"])
    assert form_seen["body"] == {"name": "Ada", "tag": ["x", "y"]}
    text_seen = await _echo_trigger(editor, engine_harness, text_body.json()["run_id"])
    assert text_seen["body"] == "hello there"
    empty_seen = await _echo_trigger(editor, engine_harness, empty_json.json()["run_id"])
    assert empty_seen["body"] is None


# ---- intake: refusals -----------------------------------------------------------------------


async def test_unknown_token_is_404(app_client: AsyncClient) -> None:
    response = await app_client.post("/hooks/not-a-real-token", json={})

    assert response.status_code == 404
    assert response.json()["code"] == "unknown_webhook"


async def test_disabled_workflow_is_410_until_it_is_enabled_again(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    workflow_id, trigger = await _live_webhook(editor)
    url = _path(trigger["url"])

    assert (await editor.post(f"{WORKFLOWS}/{workflow_id}/disable")).status_code == 200
    refused = await app_client.post(url, json={})
    assert refused.status_code == 410
    assert refused.json()["code"] == "workflow_unavailable"

    assert (await editor.post(f"{WORKFLOWS}/{workflow_id}/enable")).status_code == 200
    assert (await app_client.post(url, json={})).status_code == 202


async def test_archived_workflow_is_410(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    workflow_id, trigger = await _live_webhook(editor)

    assert (await editor.delete(f"{WORKFLOWS}/{workflow_id}")).status_code == 204

    response = await app_client.post(_path(trigger["url"]), json={})
    assert response.status_code == 410
    assert response.json()["code"] == "workflow_unavailable"


async def test_body_limit_is_one_mib_exactly(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    _, trigger = await _live_webhook(editor)
    url = _path(trigger["url"])
    headers = {"Content-Type": "text/plain"}

    at_limit = await app_client.post(url, content=b"a" * MIB, headers=headers)
    over_limit = await app_client.post(url, content=b"a" * (MIB + 1), headers=headers)
    streamed_over = await app_client.post(url, content=_chunked(MIB + 1), headers=headers)

    assert at_limit.status_code == 202, at_limit.text
    assert over_limit.status_code == 413
    assert over_limit.json()["code"] == "payload_too_large"
    assert streamed_over.status_code == 413


async def test_unsupported_or_missing_content_type_is_415(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    _, trigger = await _live_webhook(editor)
    url = _path(trigger["url"])

    xml = await app_client.post(url, content=b"<a/>", headers={"Content-Type": "application/xml"})
    missing = await app_client.post(url, content=b"{}")

    assert xml.status_code == 415
    assert xml.json()["code"] == "unsupported_media_type"
    assert missing.status_code == 415


async def test_invalid_json_is_400(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    _, trigger = await _live_webhook(editor)

    response = await app_client.post(
        _path(trigger["url"]), content=b"{not json", headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 400
    assert response.json()["code"] == "invalid_json"


# ---- idempotency ----------------------------------------------------------------------------


async def test_idempotency_key_with_the_same_body_returns_the_same_run(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    workflow_id, trigger = await _live_webhook(editor)
    url = _path(trigger["url"])
    headers = {"Idempotency-Key": "order-1"}

    first = await app_client.post(url, json={"n": 1}, headers=headers)
    second = await app_client.post(url, json={"n": 1}, headers=headers)

    assert first.status_code == 202
    assert second.status_code == 200
    assert second.json()["run_id"] == first.json()["run_id"]
    assert await _run_count(editor, workflow_id) == 1


async def test_idempotency_key_with_a_different_body_is_409(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    workflow_id, trigger = await _live_webhook(editor)
    url = _path(trigger["url"])
    headers = {"Idempotency-Key": "order-2"}

    await app_client.post(url, json={"n": 1}, headers=headers)
    reused = await app_client.post(url, json={"n": 2}, headers=headers)

    assert reused.status_code == 409
    assert reused.json()["code"] == "idempotency_key_reused"
    assert await _run_count(editor, workflow_id) == 1


async def test_configured_header_dedupes_and_wins_over_idempotency_key(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    workflow_id, trigger = await _live_webhook(
        editor, config={"idempotency_header": "X-GitHub-Delivery"}
    )
    url = _path(trigger["url"])

    first = await app_client.post(url, json={"event": "push"}, headers={"X-GitHub-Delivery": "d-1"})
    # Same delivery id, and a different Idempotency-Key: the configured header decides.
    repeat = await app_client.post(
        url,
        json={"event": "push"},
        headers={"X-GitHub-Delivery": "d-1", "Idempotency-Key": "ignored"},
    )
    other_delivery = await app_client.post(
        url, json={"event": "push"}, headers={"X-GitHub-Delivery": "d-2"}
    )

    assert first.status_code == 202
    assert repeat.status_code == 200
    assert repeat.json()["run_id"] == first.json()["run_id"]
    assert other_delivery.status_code == 202
    assert await _run_count(editor, workflow_id) == 2


async def test_no_key_means_no_deduplication(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    workflow_id, trigger = await _live_webhook(editor)
    url = _path(trigger["url"])

    first = await app_client.post(url, json={"same": True})
    second = await app_client.post(url, json={"same": True})

    assert first.status_code == second.status_code == 202
    assert first.json()["run_id"] != second.json()["run_id"]
    assert await _run_count(editor, workflow_id) == 2


async def test_dedupe_on_body_is_opt_in_and_keyed_on_the_body(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    workflow_id, trigger = await _live_webhook(editor, config={"dedupe_on_body": True})
    url = _path(trigger["url"])

    first = await app_client.post(url, json={"sku": "A-1"})
    identical = await app_client.post(url, json={"sku": "A-1"})
    different = await app_client.post(url, json={"sku": "A-2"})

    assert first.status_code == 202
    assert identical.status_code == 200
    assert identical.json()["run_id"] == first.json()["run_id"]
    assert different.status_code == 202
    assert await _run_count(editor, workflow_id) == 2


async def test_patch_turns_on_body_dedupe_for_later_deliveries(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    _, trigger = await _live_webhook(editor)
    url = _path(trigger["url"])

    patched = await editor.patch(
        f"/api/v1/triggers/{trigger['id']}", json={"config": {"dedupe_on_body": True}}
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["config"] == {
        "idempotency_header": None,
        "dedupe_on_body": True,
        "hmac": None,
    }

    first = await app_client.post(url, json={"x": 1})
    second = await app_client.post(url, json={"x": 1})
    assert first.status_code == 202
    assert second.status_code == 200


# ---- management -----------------------------------------------------------------------------


async def test_unknown_config_fields_are_refused(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(editor, _echo_graph())

    response = await editor.post(
        f"{WORKFLOWS}/{workflow_id}/triggers",
        json={"kind": "webhook", "config": {"hmac_secret_name": "x"}},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_trigger_config"


async def test_poll_kind_needs_a_valid_poll_config(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    # Poll is available (ticket 54, tests/triggers/test_polling_triggers.py): an empty config is
    # refused as a poll config, not as an unknown kind.
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(editor, _echo_graph())

    response = await editor.post(f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "poll"})

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_trigger_config"


async def test_delete_stops_the_url_from_working(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    workflow_id, trigger = await _live_webhook(editor)

    deleted = await editor.delete(f"/api/v1/triggers/{trigger['id']}")
    assert deleted.status_code == 204

    assert (await app_client.post(_path(trigger["url"]), json={})).status_code == 404
    listed = await editor.get(f"{WORKFLOWS}/{workflow_id}/triggers")
    assert listed.json()["items"] == []


async def test_rotate_revokes_the_old_token_at_once_and_is_audited_without_tokens(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    _, trigger = await _live_webhook(owner)
    old_url = _path(trigger["url"])
    old_token = _token(trigger["url"])

    rotated = await owner.post(f"/api/v1/triggers/{trigger['id']}/rotate")
    assert rotated.status_code == 200, rotated.text
    new_url = _path(rotated.json()["url"])
    new_token = _token(rotated.json()["url"])
    assert new_token != old_token

    assert (await app_client.post(old_url, json={})).status_code == 404
    accepted = await app_client.post(new_url, json={"after": "rotation"})
    assert accepted.status_code == 202
    assert await _echo_trigger(owner, engine_harness, accepted.json()["run_id"]) is not None

    audit = (await owner.get(AUDIT)).json()["items"]
    actions = [item["action"] for item in audit]
    assert "trigger.created" in actions
    assert "trigger.token_rotated" in actions
    audit_text = json.dumps(audit)
    assert old_token not in audit_text
    assert new_token not in audit_text


async def test_viewer_reads_but_cannot_change_triggers(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    viewer = await as_workspace(ws.id, "viewer")
    workflow_id, trigger = await _live_webhook(editor)

    assert (await viewer.get(f"{WORKFLOWS}/{workflow_id}/triggers")).status_code == 200
    create = await viewer.post(
        f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "webhook", "config": {}}
    )
    rotate = await viewer.post(f"/api/v1/triggers/{trigger['id']}/rotate")

    assert create.status_code == 403
    assert rotate.status_code == 403


async def test_another_workspace_cannot_see_or_change_triggers(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws_a = await workspace_factory.create()
    ws_b = await workspace_factory.create()
    editor_a = await as_workspace(ws_a.id, "editor")
    editor_b = await as_workspace(ws_b.id, "editor")
    workflow_id, trigger = await _live_webhook(editor_a)

    assert (await editor_b.get(f"{WORKFLOWS}/{workflow_id}/triggers")).status_code == 404
    assert (await editor_b.post(f"/api/v1/triggers/{trigger['id']}/rotate")).status_code == 404
    assert (await editor_b.delete(f"/api/v1/triggers/{trigger['id']}")).status_code == 404
    assert (
        await editor_b.patch(f"/api/v1/triggers/{trigger['id']}", json={"config": {}})
    ).status_code == 404


async def test_viewer_list_hides_the_url_and_editor_list_shows_it(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    viewer = await as_workspace(ws.id, "viewer")
    workflow_id, trigger = await _live_webhook(editor)

    viewer_items = (await viewer.get(f"{WORKFLOWS}/{workflow_id}/triggers")).json()["items"]
    editor_items = (await editor.get(f"{WORKFLOWS}/{workflow_id}/triggers")).json()["items"]

    assert viewer_items[0]["id"] == trigger["id"]
    assert viewer_items[0]["url"] is None
    assert editor_items[0]["url"] == trigger["url"]
