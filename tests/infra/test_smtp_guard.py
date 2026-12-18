"""The address guard on SMTP sends from an `smtp` Credential (ticket 10, spec "Email").

The per-Credential path passes the worker's outbound policy to `SmtpEmailSender`: the host goes
through `vet_host` before anything connects, the connection is pinned to the checked address, and
TLS checks the Credential's host name. The service's own SMTP settings pass no policy and stay
exempt (see tests/infra/test_email_sender.py for that path).
"""

import socket
import ssl
from typing import Any

import pytest

from autoworkflows.infra.email import EmailDeliveryError, EmailMessage, SmtpEmailSender
from autoworkflows.infra.http import PERMISSIVE_POLICY, SsrfPolicy
from tests.harness.http_server import FakeResolver
from tests.harness.smtp_server import ScriptedSmtpServer

MESSAGE = EmailMessage(to="a@one.example", subject="s", text="t", category="workflow")


def _sender(host: str, port: int, policy: SsrfPolicy | None, **overrides: Any) -> SmtpEmailSender:
    options: dict[str, Any] = {
        "host": host,
        "port": port,
        "username": "",
        "password": "",
        "security": "none",
        "sender_email": "noreply@example.test",
        "sender_name": "AutoWorkflows",
        "policy": policy,
    }
    options.update(overrides)
    return SmtpEmailSender(**options)


async def test_a_loopback_credential_is_refused_under_the_strict_policy_before_connecting() -> None:
    server = ScriptedSmtpServer()
    await server.start()
    try:
        sender = _sender("127.0.0.1", server.port, SsrfPolicy(resolver=FakeResolver()))
        with pytest.raises(EmailDeliveryError) as info:
            await sender.send(MESSAGE)
    finally:
        await server.aclose()

    assert info.value.kind == "smtp_blocked"
    assert info.value.retryable is False
    assert "127.0.0.1" in info.value.message
    assert server.received == []


async def test_a_name_with_one_blocked_address_among_several_is_refused() -> None:
    server = ScriptedSmtpServer()
    await server.start()
    try:
        resolver = FakeResolver({"mail.example.test": ["93.184.216.34", "10.0.0.5"]})
        sender = _sender("mail.example.test", server.port, SsrfPolicy(resolver=resolver))
        with pytest.raises(EmailDeliveryError) as info:
            await sender.send(MESSAGE)
    finally:
        await server.aclose()

    assert info.value.kind == "smtp_blocked"
    assert server.received == []


async def test_a_name_that_does_not_resolve_is_a_retryable_connection_failure() -> None:
    sender = _sender("unknown.example.test", 587, SsrfPolicy(resolver=FakeResolver({})))
    with pytest.raises(EmailDeliveryError) as info:
        await sender.send(MESSAGE)

    assert info.value.kind == "smtp_connection"
    assert info.value.retryable is True


async def test_the_default_policy_lets_a_loopback_mail_catcher_receive_the_message() -> None:
    server = ScriptedSmtpServer()
    await server.start()
    try:
        sender = _sender("127.0.0.1", server.port, PERMISSIVE_POLICY)
        sent = await sender.send(MESSAGE)
    finally:
        await server.aclose()

    assert sent.delivery == "smtp"
    assert [mail.recipients for mail in server.received] == [("a@one.example",)]


async def test_an_allowed_name_resolves_once_and_tls_still_checks_the_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The socket goes to the vetted address (127.0.0.1, the name's only record), and the TLS
    # context is given the Credential's host name, not the IP. The fake context stops the
    # handshake right after recording what it was asked to verify.
    server = ScriptedSmtpServer()
    await server.start()
    seen: dict[str, object] = {}

    class _RecordingContext:
        def wrap_socket(self, sock: socket.socket, *, server_hostname: str) -> socket.socket:
            seen["server_hostname"] = server_hostname
            seen["peer"] = sock.getpeername()[0]
            sock.close()
            raise ssl.SSLError("stopped after recording the TLS name")

    monkeypatch.setattr(ssl, "create_default_context", lambda *a, **k: _RecordingContext())
    resolver = FakeResolver({"mail.example.test": ["127.0.0.1"]})
    try:
        sender = _sender(
            "mail.example.test",
            server.port,
            SsrfPolicy(test_allow=frozenset({("127.0.0.1", server.port)}), resolver=resolver),
            security="ssl",
        )
        with pytest.raises(EmailDeliveryError) as info:
            await sender.send(MESSAGE)
    finally:
        await server.aclose()

    assert info.value.kind == "smtp_connection"
    assert seen == {"server_hostname": "mail.example.test", "peer": "127.0.0.1"}
    assert resolver.lookups == ["mail.example.test"]
