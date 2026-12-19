"""Telegram Node (ticket 03, spec "Node types", "Outbound integrations" and "Secrets").

The Node sends one message with a Telegram bot. The bot token is a credential of kind
telegram_bot: it comes from the credential only, never from the config, the output or a log. The
Bot API puts the token in the URL path (`/bot<token>/sendMessage`), so the URL is secret too. The
engine registers the token with the redactor when the credential is read, and the redactor scrubs
the raw token wherever it appears, URLs included, so it reaches no output, error or log line.

`chat_id` is a Template. A value of digits (optionally with a leading minus, as group ids are) is
sent as a JSON number; anything else, such as `@channelname`, is sent as a string.

The message is sent through ctx.http (the SSRF-guarded client). Before the send, the Node records
it under the Lineage key (ctx.side_effect), as the Discord Node does: a Step whose record is done
returns the recorded result and sends nothing, so a retry or a Replay on the same Lineage does not
send twice. The record is pending before the send and done after a success. A crash between the
send and the done write leaves it pending, so the next Attempt sends again. Telegram has no
idempotency key to close that window.

Telegram's answer is JSON `{ok, result | error_code, description, parameters}`:
- `ok: true` completes with `{message_id, chat_id}`.
- 429 is retryable and waits for `parameters.retry_after`, or the Retry-After header.
- 401 (bad token) is fatal as telegram_unauthorized.
- 400 (bad chat id, parse error) and 403 (bot blocked or not in the chat) are fatal, with the
  `description` in the message.
- Other statuses are classified by domain/retries.py.

The API base is the module constant TELEGRAM_API_BASE. Production keeps it at
https://api.telegram.org; the tests point it at the scripted server.
"""

import json
import math
import re
import uuid
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, Field

from autoworkflows.domain.retries import (
    http_status_retryable,
    parse_retry_after,
    transport_error_retryable,
)
from autoworkflows.nodes.sdk import (
    Complete,
    CredentialUnreadable,
    Fail,
    HttpResponse,
    MissingCredential,
    NodeResult,
    NodeType,
    OutboundBlocked,
    OutboundTransportError,
    StepContext,
    credential_field,
    template_field,
)

KIND = "telegram"
BOT_KIND = "telegram_bot"
TELEGRAM_API_BASE = "https://api.telegram.org"
TIMEOUT_S = 15.0
# Telegram refuses longer texts (after entity parsing); the Config enforces the same limit.
MAX_TEXT_LENGTH = 4096
# A chat id that is a number: a user, or a group or channel (negative, as -100...).
_NUMERIC_CHAT_ID = re.compile(r"-?[0-9]+")
_DESCRIPTION_MAX = 300


class TelegramConfig(BaseModel):
    credential_id: uuid.UUID = credential_field((BOT_KIND,), default=...)
    chat_id: str = template_field(min_length=1, max_length=255)
    text: str = template_field(min_length=1, max_length=MAX_TEXT_LENGTH)
    parse_mode: Literal["MarkdownV2", "HTML"] | None = Field(default=None)
    disable_notification: bool | None = Field(default=None)


