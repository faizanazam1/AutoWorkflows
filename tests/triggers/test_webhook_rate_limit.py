"""Webhook intake rate limit (ticket 38, spec "Triggers"): 60 deliveries a minute per Trigger, then
429 with Retry-After. Driven through /hooks/{token} and db.advance_time only."""

from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

from httpx import AsyncClient

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.workflows import graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
PER_MINUTE = 60


async def _live_webhook(editor: AsyncClient) -> tuple[str, dict[str, Any]]:
    workflow_id = await publish_workflow(editor, graph([node("e", "test.echo")]))
    enabled = await editor.post(f"{WORKFLOWS}/{workflow_id}/enable")
    assert enabled.status_code == 200, enabled.text
    created = await editor.post(
        f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "webhook", "config": {}}
    )
    assert created.status_code == 201, created.text
    trigger: dict[str, Any] = created.json()
    return workflow_id, trigger


def _path(url: str) -> str:
    return urlsplit(url).path


async def test_the_61st_delivery_in_a_minute_is_refused_with_429_and_retry_after(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
    db: TestDatabase,
) -> None:
    editor = await as_workspace((await workspace_factory.create()).id, "editor")
    workflow_id, trigger = await _live_webhook(editor)
    path = _path(trigger["url"])

    for number in range(PER_MINUTE):
        response = await app_client.post(path, json={"n": number})
        assert response.status_code == 202, response.text

    refused = await app_client.post(path, json={"n": PER_MINUTE})

    assert refused.status_code == 429, refused.text
    assert refused.json()["code"] == "rate_limited"
    assert refused.headers["retry-after"] == "1"
    listed = await editor.get(f"{WORKFLOWS}/{workflow_id}/runs", params={"limit": 100})
    assert len(listed.json()["items"]) == PER_MINUTE

    # One token refills per second, so the next delivery after a second is accepted.
    db.advance_time(timedelta(seconds=1))
    accepted = await app_client.post(path, json={"n": PER_MINUTE + 1})
    assert accepted.status_code == 202, accepted.text
    assert (await editor.get(f"{RUNS}/{accepted.json()['run_id']}")).status_code == 200


async def test_the_limit_is_per_trigger(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
) -> None:
    editor = await as_workspace((await workspace_factory.create()).id, "editor")
    workflow_id, first = await _live_webhook(editor)
    second_created = await editor.post(
        f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "webhook", "config": {}}
    )
    assert second_created.status_code == 201, second_created.text
    second = second_created.json()

    for number in range(PER_MINUTE):
        assert (await app_client.post(_path(first["url"]), json={"n": number})).status_code == 202
    assert (await app_client.post(_path(first["url"]), json={})).status_code == 429

    # The other Trigger of the same Workflow still has its full minute.
    response = await app_client.post(_path(second["url"]), json={})
    assert response.status_code == 202, response.text
