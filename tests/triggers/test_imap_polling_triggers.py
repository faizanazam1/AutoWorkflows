"""The IMAP source of the polling Trigger (ticket 08, spec "Triggers"; the decisions on the ticket).

A poll Trigger with `source: "imap"` reads one mailbox and starts one Run per new message. The
Baseline, the seen-set and the failure disable are the HTTP source's, so these tests check what is
IMAP's: the config, the credential, the payload, UIDVALIDITY, read-only access and the
failure codes.

The mail server is GreenMail in a container (testcontainers). Its IMAP and SMTP ports are random
on the host. Seeding goes over SMTP into INBOX. Every test uses a subject token of its own and
searches for it (`SUBJECT <token>`), because the GreenMail container is shared by the session.
Without Docker the GreenMail tests skip. The password check and the policy check use the same
EngineHarness as the HTTP tests, with the policy each test needs.
"""

import email.utils
import imaplib
import json
import smtplib
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.utils import make_msgid
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import text

from autoworkflows.infra.http import PERMISSIVE_POLICY, STRICT_POLICY, SsrfPolicy
from autoworkflows.infra.imap import (
    ImapMessage,
    ImapSearch,
    parse_message,
    parse_search,
    valid_mailbox,
)
from autoworkflows.triggers.poll import (
    ImapPollConfig,
    PollConfig,
    PollConfigError,
    parse_poll_config,
)
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
TRIGGERS = "/api/v1/triggers"
CREDENTIALS = "/api/v1/credentials"
START = datetime(2026, 1, 1, tzinfo=UTC)
FIVE_MIN = timedelta(minutes=5)
GREENMAIL_IMAGE = "greenmail/standalone:2.1.2"
MAIL_USER = "alice"
MAIL_PASSWORD = "imap-SECRET-pass-77"
MAIL_ADDRESS = "alice@example.test"
SENDER = "bob@example.test"
DATE_HEADER = "Mon, 14 Dec 2026 10:00:00 +0000"


@dataclass(frozen=True)
class MailServer:
    host: str
    smtp_port: int
    imap_port: int


def _docker_available() -> bool:
    try:
        import docker  # type: ignore[import-untyped]

        docker.from_env().ping()
    except Exception:
        return False
    return True


@pytest.fixture(scope="session")
def mail_server() -> Iterator[MailServer]:
    """One GreenMail container for the session: SMTP and IMAP on random host ports, one user
    (with a password, so a wrong password is refused). Skipped when Docker is not available."""
    if not _docker_available():
        pytest.skip("Docker is not available: the GreenMail tests need it")
    from testcontainers.core.container import DockerContainer
    from testcontainers.core.wait_strategies import LogMessageWaitStrategy

    opts = (
        "-Dgreenmail.setup.test.all -Dgreenmail.hostname=0.0.0.0 "
        f"-Dgreenmail.users={MAIL_USER}:{MAIL_PASSWORD}@example.test -Dgreenmail.verbose"
    )
    container = DockerContainer("greenmail/standalone:2.1.2")
    container.with_env("GREENMAIL_OPTS", opts)
    container.with_exposed_ports(3025, 3143)
    container.waiting_for(LogMessageWaitStrategy("Started smtp"))
    container.start()
    try:
        yield MailServer(
            host=container.get_container_host_ip(),
            smtp_port=int(container.get_exposed_port(3025)),
            imap_port=int(container.get_exposed_port(3143)),
        )
    finally:
        container.stop()


def _utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


def _token() -> str:
    return "tok" + uuid.uuid4().hex[:12]


def _seed(server: MailServer, subject: str, *, text: str = "Your order shipped.") -> None:
    """One message into INBOX over SMTP, with a fixed Date so the payload is checkable."""
    message = EmailMessage()
    message["From"] = SENDER
    message["To"] = MAIL_ADDRESS
    message["Subject"] = subject
    message["Date"] = DATE_HEADER
    message["Message-ID"] = make_msgid(domain="example.test")
    message.set_content(text)
    with smtplib.SMTP(server.host, server.smtp_port, timeout=10) as smtp:
        smtp.send_message(message)


