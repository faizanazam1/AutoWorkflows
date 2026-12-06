"""Outbound email behind one interface (spec "Email").

Two backends. `BrevoEmailSender` posts to Brevo's HTTPS API (`POST /v3/smtp/email`) through the
SSRF-guarded client; it is used when a Brevo key is configured. `ConsoleEmailSender` writes each
message to the log and is used otherwise, and in development. Tests use a recording sender
(tests/harness/email.py), or the Brevo backend pointed at the scripted HTTP server.

Brevo has no idempotency header, so a send is not idempotent at the provider. The side-effect record
(engine/email.py) is what stops a duplicate in our own retries and Replays.
"""

import json
import logging
from dataclasses import dataclass
from typing import Literal, Protocol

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
    TooManyRedirects,
)
from autoworkflows.infra.settings import Settings

logger = logging.getLogger(__name__)

BREVO_SEND_PATH = "/v3/smtp/email"
BREVO_TIMEOUT_S = 15.0


@dataclass(frozen=True)
class EmailMessage:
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


class EmailSender(Protocol):
    """Sends one message. Returns the provider's message id when it has one."""

    async def send(self, message: EmailMessage) -> str | None: ...


class ConsoleEmailSender:
    """Writes each message to the log instead of sending it."""

    async def send(self, message: EmailMessage) -> str | None:
        logger.info(
            "email (%s) to=%s subject=%r\n%s",
            message.category,
            message.to,
            message.subject,
            message.text,
        )
        return None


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

    async def send(self, message: EmailMessage) -> str | None:
        body: dict[str, object] = {
            "sender": {"email": self._sender_email, "name": self._sender_name},
            "to": [{"email": message.to}],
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
            return _message_id(response.body)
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


def _message_id(raw: bytes) -> str | None:
    try:
        value = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None
    message_id = value.get("messageId") if isinstance(value, dict) else None
    return message_id if isinstance(message_id, str) else None


def build_email_sender(settings: Settings, client: GuardedHttpClient) -> EmailSender:
    """Brevo when a key is configured, the console otherwise."""
    if settings.brevo_api_key is None:
        return ConsoleEmailSender()
    return BrevoEmailSender(
        client,
        api_key=settings.brevo_api_key.get_secret_value(),
        base_url=settings.brevo_base_url,
        sender_email=settings.email_from_address,
        sender_name=settings.email_from_name,
    )
