"""Outbound email behind one interface (spec "Email").

Three backends. `SmtpEmailSender` speaks SMTP to the server of an `smtp` Credential (the Email
Node's normal path; the compose file runs a local mail catcher for it). Its host goes through the
outbound network policy when the caller passes one (ticket 10; the worker always does for the
Credential path). `BrevoEmailSender` posts
to Brevo's HTTPS API (`POST /v3/smtp/email`) through the guarded client; it is used when a Brevo
key is configured and the Node names no SMTP Credential. `ConsoleEmailSender` writes each message
to the log and is the fallback when neither exists. Tests use a recording sender
(tests/harness/email.py), the Brevo backend pointed at the scripted HTTP server, or the SMTP
backend pointed at a small in-process SMTP server (tests/harness/smtp_server.py).

Brevo has no idempotency header, so a send is not idempotent at the provider. The side-effect record
(engine/email.py) is what stops a duplicate in our own retries and Replays.

`ResendEmailSender` posts to Resend's `POST /emails` and sends the Step's Lineage key as the
`Idempotency-Key` header, so a retried Attempt that reaches the provider again is not delivered
twice. The other senders take the key and ignore it.
"""

import asyncio
import json
import logging
import smtplib
import socket
import ssl
from dataclasses import dataclass
from email.message import EmailMessage as MimeMessage
from email.utils import formataddr, make_msgid
from typing import Literal, Protocol

from autoworkflows.domain.email_delivery import EmailDelivery
from autoworkflows.domain.retries import (
    http_status_retryable,
    parse_retry_after,
    transport_error_retryable,
)
from autoworkflows.infra.http import (
    GuardedHttpClient,
    HttpTransportError,
    ResponseTooLarge,
    SsrfBlocked,
    SsrfPolicy,
    TooManyRedirects,
    vet_host,
)
from autoworkflows.infra.settings import Settings

logger = logging.getLogger(__name__)

BREVO_SEND_PATH = "/v3/smtp/email"
BREVO_TIMEOUT_S = 15.0
SMTP_TIMEOUT_S = 30.0
# Tests point this at the scripted server. Read at send time, so a test may replace it.
RESEND_BASE_URL = "https://api.resend.com"
RESEND_SEND_PATH = "/emails"
RESEND_TIMEOUT_S = 15.0


@dataclass(frozen=True)
class EmailMessage:
    # One address, or several separated by commas (domain/email_addresses.py checks them).
    to: str
    subject: str
    text: str
    category: Literal["account", "workflow"]
    reply_to: str | None = None