def _flags_of_subject(server: MailServer, subject: str) -> list[str]:
    """The flags of the message with this subject, read with EXAMINE (read-only)."""
    conn = imaplib.IMAP4(server.host, server.imap_port)
    try:
        conn.login(MAIL_USER, MAIL_PASSWORD)
        conn.select("INBOX", readonly=True)
        _, found = conn.uid("SEARCH", f'SUBJECT "{subject}"')
        flags: list[str] = []
        for uid in found[0].split():
            _, data = conn.uid("FETCH", uid.decode(), "(FLAGS)")
            flags.extend(part.decode() for part in data if isinstance(part, bytes))
        return flags
    finally:
        conn.logout()


def _imap_config(credential_id: str, token: str, **extra: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "source": "imap",
        "credential_id": credential_id,
        "mailbox": "INBOX",
        "search": f"SUBJECT {token}",
        "interval_s": 300,
    }
    config.update(extra)
    return config


async def _credential(
    owner: AsyncClient, server_host: str, port: int, password: str = MAIL_PASSWORD, **extra: Any
) -> str:
    secret: dict[str, str] = {
        "host": server_host,
        "port": str(port),
        "username": MAIL_USER,
        "password": password,
        "security": "none",
    }
    secret.update(extra)
    response = await owner.post(
        CREDENTIALS, json={"name": f"mail-{uuid.uuid4().hex[:6]}", "kind": "imap", "secret": secret}
    )
    assert response.status_code == 201, response.text
    created: str = response.json()["id"]
    return created


async def _live_imap(editor: AsyncClient, config: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    workflow_id = await publish_workflow(editor, graph([node("e", "test.echo")]), name="Mail")
    enabled = await editor.post(f"{WORKFLOWS}/{workflow_id}/enable")
    assert enabled.status_code == 200, enabled.text
    created = await editor.post(
        f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "poll", "config": config}
    )
    assert created.status_code == 201, created.text
    trigger: dict[str, Any] = created.json()
    return workflow_id, trigger


async def _trigger_body(editor: AsyncClient, workflow_id: str) -> dict[str, Any]:
    response = await editor.get(f"{WORKFLOWS}/{workflow_id}/triggers")
    assert response.status_code == 200, response.text
    trigger: dict[str, Any] = response.json()["items"][0]
    return trigger


async def _poll_runs(db: TestDatabase, workflow_id: str) -> list[dict[str, Any]]:
    async with db.owner_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT trigger_kind, trigger_payload, idempotency_key FROM runs "
                "WHERE workflow_id = CAST(:w AS uuid) AND trigger_kind = 'poll' "
                "ORDER BY created_at, id"
            ),
            {"w": workflow_id},
        )
        return [dict(row) for row in rows.mappings().all()]


async def _seen_count(db: TestDatabase, trigger_id: str) -> int:
    async with db.owner_engine.connect() as conn:
        count = await conn.execute(
            text("SELECT count(*) FROM poll_seen_keys WHERE trigger_id = CAST(:t AS uuid)"),
            {"t": trigger_id},
        )
        return int(count.scalar_one())


async def _round(harness: EngineHarness, db: TestDatabase, at: datetime) -> None:
    """One scheduler tick at `at`, then the poll Jobs it enqueued, then the Runs they started."""
    db.set_time(at)
    await harness.scheduler_tick()
    await harness.run_jobs_until_idle()
    await harness.run_until_idle()


