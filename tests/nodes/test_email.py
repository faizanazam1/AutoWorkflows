"""The Email Node (ticket 39, spec "Email" and "Node types").

Each test publishes a one-node Workflow through the API, runs it on the engine harness, and reads
the Step back through the API. Three backends are covered: an `smtp` Credential (a scripted SMTP
server on 127.0.0.1), Brevo (the scripted HTTP server: the harness's email service is the real
Brevo backend pointed at it) and the log. Anyone may be a recipient, and nothing limits how many
emails a Workspace sends.
"""

import json
import logging
import uuid
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient

from autoworkflows.engine.email import EmailService
from autoworkflows.infra.crypto import Keyring
from autoworkflows.infra.email import ConsoleEmailSender, EmailSender, SmtpEmailSender
from autoworkflows.infra.expressions import Expressions
from autoworkflows.infra.http import SsrfPolicy
from autoworkflows.infra.settings import Settings
from autoworkflows.nodes.registry import NodeRegistry
from tests.harness.auth import AsWorkspace, CreatedWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.http_server import FakeResolver, Reply, ScriptedHttpServer, scripted_policy
from tests.harness.smtp_server import ScriptedSmtpServer
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
CREDENTIALS = "/api/v1/credentials"
SEND = "/v3/smtp/email"
RECIPIENT = "anyone@example.org"


@pytest.fixture
def harness_policy(scripted_http: ScriptedHttpServer, fake_dns: FakeResolver) -> SsrfPolicy:
    """The scripted policy with the default (non-strict) address rules: HTTP_STRICT_NETWORK is
    off in production, and the mail catcher is on loopback. The fake DNS still answers for the
    scripted server's name."""
    return replace(scripted_policy(scripted_http, fake_dns), permissive=True)


@pytest_asyncio.fixture(loop_scope="function")
async def owner_ws(workspace_factory: WorkspaceFactory) -> CreatedWorkspace:
    return await workspace_factory.create()


def _email_node(key: str = "mail", **config: Any) -> dict[str, Any]:
    spec = node(
        key,
        "email",
        to=config.pop("to", RECIPIENT),
        subject=config.pop("subject", "Hello {{ trigger.name }}"),
        body=config.pop("body", "Your run finished."),
        **config,
    )
    spec["retry"] = {"max_attempts": 1, "base_delay_s": 2, "max_delay_s": 300}
    return spec


async def _smtp_credential(
    client: AsyncClient,
    server: ScriptedSmtpServer,
    *,
    username: str = "",
    password: str = "",
) -> str:
    response = await client.post(
        CREDENTIALS,
        json={
            "name": f"smtp-{uuid.uuid4().hex[:6]}",
            "kind": "smtp",
            "secret": {
                "host": "127.0.0.1",
                "port": str(server.port),
                "username": username,
                "password": password,
                "security": "none",
            },
        },
    )
    assert response.status_code == 201, response.text
    credential_id: str = response.json()["id"]
    return credential_id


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


# ---- SMTP, through an `smtp` Credential --------------------------------------------------------


async def test_an_smtp_credential_sends_to_any_recipient_with_templates_rendered(
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    smtp_server: ScriptedSmtpServer,
    scripted_http: ScriptedHttpServer,
) -> None:
    client = await as_workspace(owner_ws.id, "owner")
    credential_id = await _smtp_credential(client, smtp_server)
    spec = _email_node(
        to="{{ trigger.who }}", body="Hi {{ trigger.name }}", credential_id=credential_id
    )

    _run, step = await _run_email(
        client, engine_harness, spec, payload={"name": "Ada", "who": "stranger@elsewhere.example"}
    )

    assert step["status"] == "succeeded", step
    [mail] = smtp_server.received
    assert mail.recipients == ("stranger@elsewhere.example",)
    assert mail.sender == "noreply@example.test"
    assert mail.message["Subject"] == "Hello Ada"
    assert mail.message["To"] == "stranger@elsewhere.example"
    assert mail.message.get_content().strip() == "Hi Ada"
    assert step["output"]["message_id"] == mail.message["Message-ID"]
    assert step["output"]["delivery"] == "smtp"
    assert "note" not in step["output"]
    assert scripted_http.requests(SEND) == []  # Brevo is not used when a Credential is named