class TelegramNode(NodeType):
    type: ClassVar[str] = "telegram"
    version: ClassVar[int] = 1
    Config = TelegramConfig
    ports: ClassVar[tuple[str, ...]] = ("main",)
    literal_fields: ClassVar[tuple[str, ...]] = ("/credential_id",)
    credential_fields: ClassVar[tuple[str, ...]] = ("/credential_id",)

    # Telegram limits a bot to about 30 messages a second overall and fewer per chat. The Node
    # paces at 30 a minute per Workspace: one bucket for every bot and chat.
    rate_limit: ClassVar[tuple[int, float] | None] = (30, 60.0)

    @classmethod
    def rate_limit_key(cls, config: BaseModel) -> str | None:
        del config
        return KIND

    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        assert isinstance(config, TelegramConfig)
        try:
            credential = await ctx.credentials.get(config.credential_id)
        except MissingCredential:
            return Fail("missing_credential", "the credential does not exist in this workspace")
        except CredentialUnreadable:
            return Fail("credential_unreadable", "the credential could not be decrypted")
        if credential.kind != BOT_KIND:
            return Fail(
                "credential_kind_mismatch",
                f"a {credential.kind} credential cannot be used by a Telegram Node",
                retryable=False,
            )
        token = credential.secret.get("token")
        if not token:
            return Fail("credential_unreadable", "the credential has an unexpected shape")
        if len(config.text) > MAX_TEXT_LENGTH:
            return Fail(
                "telegram_text_too_long",
                f"the message is longer than {MAX_TEXT_LENGTH} characters",
                retryable=False,
            )

        payload: dict[str, Any] = {"chat_id": _chat_id(config.chat_id), "text": config.text}
        if config.parse_mode is not None:
            payload["parse_mode"] = config.parse_mode
        if config.disable_notification is not None:
            payload["disable_notification"] = config.disable_notification

        record = await ctx.side_effect.begin(ctx.idempotency_key, KIND)
        if record.done:
            return Complete(output=record.result)

        body = json.dumps(payload, allow_nan=False).encode("utf-8")
        url = f"{TELEGRAM_API_BASE}/bot{token}/sendMessage"

        try:
            response = await ctx.http.request(
                "POST",
                url,
                headers={"Content-Type": "application/json"},
                content=body,
                timeout_s=TIMEOUT_S,
            )
        except OutboundBlocked as exc:
            return Fail(exc.code, exc.message, retryable=False)
        except OutboundTransportError as exc:
            return Fail(exc.kind, exc.message, retryable=transport_error_retryable(exc.kind))

        return await _finish(ctx, response)


def _chat_id(value: str) -> int | str:
    """Digits are a numeric chat id; anything else (such as @channelname) stays a string."""
    text = value.strip()
    if _NUMERIC_CHAT_ID.fullmatch(text):
        return int(text)
    return text


async def _finish(ctx: StepContext, response: HttpResponse) -> NodeResult:
    """Turn Telegram's answer into the Step's result. A success records the send as done."""
    parsed = _json_object(response.body)
    if 200 <= response.status < 300:
        if parsed is not None and parsed.get("ok") is True:
            result = _sent_message(parsed.get("result"))
            await ctx.side_effect.finish(ctx.idempotency_key, result)
            return Complete(output=result)
        return Fail(
            "telegram_bad_response",
            "Telegram answered without confirming the message",
            retryable=False,
        )
    if response.status == 429:
        return Fail(
            "telegram_rate_limited",
            f"Telegram rate limited the message: {_description(parsed)}",
            retryable=True,
            retry_after_s=_retry_after(parsed, response),
        )
    if response.status == 401:
        return Fail(
            "telegram_unauthorized",
            "Telegram rejected the bot token",
            retryable=False,
        )
    if response.status in (400, 403):
        return Fail(
            f"telegram_http_{response.status}",
            f"Telegram answered HTTP {response.status}: {_description(parsed)}",
            retryable=False,
        )
    return Fail(
        f"telegram_http_{response.status}",
        f"Telegram answered HTTP {response.status}: {_description(parsed)}",
        retryable=http_status_retryable(response.status),
    )


def _json_object(raw: bytes) -> dict[str, Any] | None:
    try:
        value = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _sent_message(result: Any) -> dict[str, Any]:
    """The Step's output: the id of the sent message and of its chat."""
    message: dict[str, Any] = result if isinstance(result, dict) else {}
    chat = message.get("chat")
    chat_id = chat.get("id") if isinstance(chat, dict) else None
    return {"message_id": message.get("message_id"), "chat_id": chat_id}


def _description(parsed: dict[str, Any] | None) -> str:
    value = parsed.get("description") if parsed is not None else None
    if not isinstance(value, str) or not value:
        return "no description"
    return value[:_DESCRIPTION_MAX]


def _retry_after(parsed: dict[str, Any] | None, response: HttpResponse) -> float | None:
    """The `parameters.retry_after` in seconds (Telegram sends an integer), else the header."""
    params = parsed.get("parameters") if parsed is not None else None
    value = params.get("retry_after") if isinstance(params, dict) else None
    if (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    ):
        return float(value)
    return parse_retry_after(response.headers.get("retry-after"))
