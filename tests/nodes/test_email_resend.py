"""The Email Node with a `resend` Credential (ticket 05, spec "Email" and "Secrets").

Each test publishes a one-node Workflow through the API, runs it on the engine harness and reads
the Step back through the API. The Resend API is the scripted HTTP server: the base URL constant
is pointed at it. Every send carries the Step's Lineage key as `Idempotency-Key`.
"""

import json
import uuid
from datetime import timedelta
from typing import Any

import pytest
from httpx import AsyncClient

import autoworkflows.infra.email as email_module
from tests.harness.auth import AsWorkspace, CreatedWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.http_server import Reply, ScriptedHttpServer
from tests.harness.workflows import graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
CREDENTIALS = "/api/v1/credentials"
SEND = "/emails"
RECIPIENT = "anyone@example.org"
API_KEY = "re_test_key_9f8e7d6c"
FROM = "noreply@example.test"


@pytest.fixture
def resend_api(monkeypatch: pytest.MonkeyPatch, scripted_http: ScriptedHttpServer) -> None:
    """Points the Resend transport at the scripted server (its only seam)."""
    monkeypatch.setattr(email_module, "RESEND_BASE_URL", scripted_http.url(""))


@pytest.fixture
async def owner_ws(workspace_factory: WorkspaceFactory) -> CreatedWorkspace:
    return await workspace_factory.create()


def _email_node(**config: Any) -> dict[str, Any]:
    spec = node(
        "mail",
        "email",
        to=config.pop("to", RECIPIENT),
        subject=config.pop("subject", "Hello {{ trigger.name }}"),
        body=config.pop("body", "Your run finished."),
        **config,
    )
    spec["retry"] = {"max_attempts": 1, "base_delay_s": 2, "max_delay_s": 300}
    return spec


async def _resend_credential(client: AsyncClient) -> str:
    response = await client.post(
        CREDENTIALS,
        json={
            "name": f"resend-{uuid.uuid4().hex[:6]}",
            "kind": "resend",
            "secret": {"api_key": API_KEY, "from": FROM},
        },
    )
    assert response.status_code == 201, response.text
    credential_id: str = response.json()["id"]
    return credential_id


