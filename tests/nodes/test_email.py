"""The Email Node (ticket 39, spec "Email" and "Node types").

Each test publishes a one-node Workflow through the API, runs it on the engine harness, and reads
the Step back through the API. The Brevo API is the scripted HTTP server: the harness's email
sender is the real Brevo backend pointed at it, so the request the provider receives is the one
the tests assert on.
"""

import json
from datetime import timedelta
from typing import Any

import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import text, update

from autoworkflows.infra.schema import users
from tests.harness.auth import AsWorkspace, CreatedWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.http_server import Reply, ScriptedHttpServer
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
SEND = "/v3/smtp/email"


@pytest_asyncio.fixture(loop_scope="function")
async def owner_ws(workspace_factory: WorkspaceFactory, db: TestDatabase) -> CreatedWorkspace:
    """A Workspace whose owner has a verified email address (the normal case)."""
    ws = await workspace_factory.create()
    await _verify(db, ws)
    return ws


async def _verify(db: TestDatabase, ws: CreatedWorkspace) -> None:
    async with db.owner_engine.begin() as conn:
        await conn.execute(
            update(users)
            .where(users.c.id == ws.owner_user_id)
            .values(email_verified_at=text("app_now()"))
        )


def _owner_email(ws: CreatedWorkspace) -> str:
    return f"owner-{ws.owner_user_id}@example.test"


def _email_node(key: str = "mail", **config: Any) -> dict[str, Any]:
    spec = node(
        key,
        "email",
        subject=config.pop("subject", "Hello {{ trigger.name }}"),
        body=config.pop("body", "Your run finished."),
    )
    spec["retry"] = {"max_attempts": 1, "base_delay_s": 2, "max_delay_s": 300}
    return spec


async def _run_email(
    client: AsyncClient,
    engine_harness: EngineHarness,
    spec: dict[str, Any] | None = None,
    payload: dict[str, Any] | None = None,
    workflow_id: str | None = None,
) -> tuple[str, dict[str, Any]]:
    if workflow_id is None:
        workflow_id = await publish_workflow(client, graph([spec or _email_node()]))
    started = await client.post(
        f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": payload or {"name": "Ada"}}
    )
    assert started.status_code == 201, started.text
    run_id: str = started.json()["id"]
    await engine_harness.run_until_idle()
    steps = (await client.get(f"{RUNS}/{run_id}/steps")).json()["items"]
    return run_id, steps[0]


async def _attempts(client: AsyncClient, run_id: str, step_id: str) -> list[dict[str, Any]]:
    response = await client.get(f"{RUNS}/{run_id}/steps/{step_id}/attempts")
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items


def _accepted(scripted_http: ScriptedHttpServer) -> None:
    scripted_http.script(SEND, Reply.json({"messageId": "<m-1@brevo>"}, status=201))


# ---- sending to the verified owner -----------------------------------------------------------


