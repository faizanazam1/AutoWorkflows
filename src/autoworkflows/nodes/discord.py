"""Discord Node (ticket 40, spec "Node types", "Secrets" and "Outbound integrations").

The Node posts one message through a Discord webhook. The webhook URL is a credential of kind
discord_webhook: it comes from the credential only, never from the config, the output or a log.
The engine registers its values with the redactor when the credential is read, so the URL and its
token are scrubbed from every output and error the Step produces.

The post is sent through ctx.http (the SSRF-guarded client). Before the post, the Node records it
under the Lineage key (ctx.side_effect), as the Email Node does: a Step whose record is done
returns the recorded result and posts nothing, so a retry or a Replay on the same Lineage does not
post twice. The record is pending before the post and done after a success. A crash between the
post and the done write leaves it pending, so the next Attempt posts again. Discord has no
idempotency header to close that window.

A 429 is retryable and waits for the `retry_after` in the body (seconds, a float), or the
Retry-After header when the body has none. A 404 means the webhook was deleted, which is fatal.
Other statuses are classified by domain/retries.py.
"""

import json
import math
import uuid
from typing import Any, ClassVar

from pydantic import BaseModel

from autoworkflows.domain.quotas import Quotas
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

KIND = "discord"
WEBHOOK_KIND = "discord_webhook"
# The Discord API answers with the posted message when asked to (`?wait=true`), so its id is known.
WAIT_QUERY = "wait=true"
TIMEOUT_S = 15.0


class DiscordConfig(BaseModel):
    credential_id: uuid.UUID = credential_field((WEBHOOK_KIND,), default=...)
    content: str = template_field(min_length=1, max_length=2000)
    username: str | None = template_field(default=None, min_length=1, max_length=80)


class DiscordNode(NodeType):
    type: ClassVar[str] = "discord"
    version: ClassVar[int] = 1
    Config = DiscordConfig
    ports: ClassVar[tuple[str, ...]] = ("main",)
    literal_fields: ClassVar[tuple[str, ...]] = ("/credential_id",)
    credential_fields: ClassVar[tuple[str, ...]] = ("/credential_id",)

    # `aw_quota_discord_per_min` posts a minute per Workspace (spec "Quotas": Discord 20/min).
    # One bucket for all webhooks.
    @classmethod
    def rate_limit_for(cls, quotas: Quotas) -> tuple[int, float] | None:
        return (quotas.discord_per_min, 60.0)

    @classmethod
    def rate_limit_key(cls, config: BaseModel) -> str | None:
        del config
        return KIND

    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        assert isinstance(config, DiscordConfig)
        try:
            credential = await ctx.credentials.get(config.credential_id)
        except MissingCredential:
            return Fail("missing_credential", "the credential does not exist in this workspace")
        except CredentialUnreadable:
            return Fail("credential_unreadable", "the credential could not be decrypted")
        if credential.kind != WEBHOOK_KIND:
            return Fail(
                "credential_kind_mismatch",
                f"a {credential.kind} credential cannot be used by a Discord Node",
                retryable=False,
            )

        record = await ctx.side_effect.begin(ctx.idempotency_key, KIND)
        if record.done:
            return Complete(output=record.result)

        payload: dict[str, str] = {"content": config.content}
        if config.username is not None:
            payload["username"] = config.username
        body = json.dumps(payload, allow_nan=False).encode("utf-8")
        url = f"{credential.secret['url']}?{WAIT_QUERY}"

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


async def _finish(ctx: StepContext, response: HttpResponse) -> NodeResult:
    """Turn Discord's answer into the Step's result. A success records the post as done."""
    if 200 <= response.status < 300:
        result = {"message_id": _message_id(response.body)}
        await ctx.side_effect.finish(ctx.idempotency_key, result)
        return Complete(output=result)
    if response.status == 429:
        return Fail(
            "discord_rate_limited",
            "Discord rate limited the post",
            retryable=True,
            retry_after_s=_retry_after(response),
        )
    if response.status == 404:
        return Fail(
            "discord_webhook_not_found",
            "the Discord webhook does not exist (it was deleted)",
            retryable=False,
        )
    return Fail(
        f"discord_http_{response.status}",
        f"Discord answered HTTP {response.status}",
        retryable=http_status_retryable(response.status),
    )


def _json_object(raw: bytes) -> dict[str, Any] | None:
    try:
        value = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _message_id(raw: bytes) -> str | None:
    parsed = _json_object(raw)
    value = parsed.get("id") if parsed is not None else None
    return value if isinstance(value, str) else None


def _retry_after(response: HttpResponse) -> float | None:
    """The body's retry_after in seconds (Discord sends a float), else the Retry-After header."""
    parsed = _json_object(response.body)
    value = parsed.get("retry_after") if parsed is not None else None
    if (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    ):
        return float(value)
    return parse_retry_after(response.headers.get("retry-after"))
