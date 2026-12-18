"""Slack Node (ticket 02, spec "Node types", "Outbound integrations" and "Secrets").

The Node posts one message to a Slack channel through an incoming webhook. The webhook URL is a
credential of kind slack_webhook: it comes from the credential only, never from the config, the
output or a log. The engine registers its values with the redactor when the credential is read,
so the URL and its token are scrubbed from every output and error the Step produces.

`text` is the message. `blocks` is optional Block Kit: when it is given it must evaluate to a JSON
array (a whole-value Template keeps the array's type), or the Step fails with slack_invalid_blocks.

The post is sent through ctx.http (the SSRF-guarded client). Before the post, the Node records it
under the Lineage key (ctx.side_effect), as the Discord and Email Nodes do: a Step whose record is
done returns the recorded result and posts nothing, so a retry or a Replay on the same Lineage does
not post twice. The record is pending before the post and done after a success. A crash between
the post and the done write leaves it pending, so the next Attempt posts again. Slack has no
idempotency header to close that window.

Slack answers a successful post with the text `ok`, so the output is {"ok": true}. Slack answers
an error with a short error string as plain text (invalid_payload, no_text, ...). A 400 with such a
string is fatal and the string is in the error message. A 429 is retryable and waits for the
Retry-After header. A 404 means the webhook was removed and a 410 means the channel was archived;
both are fatal. Other statuses are classified by domain/retries.py.

Posts are paced at 60 a minute per Workspace, one bucket for every Slack webhook (Slack allows
about one message a second per webhook).
"""

import json
import re
import uuid
from typing import Any, ClassVar

from pydantic import BaseModel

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

KIND = "slack"
WEBHOOK_KIND = "slack_webhook"
TIMEOUT_S = 15.0
# Slack's error strings are short lowercase words joined by underscores (invalid_payload, no_text).
# Only a string of that shape is shown; anything else is reported by its status alone.
_SLACK_ERROR = re.compile(r"[a-z_]{1,64}")


class SlackConfig(BaseModel):
    credential_id: uuid.UUID = credential_field((WEBHOOK_KIND,), default=...)
    text: str = template_field(min_length=1, max_length=40_000)
    # Block Kit. A Template: after resolution it must be a JSON array (checked by the Node).
    blocks: Any = template_field(default=None)


class SlackNode(NodeType):
    type: ClassVar[str] = "slack"
    version: ClassVar[int] = 1
    Config = SlackConfig
    ports: ClassVar[tuple[str, ...]] = ("main",)
    literal_fields: ClassVar[tuple[str, ...]] = ("/credential_id",)
    credential_fields: ClassVar[tuple[str, ...]] = ("/credential_id",)

    # Slack allows about one message a second per webhook. The bucket is 60 a minute per Workspace,
    # one for all webhooks.
    rate_limit: ClassVar[tuple[int, float] | None] = (60, 60.0)

    @classmethod
    def rate_limit_key(cls, config: BaseModel) -> str | None:
        del config
        return KIND

    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        assert isinstance(config, SlackConfig)
        try:
            credential = await ctx.credentials.get(config.credential_id)
        except MissingCredential:
            return Fail("missing_credential", "the credential does not exist in this workspace")
        except CredentialUnreadable:
            return Fail("credential_unreadable", "the credential could not be decrypted")
        if credential.kind != WEBHOOK_KIND:
            return Fail(
                "credential_kind_mismatch",
                f"a {credential.kind} credential cannot be used by a Slack Node",
                retryable=False,
            )

        payload: dict[str, Any] = {"text": config.text}
        if config.blocks is not None:
            if not isinstance(config.blocks, list):
                return Fail(
                    "slack_invalid_blocks",
                    "blocks must be a JSON array (Block Kit)",
                    retryable=False,
                )
            payload["blocks"] = config.blocks
        try:
            body = json.dumps(payload, allow_nan=False).encode("utf-8")
        except ValueError:
            return Fail("slack_invalid_blocks", "blocks cannot be sent as JSON", retryable=False)

        record = await ctx.side_effect.begin(ctx.idempotency_key, KIND)
        if record.done:
            return Complete(output=record.result)

        try:
            response = await ctx.http.request(
                "POST",
                credential.secret["url"],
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
    """Turn Slack's answer into the Step's result. A success records the post as done."""
    if 200 <= response.status < 300:
        result = {"ok": True}
        await ctx.side_effect.finish(ctx.idempotency_key, result)
        return Complete(output=result)
    if response.status == 429:
        return Fail(
            "slack_rate_limited",
            "Slack rate limited the post",
            retryable=True,
            retry_after_s=parse_retry_after(response.headers.get("retry-after")),
        )
    if response.status == 404:
        return Fail(
            "slack_webhook_not_found",
            "the Slack webhook does not exist (it was removed)",
            retryable=False,
        )
    if response.status == 410:
        return Fail(
            "slack_webhook_gone",
            "the Slack channel is archived or the webhook is disabled",
            retryable=False,
        )
    if response.status == 400:
        return _bad_request(response)
    return Fail(
        f"slack_http_{response.status}",
        f"Slack answered HTTP {response.status}",
        retryable=http_status_retryable(response.status),
    )


def _bad_request(response: HttpResponse) -> Fail:
    """A 400 is fatal. Slack names the reason in its plain-text body, which is shown when it is a
    short error string."""
    reason = response.body.decode("utf-8", errors="replace").strip()
    if _SLACK_ERROR.fullmatch(reason):
        return Fail(
            f"slack_{reason}",
            f"Slack answered HTTP 400: {reason}",
            retryable=False,
        )
    return Fail("slack_http_400", "Slack answered HTTP 400", retryable=False)