class EmailDeliveryError(Exception):
    """A send failed. `kind` is the error class; `retryable` and `retry_after_s` decide whether the
    engine retries the Step (domain/retries.py)."""

    def __init__(
        self,
        kind: str,
        message: str,
        *,
        retryable: bool,
        retry_after_s: float | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.retryable = retryable
        self.retry_after_s = retry_after_s


@dataclass(frozen=True)
class EmailSendResult:
    """What one send produced: the provider's message id when it has one, and the delivery the
    sender used (domain/email_delivery.py). The sender declares it; callers do not guess."""

    message_id: str | None
    delivery: EmailDelivery


class EmailSender(Protocol):
    """Sends one message and reports how it was delivered. `idempotency_key` is the Step's Lineage
    key; a sender whose provider can de-duplicate a send uses it, the others ignore it."""

    async def send(
        self, message: EmailMessage, *, idempotency_key: str | None = None
    ) -> EmailSendResult: ...


class ConsoleEmailSender:
    """Writes each message to the log instead of sending it."""

    async def send(
        self, message: EmailMessage, *, idempotency_key: str | None = None
    ) -> EmailSendResult:
        del idempotency_key
        logger.info(
            "email (%s) to=%s subject=%r\n%s",
            message.category,
            message.to,
            message.subject,
            message.text,
        )
        return EmailSendResult(message_id=None, delivery="logged")


class BrevoEmailSender:
    """Brevo's transactional email API. The key is sent in the `api-key` header."""

    def __init__(
        self,
        client: GuardedHttpClient,
        *,
        api_key: str,
        base_url: str,
        sender_email: str,
        sender_name: str,
    ) -> None:
        self._client = client
        self._api_key = api_key
        self._url = base_url.rstrip("/") + BREVO_SEND_PATH
        self._sender_email = sender_email
        self._sender_name = sender_name

    async def aclose(self) -> None:
        await self._client.aclose()

    async def send(
        self, message: EmailMessage, *, idempotency_key: str | None = None
    ) -> EmailSendResult:
        del idempotency_key  # Brevo has no idempotency header (see the module docstring).
        body: dict[str, object] = {
            "sender": {"email": self._sender_email, "name": self._sender_name},
            "to": [{"email": address.strip()} for address in message.to.split(",")],
            "subject": message.subject,
            "textContent": message.text,
        }
        if message.reply_to is not None:
            body["replyTo"] = {"email": message.reply_to}
        headers = {
            "api-key": self._api_key,
            "accept": "application/json",
            "content-type": "application/json",
        }
        try:
            response = await self._client.request(
                "POST",
                self._url,
                headers=headers,
                content=json.dumps(body, separators=(",", ":")).encode("utf-8"),
                timeout_s=BREVO_TIMEOUT_S,
            )
        except SsrfBlocked as exc:
            raise EmailDeliveryError("ssrf_blocked", str(exc), retryable=False) from exc
        except TooManyRedirects as exc:
            raise EmailDeliveryError("too_many_redirects", str(exc), retryable=False) from exc
        except ResponseTooLarge as exc:
            raise EmailDeliveryError("response_too_large", str(exc), retryable=False) from exc
        except HttpTransportError as exc:
            raise EmailDeliveryError(
                exc.kind, exc.message, retryable=transport_error_retryable(exc.kind)
            ) from exc

        if 200 <= response.status < 300:
            return EmailSendResult(message_id=_message_id(response.body), delivery="brevo")
        retryable = http_status_retryable(response.status)
        headers_lower = {name.lower(): value for name, value in response.headers.items()}
        raise EmailDeliveryError(
            f"email_http_{response.status}",
            f"the email provider answered HTTP {response.status}",
            retryable=retryable,
            retry_after_s=(
                parse_retry_after(headers_lower.get("retry-after")) if retryable else None
            ),
        )


class ResendEmailSender:
    """Resend's transactional email API (`POST /emails`), through the guarded client. The key is a
    bearer token. Every send carries `Idempotency-Key`, which Resend keeps for 24 hours, so a
    resend of the same Step does not deliver twice. The sender address is the Credential's `from`.
    """

    def __init__(self, client: GuardedHttpClient, *, api_key: str, sender_email: str) -> None:
        self._client = client
        self._api_key = api_key
        self._sender_email = sender_email

    async def send(
        self, message: EmailMessage, *, idempotency_key: str | None = None
    ) -> EmailSendResult:
        body: dict[str, object] = {
            "from": self._sender_email,
            "to": [address.strip() for address in message.to.split(",")],
            "subject": message.subject,
            "text": message.text,
        }
        if message.reply_to is not None:
            body["reply_to"] = message.reply_to
        headers = {
            "authorization": f"Bearer {self._api_key}",
            "accept": "application/json",
            "content-type": "application/json",
        }
        if idempotency_key is not None:
            headers["idempotency-key"] = idempotency_key
        url = RESEND_BASE_URL.rstrip("/") + RESEND_SEND_PATH
        try:
            response = await self._client.request(
                "POST",
                url,
                headers=headers,
                content=json.dumps(body, separators=(",", ":")).encode("utf-8"),
                timeout_s=RESEND_TIMEOUT_S,
            )
        except SsrfBlocked as exc:
            raise EmailDeliveryError("ssrf_blocked", str(exc), retryable=False) from exc
        except TooManyRedirects as exc:
            raise EmailDeliveryError("too_many_redirects", str(exc), retryable=False) from exc
        except ResponseTooLarge as exc:
            raise EmailDeliveryError("response_too_large", str(exc), retryable=False) from exc
        except HttpTransportError as exc:
            raise EmailDeliveryError(
                exc.kind, exc.message, retryable=transport_error_retryable(exc.kind)
            ) from exc

        if 200 <= response.status < 300:
            return EmailSendResult(message_id=_resend_id(response.body), delivery="resend")
        if response.status in (401, 403):
            raise EmailDeliveryError(
                "email_unauthorized",
                f"Resend refused the API key (HTTP {response.status})",
                retryable=False,
            )
        if response.status == 422:
            # A bad `from` or recipient. Resend's own message says which; it never echoes the key.
            raise EmailDeliveryError(
                "email_rejected",
                _provider_message(response.body) or "Resend rejected the sender or a recipient",
                retryable=False,
            )
        retryable = http_status_retryable(response.status)
        headers_lower = {name.lower(): value for name, value in response.headers.items()}
        raise EmailDeliveryError(
            "email_rate_limited" if response.status == 429 else f"email_http_{response.status}",
            f"Resend answered HTTP {response.status}",
            retryable=retryable,
            retry_after_s=(
                parse_retry_after(headers_lower.get("retry-after")) if retryable else None
            ),
        )


class _PinnedSMTP(smtplib.SMTP):
    """An SMTP session to a checked address that still names the host for TLS: the socket goes to
    `address`, and the certificate and SNI are checked against `server_name`. Nothing resolves
    `server_name` again. Same technique as infra/imap.py."""

    def __init__(
        self, *, address: str, server_name: str, port: int, timeout: float, implicit_tls: bool
    ) -> None:
        self._address = address
        self._implicit_tls = implicit_tls
        super().__init__(server_name, port, timeout=timeout)

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        sock = socket.create_connection((self._address, port), timeout)
        if self._implicit_tls:
            return ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        return sock


class SmtpEmailSender:
    """Sends through one SMTP server, with the standard library's client in a worker thread.

    `security` is `starttls` (upgrade after EHLO, certificate verified), `ssl` (TLS from the
    first byte) or `none` (plain, for a local mail catcher). A login is made only when a username
    is set.

    `policy` is the outbound network policy. The per-Credential path passes the worker's policy:
    the host then goes through the same address rules as HTTP (`vet_host`), and the connection is
    pinned to the checked address while TLS keeps the Credential's host name. The service's own
    SMTP settings (`smtp_*`) pass None: that is operator configuration, exempt from the guard.
    """

    def __init__(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str,
        security: Literal["none", "starttls", "ssl"],
        sender_email: str,
        sender_name: str,
        timeout_s: float = SMTP_TIMEOUT_S,
        policy: SsrfPolicy | None = None,
    ) -> None:
        self._host = host
        self._port = port
        self._username = username
        self._password = password
        self._security = security
        self._sender_email = sender_email
        self._sender_name = sender_name
        self._timeout_s = timeout_s
        self._policy = policy

    async def send(
        self, message: EmailMessage, *, idempotency_key: str | None = None
    ) -> EmailSendResult:
        del idempotency_key  # SMTP has no idempotency header.
        mime = MimeMessage()
        message_id = make_msgid(domain=self._sender_email.rpartition("@")[2] or None)
        mime["From"] = formataddr((self._sender_name, self._sender_email))
        mime["To"] = message.to
        mime["Subject"] = message.subject
        mime["Message-ID"] = message_id
        if message.reply_to is not None:
            mime["Reply-To"] = message.reply_to
        mime.set_content(message.text)
        recipients = [address.strip() for address in message.to.split(",")]
        address = await self._vet()
        try:
            await asyncio.to_thread(self._deliver, address, mime, recipients)
        except smtplib.SMTPAuthenticationError as exc:
            raise EmailDeliveryError(
                "smtp_auth_failed", "the SMTP server refused the login", retryable=False
            ) from exc
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused) as exc:
            raise EmailDeliveryError(
                "smtp_refused", "the SMTP server refused the sender or a recipient", retryable=False
            ) from exc
        except smtplib.SMTPResponseException as exc:
            raise EmailDeliveryError(
                f"smtp_{exc.smtp_code}",
                f"the SMTP server answered {exc.smtp_code}",
                retryable=400 <= exc.smtp_code < 500,
            ) from exc
        except (smtplib.SMTPException, OSError, ssl.SSLError, TimeoutError) as exc:
            raise EmailDeliveryError(
                "smtp_connection", f"could not send through {self._host}", retryable=True
            ) from exc
        return EmailSendResult(message_id=message_id, delivery="smtp")

    async def _vet(self) -> str:
        """The guard on the host, before anything connects. Returns the address to connect to.
        With no policy (the service's SMTP settings) that is the host itself."""
        if self._policy is None:
            return self._host
        host = self._host.strip().lower()
        try:
            address = await vet_host(host, self._port, self._policy, standard_ports_only=False)
        except SsrfBlocked as exc:
            raise EmailDeliveryError(
                "smtp_blocked", f"the SMTP host {host} is not allowed ({exc})", retryable=False
            ) from None
        except HttpTransportError:
            raise EmailDeliveryError(
                "smtp_connection", f"could not resolve the SMTP host {host}", retryable=True
            ) from None
        return str(address)

    def _deliver(self, address: str, mime: MimeMessage, recipients: list[str]) -> None:
        client = _PinnedSMTP(
            address=address,
            server_name=self._host.strip().lower(),
            port=self._port,
            timeout=self._timeout_s,
            implicit_tls=self._security == "ssl",
        )
        with client:
            if self._security == "starttls":
                client.starttls(context=ssl.create_default_context())
            if self._username:
                client.login(self._username, self._password)
            client.send_message(mime, from_addr=self._sender_email, to_addrs=recipients)