async def test_several_recipients_get_one_message(
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    smtp_server: ScriptedSmtpServer,
) -> None:
    client = await as_workspace(owner_ws.id, "owner")
    credential_id = await _smtp_credential(client, smtp_server)
    spec = _email_node(to="a@one.example, b@two.example;a@one.example", credential_id=credential_id)

    _run, step = await _run_email(client, engine_harness, spec)

    assert step["status"] == "succeeded", step
    [mail] = smtp_server.received
    assert mail.recipients == ("a@one.example", "b@two.example")


async def test_an_smtp_login_is_used_when_the_credential_has_a_username(
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    server = ScriptedSmtpServer(credentials=("mailer", "s3cret-pass"))
    await server.start()
    try:
        client = await as_workspace(owner_ws.id, "owner")
        good = await _smtp_credential(client, server, username="mailer", password="s3cret-pass")
        bad = await _smtp_credential(client, server, username="mailer", password="wrong-pass")

        _run, ok = await _run_email(client, engine_harness, _email_node(credential_id=good))
        _run, refused = await _run_email(client, engine_harness, _email_node(credential_id=bad))
    finally:
        await server.aclose()

    assert ok["status"] == "succeeded", ok
    assert [mail.login for mail in server.received] == [("mailer", "s3cret-pass")]
    assert refused["status"] == "failed"
    assert refused["error"]["error_class"] == "smtp_auth_failed"
    assert refused["attempt"] == 1
    assert "wrong-pass" not in json.dumps(refused)


async def test_a_transient_smtp_failure_is_retried_and_a_permanent_one_is_not(
    db: TestDatabase,
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    smtp_server: ScriptedSmtpServer,
) -> None:
    client = await as_workspace(owner_ws.id, "owner")
    credential_id = await _smtp_credential(client, smtp_server)
    retrying = _email_node(credential_id=credential_id)
    retrying["retry"] = {"max_attempts": 3, "base_delay_s": 1, "max_delay_s": 1}

    smtp_server.fail_next("451 4.3.0 try again later")
    run_id, step = await _run_email(client, engine_harness, retrying)
    assert step["status"] == "queued", step
    db.advance_time(timedelta(minutes=1))
    await engine_harness.run_until_idle()

    steps = (await client.get(f"{RUNS}/{run_id}/steps")).json()["items"]
    assert steps[0]["status"] == "succeeded"
    attempts = await _attempts(client, run_id, steps[0]["id"])
    assert [a["outcome"] for a in attempts] == ["retry_scheduled", "succeeded"]

    smtp_server.fail_next("550 5.7.1 rejected")
    _run, rejected = await _run_email(client, engine_harness, retrying)
    assert rejected["status"] == "failed"
    assert rejected["error"]["error_class"] == "smtp_550"
    assert rejected["attempt"] == 1


async def test_an_unreachable_smtp_server_is_a_retryable_connection_failure(
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    server = ScriptedSmtpServer()
    await server.start()
    client = await as_workspace(owner_ws.id, "owner")
    credential_id = await _smtp_credential(client, server)
    await server.aclose()  # nothing listens on the credential's port any more
    spec = _email_node(credential_id=credential_id)
    spec["retry"] = {"max_attempts": 3, "base_delay_s": 1, "max_delay_s": 1}

    _run, step = await _run_email(client, engine_harness, spec)

    assert step["status"] == "queued", step
    assert step["error"]["error_class"] == "smtp_connection"


async def test_a_credential_of_another_kind_is_refused(
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    smtp_server: ScriptedSmtpServer,
) -> None:
    client = await as_workspace(owner_ws.id, "owner")
    created = await client.post(
        CREDENTIALS, json={"name": "tok", "kind": "bearer", "secret": {"token": "abcd1234"}}
    )
    spec = _email_node(credential_id=created.json()["id"])

    _run, step = await _run_email(client, engine_harness, spec)

    assert step["status"] == "failed"
    assert step["error"]["error_class"] == "credential_kind_mismatch"
    assert smtp_server.received == []


async def test_a_missing_credential_fails_the_step(
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await as_workspace(owner_ws.id, "owner")
    spec = _email_node(credential_id=str(uuid.uuid4()))

    _run, step = await _run_email(client, engine_harness, spec)

    assert step["status"] == "failed"
    assert step["error"]["error_class"] == "missing_credential"


async def test_a_recipient_that_is_not_an_address_fails_without_sending(
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    smtp_server: ScriptedSmtpServer,
) -> None:
    client = await as_workspace(owner_ws.id, "owner")
    credential_id = await _smtp_credential(client, smtp_server)

    _run, step = await _run_email(
        client, engine_harness, _email_node(to="{{ trigger.name }}", credential_id=credential_id)
    )

    assert step["status"] == "failed"
    assert step["error"]["error_class"] == "email_invalid_recipient"
    assert smtp_server.received == []


async def test_nothing_limits_how_many_emails_a_workspace_sends(
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    smtp_server: ScriptedSmtpServer,
) -> None:
    client = await as_workspace(owner_ws.id, "owner")
    credential_id = await _smtp_credential(client, smtp_server)
    workflow_id = await publish_workflow(client, graph([_email_node(credential_id=credential_id)]))

    statuses = []
    for _ in range(12):
        _run, step = await _run_email(client, engine_harness, workflow_id=workflow_id)
        statuses.append(step["status"])

    assert statuses == ["succeeded"] * 12
    assert len(smtp_server.received) == 12


# ---- Brevo, with no Credential -----------------------------------------------------------------


async def test_without_a_credential_the_brevo_backend_sends_to_any_recipient(
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    client = await as_workspace(owner_ws.id, "owner")
    _accepted(scripted_http)

    _run, step = await _run_email(
        client,
        engine_harness,
        _email_node(to="x@one.example, y@two.example", body="Hi {{ trigger.name }}"),
    )

    assert step["status"] == "succeeded", step
    assert step["output"] == {"message_id": "<m-1@brevo>", "delivery": "brevo"}
    [request] = scripted_http.requests(SEND)
    assert request.headers["api-key"] == "test-key"
    body = _json(request.body)
    assert body["to"] == [{"email": "x@one.example"}, {"email": "y@two.example"}]
    assert body["subject"] == "Hello Ada"
    assert body["textContent"] == "Hi Ada"
    assert body["sender"]["email"] == "noreply@example.test"


LOGGED_NOTE = "No mail server is configured; the message was written to the server log only."


def _harness_with_sender(
    sender: EmailSender,
    db: TestDatabase,
    node_registry: NodeRegistry,
    expressions: Expressions,
    scripted_http: ScriptedHttpServer,
    fake_dns: FakeResolver,
    keyring: Keyring,
    settings: Settings,
) -> EngineHarness:
    return EngineHarness(
        db,
        node_registry,
        expressions,
        scripted_policy(scripted_http, fake_dns),
        keyring,
        email=EmailService(sender=sender),
        settings=settings,
    )


async def test_with_no_credential_and_no_key_the_email_is_written_to_the_log(
    db: TestDatabase,
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    node_registry: NodeRegistry,
    expressions: Expressions,
    scripted_http: ScriptedHttpServer,
    fake_dns: FakeResolver,
    keyring: Keyring,
    settings: Settings,
    caplog: pytest.LogCaptureFixture,
) -> None:
    harness = _harness_with_sender(
        ConsoleEmailSender(),
        db,
        node_registry,
        expressions,
        scripted_http,
        fake_dns,
        keyring,
        settings,
    )
    try:
        client = await as_workspace(owner_ws.id, "owner")
        with caplog.at_level(logging.INFO, logger="autoworkflows.infra.email"):
            _run, step = await _run_email(client, harness, _email_node(body="Logged body"))
    finally:
        await harness.aclose()

    # A logged send still succeeds (the local default works with no setup), but says so.
    assert step["status"] == "succeeded", step
    assert step["output"] == {"message_id": None, "delivery": "logged", "note": LOGGED_NOTE}
    assert any(
        RECIPIENT in record.getMessage() and "Logged body" in record.getMessage()
        for record in caplog.records
    )


async def test_the_smtp_settings_deliver_when_no_credential_is_named_and_report_smtp(
    db: TestDatabase,
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    node_registry: NodeRegistry,
    expressions: Expressions,
    scripted_http: ScriptedHttpServer,
    fake_dns: FakeResolver,
    keyring: Keyring,
    settings: Settings,
    smtp_server: ScriptedSmtpServer,
) -> None:
    # The service's own SMTP settings (smtp_host) are the engine's sender when there is no key.
    sender = SmtpEmailSender(
        host="127.0.0.1",
        port=smtp_server.port,
        username="",
        password="",
        security="none",
        sender_email="noreply@example.test",
        sender_name="AutoWorkflows",
    )
    harness = _harness_with_sender(
        sender, db, node_registry, expressions, scripted_http, fake_dns, keyring, settings
    )
    try:
        client = await as_workspace(owner_ws.id, "owner")
        _run, step = await _run_email(client, harness, _email_node())
    finally:
        await harness.aclose()

    assert step["status"] == "succeeded", step
    assert step["output"]["delivery"] == "smtp"
    assert step["output"]["message_id"] == smtp_server.received[0].message["Message-ID"]
    assert "note" not in step["output"]
    assert scripted_http.requests(SEND) == []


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
    assert steps[0]["output"] == {"message_id": "<m-2@brevo>", "delivery": "brevo"}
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
    assert by_key["mail"]["output"] == {"message_id": "<m-1@brevo>", "delivery": "brevo"}
    assert by_key["after"]["status"] == "succeeded"
    assert len(scripted_http.requests(SEND)) == 1


async def test_a_replay_of_a_logged_send_returns_the_logged_delivery_and_does_not_log_twice(
    db: TestDatabase,
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    node_registry: NodeRegistry,
    expressions: Expressions,
    scripted_http: ScriptedHttpServer,
    fake_dns: FakeResolver,
    keyring: Keyring,
    settings: Settings,
    caplog: pytest.LogCaptureFixture,
) -> None:
    scripted_http.script("/flaky", Reply.text("down", 500), Reply.json({"ok": 1}))
    flaky = node("after", "http", method="GET", url=scripted_http.url("/flaky"))
    flaky["retry"] = {"max_attempts": 1, "base_delay_s": 1, "max_delay_s": 1}
    harness = _harness_with_sender(
        ConsoleEmailSender(),
        db,
        node_registry,
        expressions,
        scripted_http,
        fake_dns,
        keyring,
        settings,
    )
    try:
        client = await as_workspace(owner_ws.id, "owner")
        workflow_id = await publish_workflow(
            client,
            graph([_email_node(body="Logged once"), flaky], [edge("e_mail", "mail", "after")]),
        )
        started = await client.post(
            f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {"name": "Ada"}}
        )
        run_id = started.json()["id"]
        with caplog.at_level(logging.INFO, logger="autoworkflows.infra.email"):
            await harness.run_until_idle()
            assert (await client.get(f"{RUNS}/{run_id}")).json()["status"] == "failed"

            replay = await client.post(f"{RUNS}/{run_id}/replay", json={"from_node_key": "mail"})
            assert replay.status_code == 201, replay.text
            await harness.run_until_idle()
    finally:
        await harness.aclose()

    steps = (await client.get(f"{RUNS}/{replay.json()['id']}/steps")).json()["items"]
    by_key = {step["node_key"]: step for step in steps}
    assert by_key["mail"]["reused_from_step_id"] is None
    assert by_key["mail"]["output"] == {
        "message_id": None,
        "delivery": "logged",
        "note": LOGGED_NOTE,
    }
    logged = [record for record in caplog.records if "Logged once" in record.getMessage()]
    assert len(logged) == 1


def _json(raw: bytes) -> dict[str, Any]:
    value: dict[str, Any] = json.loads(raw)
    return value


async def test_a_credential_pointing_at_loopback_is_refused_under_the_strict_policy(
    db: TestDatabase,
    owner_ws: CreatedWorkspace,
    as_workspace: AsWorkspace,
    node_registry: NodeRegistry,
    expressions: Expressions,
    fake_dns: FakeResolver,
    keyring: Keyring,
    settings: Settings,
    smtp_server: ScriptedSmtpServer,
) -> None:
    harness = EngineHarness(
        db,
        node_registry,
        expressions,
        SsrfPolicy(resolver=fake_dns),
        keyring,
        email=EmailService(sender=ConsoleEmailSender()),
        settings=settings,
    )
    try:
        client = await as_workspace(owner_ws.id, "owner")
        credential_id = await _smtp_credential(client, smtp_server)
        _run, step = await _run_email(client, harness, _email_node(credential_id=credential_id))
    finally:
        await harness.aclose()

    assert step["status"] == "failed", step
    assert step["error"]["error_class"] == "smtp_blocked"
    assert smtp_server.received == []