async def _editors(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> tuple[AsyncClient, AsyncClient]:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    editor = await as_workspace(ws.id, "editor")
    return owner, editor


@pytest_asyncio.fixture(loop_scope="function")
async def imap_harness(
    db: TestDatabase,
    node_registry: Any,
    expressions: Any,
    keyring: Any,
    settings: Any,
) -> AsyncIterator[EngineHarness]:
    """Polls with the permissive policy, which is what a local install runs with, so the
    loopback GreenMail server is reachable. The strict policy test builds its own."""
    harness = EngineHarness(
        db, node_registry, expressions, PERMISSIVE_POLICY, keyring, settings=settings
    )
    try:
        yield harness
    finally:
        await harness.aclose()


def _strict_harness(
    db: TestDatabase,
    node_registry: Any,
    expressions: Any,
    keyring: Any,
    settings: Any,
    policy: SsrfPolicy = STRICT_POLICY,
) -> EngineHarness:
    return EngineHarness(db, node_registry, expressions, policy, keyring, settings=settings)


# ---- the API: the source, the credential and the config -------------------------------------


async def test_an_imap_trigger_is_created_due_now_with_its_source_stored(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    owner, editor = await _editors(workspace_factory, as_workspace)
    db.set_time(START)
    credential_id = await _credential(owner, "127.0.0.1", 1143)
    _, trigger = await _live_imap(editor, _imap_config(credential_id, _token()))

    assert trigger["kind"] == "poll"
    assert trigger["config"]["source"] == "imap"
    assert trigger["config"]["credential_id"] == credential_id
    assert datetime.fromisoformat(trigger["next_fire_at"]) == START


async def test_an_imap_trigger_refuses_a_credential_of_another_kind(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    owner, editor = await _editors(workspace_factory, as_workspace)
    created = await owner.post(
        CREDENTIALS, json={"name": "tok", "kind": "bearer", "secret": {"token": "tok-abcdef"}}
    )
    assert created.status_code == 201, created.text
    workflow_id = await publish_workflow(editor, graph([node("e", "test.echo")]))

    response = await editor.post(
        f"{WORKFLOWS}/{workflow_id}/triggers",
        json={"kind": "poll", "config": _imap_config(created.json()["id"], "x")},
    )

    assert response.status_code == 422, response.text
    error = response.json()["errors"][0]
    assert error["code"] == "credential_kind_invalid"
    assert error["path"] == "config/credential_id"


async def test_an_imap_trigger_refuses_a_credential_that_is_not_in_the_workspace(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    _, editor = await _editors(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(editor, graph([node("e", "test.echo")]))
    missing = "00000000-0000-4000-8000-000000000002"

    response = await editor.post(
        f"{WORKFLOWS}/{workflow_id}/triggers",
        json={"kind": "poll", "config": _imap_config(missing, "x")},
    )

    assert response.status_code == 422, response.text
    assert response.json()["errors"][0]["code"] == "credential_not_found"


async def test_an_imap_credential_is_created_and_its_secret_is_never_returned(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    owner, _ = await _editors(workspace_factory, as_workspace)
    response = await owner.post(
        CREDENTIALS,
        json={
            "name": "gmail",
            "kind": "imap",
            "secret": {
                "host": "imap.gmail.com",
                "port": "993",
                "username": "me@gmail.com",
                "password": "app-pass-VERY-SECRET",
            },
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["kind"] == "imap"
    assert "app-pass-VERY-SECRET" not in response.text


# ---- the Baseline, new mail and the payload (GreenMail) -------------------------------------


async def test_the_baseline_records_the_mail_that_is_there_and_starts_no_runs(
    db: TestDatabase,
    imap_harness: EngineHarness,
    mail_server: MailServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    owner, editor = await _editors(workspace_factory, as_workspace)
    token = _token()
    _seed(mail_server, f"{token} already here")
    credential_id = await _credential(owner, mail_server.host, mail_server.imap_port)
    workflow_id, trigger = await _live_imap(editor, _imap_config(credential_id, token))

    await _round(imap_harness, db, START)

    assert await _poll_runs(db, workflow_id) == []
    assert await _seen_count(db, trigger["id"]) == 1
    body = await _trigger_body(editor, workflow_id)
    assert body["consecutive_failures"] == 0


async def test_one_new_email_starts_exactly_one_run_with_its_payload_and_stays_unread(
    db: TestDatabase,
    imap_harness: EngineHarness,
    mail_server: MailServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    owner, editor = await _editors(workspace_factory, as_workspace)
    token = _token()
    credential_id = await _credential(owner, mail_server.host, mail_server.imap_port)
    subject = f"{token} order shipped"
    workflow_id, trigger = await _live_imap(editor, _imap_config(credential_id, token))
    await _round(imap_harness, db, START)  # the Baseline: nothing matches yet

    _seed(mail_server, subject, text="Your order shipped on Monday.")
    await _round(imap_harness, db, START + FIVE_MIN)

    runs = await _poll_runs(db, workflow_id)
    assert len(runs) == 1
    payload = runs[0]["trigger_payload"]
    assert set(payload) == {
        "uid",
        "uidvalidity",
        "message_id",
        "from",
        "to",
        "cc",
        "subject",
        "date",
        "text",
        "has_attachments",
    }
    assert payload["subject"] == subject
    assert payload["from"] == SENDER
    assert payload["to"] == MAIL_ADDRESS
    assert payload["cc"] == ""
    assert payload["date"] == "2026-12-14T10:00:00+00:00"
    assert payload["text"].strip() == "Your order shipped on Monday."
    assert payload["has_attachments"] is False
    assert isinstance(payload["uid"], int)
    assert isinstance(payload["uidvalidity"], int)
    assert payload["message_id"] != ""
    assert runs[0]["idempotency_key"].startswith(f"poll:{trigger['id']}:")
    assert not any(flag == "\\Seen" for flag in _flags_of_subject(mail_server, subject))


async def test_a_repeated_poll_starts_no_run_for_the_same_message(
    db: TestDatabase,
    imap_harness: EngineHarness,
    mail_server: MailServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    owner, editor = await _editors(workspace_factory, as_workspace)
    token = _token()
    credential_id = await _credential(owner, mail_server.host, mail_server.imap_port)
    workflow_id, _ = await _live_imap(editor, _imap_config(credential_id, token))
    await _round(imap_harness, db, START)
    _seed(mail_server, f"{token} once")

    for step in range(1, 4):
        await _round(imap_harness, db, START + step * FIVE_MIN)

    assert len(await _poll_runs(db, workflow_id)) == 1


async def test_a_changed_uidvalidity_takes_a_new_baseline_instead_of_firing_for_all_mail(
    db: TestDatabase,
    imap_harness: EngineHarness,
    mail_server: MailServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    # GreenMail's UIDVALIDITY is the creation second of the mailbox, so a real delete and
    # recreate inside one second keeps the value. The test sets the stored value and clears the
    # seen-set instead: the next poll then sees a UIDVALIDITY it does not know, which is the
    # situation a renumbered server creates.
    owner, editor = await _editors(workspace_factory, as_workspace)
    token = _token()
    _seed(mail_server, f"{token} before the reset")
    credential_id = await _credential(owner, mail_server.host, mail_server.imap_port)
    workflow_id, trigger = await _live_imap(editor, _imap_config(credential_id, token))
    await _round(imap_harness, db, START)
    assert await _seen_count(db, trigger["id"]) == 1
    async with db.owner_engine.begin() as conn:
        await conn.execute(
            text("DELETE FROM poll_seen_keys WHERE trigger_id = CAST(:t AS uuid)"),
            {"t": trigger["id"]},
        )
        await conn.execute(
            text(
                "UPDATE triggers SET poll_state = CAST(:state AS jsonb) WHERE id = CAST(:t AS uuid)"
            ),
            {"state": json.dumps({"uidvalidity": 1}), "t": trigger["id"]},
        )

    await _round(imap_harness, db, START + FIVE_MIN)

    assert await _poll_runs(db, workflow_id) == [], "the renumbered mailbox re-baselines"
    assert await _seen_count(db, trigger["id"]) == 1
    _seed(mail_server, f"{token} after the reset")
    await _round(imap_harness, db, START + 2 * FIVE_MIN)
    runs = await _poll_runs(db, workflow_id)
    assert [run["trigger_payload"]["subject"] for run in runs] == [f"{token} after the reset"]


# ---- failures and the policy (GreenMail) ----------------------------------------------------


async def test_a_refused_login_counts_as_failed_polls_with_the_app_password_hint(
    db: TestDatabase,
    imap_harness: EngineHarness,
    mail_server: MailServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    owner, editor = await _editors(workspace_factory, as_workspace)
    wrong = "wrong-password-VERY-SECRET"
    credential_id = await _credential(owner, mail_server.host, mail_server.imap_port, wrong)
    workflow_id, _ = await _live_imap(editor, _imap_config(credential_id, _token()))

    for step in range(10):
        await _round(imap_harness, db, START + step * FIVE_MIN)

    body = await _trigger_body(editor, workflow_id)
    assert body["consecutive_failures"] == 10
    assert body["disabled_reason"] is not None
    assert "imap_auth_failed" in body["disabled_reason"]
    assert "app password" in body["disabled_reason"]
    assert wrong not in json.dumps(body)


async def test_a_blocked_address_is_refused_before_connecting_under_the_strict_policy(
    db: TestDatabase,
    mail_server: MailServer,
    node_registry: Any,
    expressions: Any,
    keyring: Any,
    settings: Any,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    owner, editor = await _editors(workspace_factory, as_workspace)
    credential_id = await _credential(owner, mail_server.host, mail_server.imap_port)
    workflow_id, _ = await _live_imap(editor, _imap_config(credential_id, _token()))
    harness = _strict_harness(db, node_registry, expressions, keyring, settings)
    try:
        for step in range(10):
            await _round(harness, db, START + step * FIVE_MIN)
    finally:
        await harness.aclose()

    body = await _trigger_body(editor, workflow_id)
    assert body["consecutive_failures"] == 10
    assert "imap_blocked" in (body["disabled_reason"] or "")


async def test_a_mailbox_that_does_not_exist_is_a_failed_poll(
    db: TestDatabase,
    imap_harness: EngineHarness,
    mail_server: MailServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    owner, editor = await _editors(workspace_factory, as_workspace)
    credential_id = await _credential(owner, mail_server.host, mail_server.imap_port)
    config = _imap_config(credential_id, _token(), mailbox="NoSuchFolder")
    workflow_id, _ = await _live_imap(editor, config)

    for step in range(10):
        await _round(imap_harness, db, START + step * FIVE_MIN)

    body = await _trigger_body(editor, workflow_id)
    assert "imap_mailbox_missing" in (body["disabled_reason"] or "")


# ---- parsing and config (no server) ---------------------------------------------------------


def test_a_stored_config_without_a_source_is_an_http_poll() -> None:
    parsed = parse_poll_config(
        {
            "request": {"url": "https://api.example.com/x"},
            "items": "a",
            "dedupe_key": "id",
            "interval_s": 60,
        },
        min_interval_s=1,
    )
    assert isinstance(parsed, PollConfig)
    assert "source" not in parsed.to_json()


def test_an_imap_config_defaults_and_its_fetch_identity() -> None:
    credential = str(uuid.uuid4())
    parsed = parse_poll_config(
        {"source": "imap", "credential_id": credential, "interval_s": 300}, min_interval_s=1
    )
    assert isinstance(parsed, ImapPollConfig)
    assert parsed.mailbox == "INBOX"
    assert parsed.search.text == "ALL"
    assert parsed.to_json()["search"] == "ALL"
    other_interval = parse_poll_config(
        {"source": "imap", "credential_id": credential, "interval_s": 900}, min_interval_s=1
    )
    assert other_interval.fetch_identity() == parsed.fetch_identity(), "interval is not identity"
    renamed = parse_poll_config(
        {"source": "imap", "credential_id": credential, "mailbox": "Sales", "interval_s": 300},
        min_interval_s=1,
    )
    assert renamed.fetch_identity() != parsed.fetch_identity(), "mailbox is identity"


@pytest.mark.parametrize(
    ("raw", "path"),
    [
        ({"credential_id": None}, "config/credential_id"),
        ({"credential_id": "not-a-uuid"}, "config/credential_id"),
        ({"search": "BODY secret"}, "config/search"),
        ({"search": "FROM not-an-address"}, "config/search"),
        ({"search": "SUBJECT " + "x" * 201}, "config/search"),
        ({"mailbox": ""}, "config/mailbox"),
        ({"mailbox": "Ünïcode"}, "config/mailbox"),
        ({"items": "x"}, "config"),
        ({"source": "ftp"}, "config/source"),
    ],
)
def test_an_imap_config_refuses_what_it_should(raw: dict[str, Any], path: str) -> None:
    base: dict[str, Any] = {"source": "imap", "credential_id": str(uuid.uuid4()), "interval_s": 300}
    base.update(raw)
    if base.get("credential_id") is None:
        base.pop("credential_id")
    with pytest.raises(PollConfigError) as refused:
        parse_poll_config(base, min_interval_s=1)
    assert refused.value.path == path


@pytest.mark.parametrize(
    ("text", "criteria"),
    [
        ("ALL", "ALL"),
        ("unseen", "UNSEEN"),
        ("FROM billing@example.com", 'FROM "billing@example.com"'),
        ("SUBJECT Invoice 42", 'SUBJECT "Invoice 42"'),
        ("SUBJECT a\\b", 'SUBJECT "a\\\\b"'),
        ('SUBJECT say "hi"', 'SUBJECT "say \\"hi\\""'),
    ],
)
def test_a_search_is_quoted_by_the_code(text: str, criteria: str) -> None:
    search = parse_search(text)
    assert search is not None
    assert search.criteria() == criteria


@pytest.mark.parametrize("text", ["", "ALL now", "FROM", "SUBJECT", "NOT ALL", "SUBJECT a\r\nb"])
def test_a_search_outside_the_four_forms_is_refused(text: str) -> None:
    assert parse_search(text) is None


def test_mailbox_names_must_be_printable_ascii() -> None:
    assert valid_mailbox("INBOX")
    assert valid_mailbox("Folder/Sub Folder")
    assert not valid_mailbox("")
    assert not valid_mailbox("bad\r\nname")
    assert not valid_mailbox("Entwürfe")


def test_a_message_is_parsed_with_decoded_headers_text_and_attachments() -> None:
    message = EmailMessage()
    message["From"] = '"Bob" <bob@example.test>'
    message["To"] = MAIL_ADDRESS
    message["Cc"] = "carol@example.test"
    message["Subject"] = "=?utf-8?q?Gr=C3=BC=C3=9Fe?= now"
    message["Message-ID"] = "<abc@example.test>"
    message["Date"] = email.utils.format_datetime(_utc(2026, 12, 14, 9, 30))
    message.set_content(
        "<html><body><p>Hello</p><script>x()</script></body></html>", subtype="html"
    )
    message.add_attachment(
        b"%PDF-1.4 binary", maintype="application", subtype="pdf", filename="a.pdf"
    )

    parsed = parse_message(message.as_bytes(), uid=7, uidvalidity=99)

    assert parsed.uid == 7
    assert parsed.uidvalidity == 99
    assert parsed.subject == "Grüße now"
    assert "bob@example.test" in parsed.sender
    assert parsed.cc == "carol@example.test"
    assert parsed.message_id == "<abc@example.test>"
    assert parsed.date == "2026-12-14T09:30:00+00:00"
    assert parsed.text == "Hello"
    assert parsed.has_attachments is True
    assert "%PDF" not in json.dumps(parsed.payload())


def test_a_message_without_a_date_or_text_has_empty_fields() -> None:
    message = EmailMessage()
    message["Subject"] = "bare"

    parsed: ImapMessage = parse_message(message.as_bytes(), uid=1, uidvalidity=1)

    assert parsed.date is None
    assert parsed.text == ""
    assert parsed.has_attachments is False
    assert parsed.payload()["from"] == ""


def test_the_search_value_object_renders_its_canonical_text() -> None:
    assert ImapSearch("FROM", "a@b.co").text == "FROM a@b.co"
    assert ImapSearch("ALL").text == "ALL"


async def test_a_new_imap_trigger_has_no_poll_state_before_its_first_poll(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    owner, editor = await _editors(workspace_factory, as_workspace)
    credential_id = await _credential(owner, "127.0.0.1", 1143)
    _, trigger = await _live_imap(editor, _imap_config(credential_id, _token()))

    async with db.owner_engine.connect() as conn:
        state = (
            await conn.execute(
                text("SELECT poll_state FROM triggers WHERE id = CAST(:t AS uuid)"),
                {"t": trigger["id"]},
            )
        ).scalar_one()
    assert state is None