def _resend_id(raw: bytes) -> str | None:
    try:
        value = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None
    message_id = value.get("id") if isinstance(value, dict) else None
    return message_id if isinstance(message_id, str) else None


def _provider_message(raw: bytes) -> str | None:
    try:
        value = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None
    message = value.get("message") if isinstance(value, dict) else None
    return message if isinstance(message, str) and message else None


def _message_id(raw: bytes) -> str | None:
    try:
        value = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None
    message_id = value.get("messageId") if isinstance(value, dict) else None
    return message_id if isinstance(message_id, str) else None


def build_email_sender(settings: Settings, client: GuardedHttpClient) -> EmailSender:
    """The sender used when a Node names no SMTP Credential: Brevo when a key is configured, else
    the SMTP server of the `smtp_*` settings when `smtp_host` is set, else the console (the log)."""
    if settings.brevo_api_key is not None:
        return BrevoEmailSender(
            client,
            api_key=settings.brevo_api_key.get_secret_value(),
            base_url=settings.brevo_base_url,
            sender_email=settings.email_from_address,
            sender_name=settings.email_from_name,
        )
    if settings.smtp_host:
        return SmtpEmailSender(
            host=settings.smtp_host,
            port=settings.smtp_port,
            username=settings.smtp_username,
            password=settings.smtp_password.get_secret_value(),
            security=settings.smtp_security,
            sender_email=settings.email_from_address,
            sender_name=settings.email_from_name,
        )
    return ConsoleEmailSender()
