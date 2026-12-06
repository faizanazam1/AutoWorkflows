"""Email Node (ticket 39, spec "Node types" and "Email").

The Node sends one email to the Workspace owner's verified address. The address, the budgets and
the send itself are the engine's (ctx.email). Before sending, the Node records the send under the
Lineage key (ctx.side_effect): a Step whose record is done returns the recorded result and sends
nothing, so a retry or a Replay on the same Lineage does not send twice.

The record is written as pending before the send and done after it. A crash between the send and
the done write leaves the record pending, so the next Attempt sends again. That window is the known
duplicate case, and the provider has no idempotency header to close it (Brevo).
"""

from typing import ClassVar

from pydantic import BaseModel

from autoworkflows.nodes.sdk import (
    Complete,
    EmailFailed,
    EmailRefused,
    Fail,
    NodeResult,
    NodeType,
    StepContext,
    template_field,
)

KIND = "email"


class EmailConfig(BaseModel):
    subject: str = template_field(min_length=1, max_length=200)
    body: str = template_field(min_length=1, max_length=10_000)


class EmailNode(NodeType):
    type: ClassVar[str] = "email"
    version: ClassVar[int] = 1
    Config = EmailConfig
    ports: ClassVar[tuple[str, ...]] = ("main",)

    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        assert isinstance(config, EmailConfig)
        record = await ctx.side_effect.begin(ctx.idempotency_key, KIND)
        if record.done:
            return Complete(output=record.result)

        try:
            receipt = await ctx.email.send(config.subject, config.body)
        except EmailRefused as exc:
            return Fail(exc.code, exc.message, retryable=False)
        except EmailFailed as exc:
            return Fail(
                exc.error_class,
                exc.message,
                retryable=exc.retryable,
                retry_after_s=exc.retry_after_s,
            )

        result = {"message_id": receipt.message_id}
        await ctx.side_effect.finish(ctx.idempotency_key, result)
        return Complete(output=result)
