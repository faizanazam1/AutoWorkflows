"""Which EmailSender backend the app uses (spec "Email": Brevo with a key, an SMTP server when one
is configured, the log otherwise), and the SMTP sender itself."""

import pytest

from autoworkflows.infra.email import (
    BrevoEmailSender,
    ConsoleEmailSender,
    EmailDeliveryError,
    EmailMessage,
    SmtpEmailSender,
    build_email_sender,
)
from autoworkflows.infra.http import GuardedHttpClient
from autoworkflows.infra.settings import Settings
from tests.harness.smtp_server import ScriptedSmtpServer

DATABASE_URL = "postgresql+asyncpg://user:pass@localhost:5432/unused"


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, database_url=DATABASE_URL, **overrides)  # type: ignore[call-arg]


async def test_the_console_backend_is_used_without_a_brevo_key_or_smtp_host() -> None:
    client = GuardedHttpClient()
    try:
        sender = build_email_sender(_settings(), client)
    finally:
        await client.aclose()

    assert isinstance(sender, ConsoleEmailSender)


async def test_the_brevo_backend_is_used_when_a_key_is_configured() -> None:
    client = GuardedHttpClient()
    try:
        sender = build_email_sender(
            _settings(brevo_api_key="xkeysib-test", smtp_host="mailcatcher"), client
        )
    finally:
        await client.aclose()

    assert isinstance(sender, BrevoEmailSender)


async def test_the_smtp_backend_is_used_when_a_host_is_configured_and_there_is_no_key() -> None:
    client = GuardedHttpClient()
    try:
        sender = build_email_sender(_settings(smtp_host="mailcatcher"), client)
    finally:
        await client.aclose()

    assert isinstance(sender, SmtpEmailSender)


async def test_the_smtp_sender_delivers_one_message_to_every_recipient() -> None:
    server = ScriptedSmtpServer()
    await server.start()
    try:
        sender = SmtpEmailSender(
            host="127.0.0.1",
            port=server.port,
            username="",
            password="",
            security="none",
            sender_email="noreply@example.test",
            sender_name="AutoWorkflows",
        )
        sent = await sender.send(
            EmailMessage(
                to="a@one.example, b@two.example",
                subject="Subject line",
                text="Body text",
                category="workflow",
                reply_to="replies@example.test",
            )
        )
    finally:
        await server.aclose()

    [mail] = server.received
    assert mail.recipients == ("a@one.example", "b@two.example")
    assert mail.message["From"] == "AutoWorkflows <noreply@example.test>"
    assert mail.message["Reply-To"] == "replies@example.test"
    assert mail.message["Message-ID"] == sent.message_id
    assert sent.delivery == "smtp"
    assert mail.message.get_content().strip() == "Body text"


async def test_the_smtp_sender_reports_a_refusing_server_as_a_delivery_error() -> None:
    server = ScriptedSmtpServer()
    await server.start()
    server.fail_next("554 5.7.1 no thanks")
    try:
        sender = SmtpEmailSender(
            host="127.0.0.1",
            port=server.port,
            username="",
            password="",
            security="none",
            sender_email="noreply@example.test",
            sender_name="AutoWorkflows",
        )
        with pytest.raises(EmailDeliveryError) as info:
            await sender.send(
                EmailMessage(to="a@one.example", subject="s", text="t", category="workflow")
            )
    finally:
        await server.aclose()

    assert info.value.kind == "smtp_554"
    assert info.value.retryable is False
