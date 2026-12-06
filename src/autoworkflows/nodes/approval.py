"""Approval Node: a person gates a Step by approving or rejecting it (ticket 50, spec "Durable
waits": Approval).

The first call suspends with an approval request. The message is a Template, so the engine has
rendered it before this call, and the engine stores it as the pending approval's text. The Node
has no resume URL: the decision goes only through the authenticated API, which resumes the Step
with `ctx.resume` = {reason: "decision", payload: {decision, comment, decided_by, decided_at}}.
The decision picks the port: `approved` or `rejected`.

With `timeout_s` set, the engine's timer resumes the Step with reason "timer" and the Node fails it
as approval_timeout, which an Error edge can take. That is the Wait Node's behaviour. The Node
reads no clock.
"""

from typing import ClassVar

from pydantic import BaseModel, Field

from autoworkflows.nodes.sdk import (
    ApprovalRequest,
    Complete,
    Fail,
    NodeResult,
    NodeType,
    RetryPolicy,
    StepContext,
    Suspend,
    template_field,
)
from autoworkflows.nodes.wait import MAX_WAIT_S

APPROVED = "approved"
REJECTED = "rejected"
DECISION_REASON = "decision"


class ApprovalConfig(BaseModel):
    # Shown to the approvers. Optional: an approval with no message is still listed.
    message: str | None = template_field(default=None, max_length=2000)
    # Optional. Unset: the Step waits for a decision for as long as the Run lives. Same bounds as
    # the Wait Node.
    timeout_s: int | None = Field(default=None, ge=1, le=MAX_WAIT_S)


class ApprovalNode(NodeType):
    type: ClassVar[str] = "approval"
    version: ClassVar[int] = 1
    Config = ApprovalConfig
    ports: ClassVar[tuple[str, ...]] = (APPROVED, REJECTED)
    # Waiting costs no retry: a decision is final, and a timeout is final too.
    default_retry: ClassVar[RetryPolicy] = RetryPolicy(max_attempts=1)

    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        assert isinstance(config, ApprovalConfig)
        if ctx.resume is None:
            return Suspend(
                wake_at_s=None if config.timeout_s is None else float(config.timeout_s),
                approval=ApprovalRequest(message=config.message),
            )
        if ctx.resume.get("reason") == DECISION_REASON:
            payload = ctx.resume.get("payload") or {}
            port = APPROVED if payload.get("decision") == APPROVED else REJECTED
            return Complete(output=payload, port=port)
        return Fail(
            "approval_timeout",
            f"no decision arrived within {config.timeout_s} s",
            retryable=False,
        )
