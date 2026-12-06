"""Wait Node: pause a branch until an external system calls its one-time resume URL (ticket 49,
spec "Durable waits").

The first call suspends with a resume token and, when `timeout_s` is set, a wake time. The engine
generates the token, stores its hash and seals the resume URL for expression data
(`steps.<key>.resume_url`). The Node never sees the token.

When the webhook resume arrives, `ctx.resume` is {reason: "webhook", payload: <body>}, and the
body becomes the output. When the timeout fires, `ctx.resume` is {reason: "timer", payload: None},
and the Step fails as wait_timeout, which an Error edge can take. The engine owns the timer, so the
Node reads no clock.
"""

from typing import ClassVar

from pydantic import BaseModel, Field

from autoworkflows.nodes.sdk import (
    Complete,
    Fail,
    NodeResult,
    NodeType,
    RetryPolicy,
    StepContext,
    Suspend,
)

# The spec's upper bound for any wait: 30 days.
MAX_WAIT_S = 30 * 24 * 60 * 60


class WaitConfig(BaseModel):
    # Optional. Unset: the Wait waits for its resume URL for as long as the Run lives.
    timeout_s: int | None = Field(default=None, ge=1, le=MAX_WAIT_S)


class WaitNode(NodeType):
    type: ClassVar[str] = "wait"
    version: ClassVar[int] = 1
    Config = WaitConfig
    ports: ClassVar[tuple[str, ...]] = ("main",)
    # Waiting costs no retry: a resumed Attempt is free, and a timeout is final.
    default_retry: ClassVar[RetryPolicy] = RetryPolicy(max_attempts=1)

    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        assert isinstance(config, WaitConfig)
        if ctx.resume is None:
            return Suspend(
                resume_token=True,
                wake_at_s=None if config.timeout_s is None else float(config.timeout_s),
            )
        if ctx.resume.get("reason") == "webhook":
            return Complete(output=ctx.resume.get("payload"))
        return Fail(
            "wait_timeout",
            f"no resume arrived within {config.timeout_s} s",
            retryable=False,
        )