async def _run_email(
    client: AsyncClient,
    engine_harness: EngineHarness,
    spec: dict[str, Any],
    payload: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    published = await publish_workflow(client, graph([spec]))
    started = await client.post(
        f"{WORKFLOWS}/{published}/runs", json={"payload": payload or {"name": "Ada"}}
    )
    assert started.status_code == 201, started.text
    run_id: str = started.json()["id"]
    await engine_harness.run_until_idle()
    steps = (await client.get(f"{RUNS}/{run_id}/steps")).json()["items"]
    return run_id, steps[0]


def _json(raw: bytes) -> dict[str, Any]:
    value: dict[str, Any] = json.loads(raw)
    return value


# ---- the Credential ----------------------------------------------------------------------------


async def test_a_resend_credential_is_stored_and_its_key_is_never_returned(
    owner_ws: CreatedWorkspace, as_workspace: AsWorkspace
) -> None:
    client = await as_workspace(owner_ws.id, "owner")
    credential_id = await _resend_credential(client)

    listed = (await client.get(CREDENTIALS)).text
    assert credential_id in listed
    assert '"resend"' in listed
    assert API_KEY not in listed


@pytest.mark.parametrize("sender", ["a@example.test, b@example.test", "not-an-address", ""])
async def test_the_from_address_must_be_exactly_one_address(
    owner_ws: CreatedWorkspace, as_workspace: AsWorkspace, sender: str
) -> None:
    client = await as_workspace(owner_ws.id, "owner")

    response = await client.post(
        CREDENTIALS,
        json={
            "name": "bad-from",
            "kind": "resend",
            "secret": {"api_key": API_KEY, "from": sender},
        },
    )

    assert response.status_code == 422, response.text
    assert API_KEY not in response.text


# ---- sending -----------------------------------------------------------------------------------


async def test_a_resend_credential_sends_through_the_api_and_reports_resend(
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    resend_api: None,
) -> None:
    client = await as_workspace(owner_ws.id, "owner")
    credential_id = await _resend_credential(client)
    scripted_http.script(SEND, Reply.json({"id": "em_123"}, status=200))

    _run, step = await _run_email(
        client,
        engine_harness,
        _email_node(
            to="x@one.example, y@two.example",
            body="Hi {{ trigger.name }}",
            credential_id=credential_id,
        ),
    )

    assert step["status"] == "succeeded", step
    assert step["output"] == {"message_id": "em_123", "delivery": "resend"}
    [request] = scripted_http.requests(SEND)
    assert request.headers["authorization"] == f"Bearer {API_KEY}"
    body = _json(request.body)
    assert body == {
        "from": FROM,
        "to": ["x@one.example", "y@two.example"],
        "subject": "Hello Ada",
        "text": "Hi Ada",
    }


async def test_every_attempt_carries_the_same_idempotency_key(
    db: TestDatabase,
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    resend_api: None,
) -> None:
    client = await as_workspace(owner_ws.id, "owner")
    credential_id = await _resend_credential(client)
    scripted_http.script(
        SEND,
        Reply.text("unavailable", status=503),
        Reply.json({"id": "em_retry"}, status=200),
    )
    spec = _email_node(credential_id=credential_id)
    spec["retry"] = {"max_attempts": 3, "base_delay_s": 1, "max_delay_s": 1}

    run_id, _step = await _run_email(client, engine_harness, spec)
    db.advance_time(timedelta(minutes=1))
    await engine_harness.run_until_idle()

    steps = (await client.get(f"{RUNS}/{run_id}/steps")).json()["items"]
    assert steps[0]["status"] == "succeeded", steps[0]
    assert steps[0]["attempt"] == 2
    first, second = scripted_http.requests(SEND)
    key = first.headers["idempotency-key"]
    assert key, "the first Attempt sent no Idempotency-Key"
    assert len(key) <= 256
    assert second.headers["idempotency-key"] == key
    assert steps[0]["output"] == {"message_id": "em_retry", "delivery": "resend"}


async def test_a_rate_limited_send_waits_for_retry_after_then_succeeds(
    db: TestDatabase,
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    resend_api: None,
) -> None:
    client = await as_workspace(owner_ws.id, "owner")
    credential_id = await _resend_credential(client)
    scripted_http.script(
        SEND,
        Reply(status=429, headers={"Retry-After": "5"}),
        Reply.json({"id": "em_later"}, status=200),
    )
    spec = _email_node(credential_id=credential_id)
    spec["retry"] = {"max_attempts": 3, "base_delay_s": 1, "max_delay_s": 300}

    run_id, step = await _run_email(client, engine_harness, spec)
    assert step["status"] == "queued", step  # waiting out Retry-After; nothing sent again yet

    db.advance_time(timedelta(minutes=10))
    await engine_harness.run_until_idle()

    steps = (await client.get(f"{RUNS}/{run_id}/steps")).json()["items"]
    assert steps[0]["status"] == "succeeded"
    assert steps[0]["output"] == {"message_id": "em_later", "delivery": "resend"}
    assert len(scripted_http.requests(SEND)) == 2


async def test_a_rejected_sender_or_recipient_is_fatal_with_the_provider_message(
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    resend_api: None,
) -> None:
    client = await as_workspace(owner_ws.id, "owner")
    credential_id = await _resend_credential(client)
    scripted_http.script(
        SEND,
        Reply.json({"name": "validation_error", "message": "The to address is invalid."}, 422),
    )
    spec = _email_node(credential_id=credential_id)
    spec["retry"] = {"max_attempts": 3, "base_delay_s": 1, "max_delay_s": 300}

    run_id, step = await _run_email(client, engine_harness, spec)

    assert step["status"] == "failed"
    assert step["error"]["error_class"] == "email_rejected"
    assert "The to address is invalid." in step["error"]["message"]
    assert len(scripted_http.requests(SEND)) == 1
    attempts = (await client.get(f"{RUNS}/{run_id}/steps/{step['id']}/attempts")).json()["items"]
    assert [a["outcome"] for a in attempts] == ["failed"]


async def test_an_unauthorized_key_is_fatal_and_the_key_is_not_echoed(
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    resend_api: None,
) -> None:
    client = await as_workspace(owner_ws.id, "owner")
    credential_id = await _resend_credential(client)
    scripted_http.script(SEND, Reply.json({"name": "missing_api_key"}, status=401))
    spec = _email_node(credential_id=credential_id)
    spec["retry"] = {"max_attempts": 3, "base_delay_s": 1, "max_delay_s": 300}

    run_id, step = await _run_email(client, engine_harness, spec)

    assert step["status"] == "failed"
    assert step["error"]["error_class"] == "email_unauthorized"
    assert len(scripted_http.requests(SEND)) == 1
    runs = (await client.get(f"{RUNS}/{run_id}/steps")).text
    assert API_KEY not in runs


async def test_the_api_key_never_appears_in_the_step_or_its_attempts(
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    resend_api: None,
) -> None:
    client = await as_workspace(owner_ws.id, "owner")
    credential_id = await _resend_credential(client)
    # The provider echoes the key back in its message; the Step must still not show it.
    scripted_http.script(
        SEND,
        Reply.json({"name": "validation_error", "message": f"bad key {API_KEY}"}, 422),
    )

    run_id, step = await _run_email(
        client, engine_harness, _email_node(credential_id=credential_id)
    )

    assert step["status"] == "failed"
    attempts = (await client.get(f"{RUNS}/{run_id}/steps/{step['id']}/attempts")).text
    assert API_KEY not in json.dumps(step)
    assert API_KEY not in attempts