async def test_the_email_goes_to_the_owner_verified_address_with_templates_rendered(
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    client = await as_workspace(owner_ws.id, "owner")
    _accepted(scripted_http)

    _run, step = await _run_email(client, engine_harness, _email_node(body="Hi {{ trigger.name }}"))

    assert step["status"] == "succeeded", step
    assert step["output"] == {"message_id": "<m-1@brevo>"}
    [request] = scripted_http.requests(SEND)
    sent = request.headers
    assert sent["api-key"] == "test-key"
    body = _json(request.body)
    assert body["to"] == [{"email": _owner_email(owner_ws)}]
    assert body["subject"] == "Hello Ada"
    assert body["textContent"] == "Hi Ada"
    assert body["sender"]["email"] == "noreply@example.test"


async def test_an_unverified_owner_address_is_never_a_target(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    ws = await workspace_factory.create()  # the owner's email is not verified
    client = await as_workspace(ws.id, "owner")
    _accepted(scripted_http)

    _run, step = await _run_email(client, engine_harness)

    assert step["status"] == "failed"
    assert step["error"]["error_class"] == "email_unverified"
    assert scripted_http.requests(SEND) == []


async def test_a_guest_workspace_cannot_send_email(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    guest = await workspace_factory.create(kind="guest")
    client = await as_workspace(guest.id, "owner")
    _accepted(scripted_http)

    _run, step = await _run_email(client, engine_harness)

    assert step["status"] == "failed"
    assert step["error"]["error_class"] == "email_guest_workspace"
    assert scripted_http.requests(SEND) == []


# ---- provider errors are classified (spec "Retries and error classification") ----------------


async def test_a_rate_limited_send_is_retried_after_retry_after(
    db: TestDatabase,
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    client = await as_workspace(owner_ws.id, "owner")
    scripted_http.script(
        SEND,
        Reply(status=429, headers={"Retry-After": "5"}),
        Reply.json({"messageId": "<m-2@brevo>"}, status=201),
    )
    spec = _email_node()
    spec["retry"] = {"max_attempts": 3, "base_delay_s": 1, "max_delay_s": 300}

    run_id, step = await _run_email(client, engine_harness, spec)
    assert step["status"] == "queued", step  # waiting out Retry-After; nothing sent again yet

    db.advance_time(timedelta(minutes=10))
    await engine_harness.run_until_idle()

    steps = (await client.get(f"{RUNS}/{run_id}/steps")).json()["items"]
    assert steps[0]["status"] == "succeeded"
    assert steps[0]["output"] == {"message_id": "<m-2@brevo>"}
    attempts = await _attempts(client, run_id, steps[0]["id"])
    assert [a["outcome"] for a in attempts] == ["retry_scheduled", "succeeded"]
    assert len(scripted_http.requests(SEND)) == 2


async def test_an_unauthorized_send_is_fatal_and_not_retried(
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    client = await as_workspace(owner_ws.id, "owner")
    scripted_http.script(SEND, Reply.json({"code": "unauthorized"}, status=401))
    spec = _email_node()
    spec["retry"] = {"max_attempts": 4, "base_delay_s": 1, "max_delay_s": 300}

    _run, step = await _run_email(client, engine_harness, spec)

    assert step["status"] == "failed"
    assert step["error"]["error_class"] == "email_http_401"
    assert step["attempt"] == 1
    assert len(scripted_http.requests(SEND)) == 1


async def test_a_server_error_from_the_provider_is_retried(
    db: TestDatabase,
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    client = await as_workspace(owner_ws.id, "owner")
    scripted_http.script(
        SEND,
        Reply.text("unavailable", status=503),
        Reply.json({"messageId": "<m-3@brevo>"}, status=201),
    )
    spec = _email_node()
    spec["retry"] = {"max_attempts": 3, "base_delay_s": 1, "max_delay_s": 1}

    run_id, _step = await _run_email(client, engine_harness, spec)
    db.advance_time(timedelta(minutes=1))
    await engine_harness.run_until_idle()

    steps = (await client.get(f"{RUNS}/{run_id}/steps")).json()["items"]
    assert steps[0]["status"] == "succeeded"
    assert steps[0]["attempt"] == 2


# ---- quotas (spec "Outbound integrations and protection") -------------------------------------


async def test_a_workspace_may_send_ten_workflow_emails_a_day(
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    client = await as_workspace(owner_ws.id, "owner")
    _accepted(scripted_http)
    workflow_id = await publish_workflow(client, graph([_email_node()]))

    statuses = []
    for _ in range(11):
        _run, step = await _run_email(client, engine_harness, workflow_id=workflow_id)
        statuses.append((step["status"], step["error"]))

    assert [s for s, _ in statuses[:10]] == ["succeeded"] * 10
    assert statuses[10][0] == "failed"
    assert statuses[10][1]["error_class"] == "quota_exceeded"
    assert "emails" in statuses[10][1]["message"]
    assert len(scripted_http.requests(SEND)) == 10


async def test_the_platform_workflow_budget_is_shared_by_all_workspaces(
    db: TestDatabase,
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    # The 250 Workflow emails of the platform day are used up by other Workspaces.
    async with db.owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO platform_usage_counters (metric, window_start, count) "
                "VALUES ('workflow_emails', "
                "date_trunc('day', app_now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC', 250)"
            )
        )
    client = await as_workspace(owner_ws.id, "owner")
    _accepted(scripted_http)

    _run, step = await _run_email(client, engine_harness)

    assert step["status"] == "failed"
    assert step["error"]["error_class"] == "quota_exceeded"
    assert "platform_workflow_emails" in step["error"]["message"]
    assert scripted_http.requests(SEND) == []


# ---- side effects: a Replay never sends twice (spec "Idempotency and side effects") ------------


async def test_a_replay_from_the_email_step_reuses_the_recorded_send(
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    client = await as_workspace(owner_ws.id, "owner")
    _accepted(scripted_http)
    scripted_http.script("/flaky", Reply.text("down", 500), Reply.json({"ok": 1}))
    flaky = node("after", "http", method="GET", url=scripted_http.url("/flaky"))
    flaky["retry"] = {"max_attempts": 1, "base_delay_s": 1, "max_delay_s": 1}
    workflow_id = await publish_workflow(
        client, graph([_email_node(), flaky], [edge("e_mail", "mail", "after")])
    )
    started = await client.post(
        f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {"name": "Ada"}}
    )
    run_id = started.json()["id"]
    await engine_harness.run_until_idle()
    assert (await client.get(f"{RUNS}/{run_id}")).json()["status"] == "failed"
    assert len(scripted_http.requests(SEND)) == 1

    replay = await client.post(f"{RUNS}/{run_id}/replay", json={"from_node_key": "mail"})
    assert replay.status_code == 201, replay.text
    await engine_harness.run_until_idle()

    steps = (await client.get(f"{RUNS}/{replay.json()['id']}/steps")).json()["items"]
    by_key = {step["node_key"]: step for step in steps}
    assert by_key["mail"]["status"] == "succeeded"
    assert by_key["mail"]["reused_from_step_id"] is None
    assert by_key["mail"]["output"] == {"message_id": "<m-1@brevo>"}
    assert by_key["after"]["status"] == "succeeded"
    assert len(scripted_http.requests(SEND)) == 1


def _json(raw: bytes) -> dict[str, Any]:
    value: dict[str, Any] = json.loads(raw)
    return value
