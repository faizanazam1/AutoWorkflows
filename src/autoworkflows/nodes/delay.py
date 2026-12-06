"""Delay Node: pause a branch for a fixed duration without holding a worker (ticket 48, spec
"Durable waits").

The first call suspends the Step for `duration_s` seconds. The engine computes the wake time on
the database clock. When it passes, the Step is claimed again with `ctx.resume` set, and the
Delay completes. The Node reads no clock and does no time arithmetic itself.

`until` (an absolute timestamp) is not supported yet. It would need the engine to turn an
absolute time into a relative wait in SQL, and no workflow needs it in this ticket.
"""

from typing import ClassVar

from pydantic import BaseModel, Field

from autoworkflows.nodes.sdk import (
    Complete,
    NodeResult,
    NodeType,
    RetryPolicy,
    StepContext,
    Suspend,
)

# The spec's upper bound: 30 days.
MAX_DELAY_S = 30 * 24 * 60 * 60


class DelayConfig(BaseModel):
    duration_s: int = Field(ge=1, le=MAX_DELAY_S)


class DelayNode(NodeType):
    type: ClassVar[str] = "delay"
    version: ClassVar[int] = 1
    Config = DelayConfig
    ports: ClassVar[tuple[str, ...]] = ("main",)
    # Waiting costs no retry: a Delay has nothing to retry, and its resumed Attempt is free anyway.
    default_retry: ClassVar[RetryPolicy] = RetryPolicy(max_attempts=1)

    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        assert isinstance(config, DelayConfig)
        if ctx.resume is None:
            return Suspend(wake_at_s=float(config.duration_s))
        return Complete(output={"waited_s": config.duration_s})
