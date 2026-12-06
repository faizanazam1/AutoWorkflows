"""Test-only Node types. Registered in a fresh registry by the `node_registry` fixture.

ScriptedNode completes or fails on the outcome its config names, so a test chooses what each
Step does. EchoNode completes with what it was given, so a test can read the data flow.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, ClassVar, Literal

from pydantic import BaseModel

from autoworkflows.nodes.sdk import Complete, Fail, NodeResult, NodeType, StepContext


class ScriptedConfig(BaseModel):
    # "raise" throws an exception the executor does not handle, which the engine treats as an
    # unexpected error (retryable).
    outcome: Literal["succeed", "fail", "raise"] = "succeed"
    output: Any = None
    # The port a successful Step emits.
    port: str = "main"
    # The error_class a failing Step reports.
    error_class: str = "scripted_failure"
    # Whether a failing Step is retryable.
    retryable: bool = False
    # Free-form: template tests put `{{ }}` strings here.
    params: dict[str, Any] = {}
    # A raw JSONata Expression, listed in ScriptedNode.expression_fields.
    expression: str | None = None
    # Seconds the executor waits before it returns, so a fault test can kill a worker mid-Step.
    sleep_s: float = 0.0


class ScriptedNode(NodeType):
    type: ClassVar[str] = "test.scripted"
    version: ClassVar[int] = 1
    # No annotation here: inside a class body the name `type` above shadows the builtin.
    Config = ScriptedConfig
    ports: ClassVar[tuple[str, ...]] = ("main", "alt")
    expression_fields: ClassVar[tuple[str, ...]] = ("/expression",)

    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        assert isinstance(config, ScriptedConfig)
        if config.outcome == "fail":
            return Fail(config.error_class, "scripted failure", retryable=config.retryable)
        if config.outcome == "raise":
            raise RuntimeError("scripted crash")
        if config.sleep_s:
            await asyncio.sleep(config.sleep_s)
        return Complete(output=config.output, port=config.port)


class EchoConfig(BaseModel):
    pass


class EchoNode(NodeType):
    """Completes with the trigger payload and every Step's output so far, for data-flow tests."""

    type: ClassVar[str] = "test.echo"
    version: ClassVar[int] = 1
    Config = EchoConfig
    ports: ClassVar[tuple[str, ...]] = ("main",)

    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        return Complete(output={"trigger": ctx.trigger, "steps": dict(ctx.steps)})


class LoggerConfig(BaseModel):
    # How many lines to log, and how many filler characters follow each line's number.
    lines: int = 3
    line_size: int = 0


class LoggerNode(NodeType):
    """Logs `lines` lines through ctx.log, for the log limits and the log events tests."""

    type: ClassVar[str] = "test.logger"
    version: ClassVar[int] = 1
    Config = LoggerConfig
    ports: ClassVar[tuple[str, ...]] = ("main",)

    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        assert isinstance(config, LoggerConfig)
        for number in range(config.lines):
            ctx.log(f"line {number} " + "x" * config.line_size)
        return Complete(output={"lines": config.lines})


class RateLimitedConfig(BaseModel):
    # The outbound bucket this Step draws on, within the Workspace.
    bucket: str = "shared"


class RateLimitedNode(NodeType):
    """Completes, drawing one token from its outbound bucket first. Its bucket holds 2 tokens and
    refills at 1 per second, so a test can drain it and move time to refill it (ticket 38)."""

    type: ClassVar[str] = "test.rate_limited"
    version: ClassVar[int] = 1
    Config = RateLimitedConfig
    ports: ClassVar[tuple[str, ...]] = ("main",)
    rate_limit: ClassVar[tuple[int, float] | None] = (2, 2.0)

    @classmethod
    def rate_limit_key(cls, config: BaseModel) -> str | None:
        assert isinstance(config, RateLimitedConfig)
        return f"test:{config.bucket}"

    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        assert isinstance(config, RateLimitedConfig)
        return Complete(output={"bucket": config.bucket})


class HookConfig(BaseModel):
    pass


class HookNode(NodeType):
    """Runs `HookNode.hook` in place of its executor, so a lease test can act while the Step is
    running (advance the clock, let another worker recover the lease) and return its own result.
    With no hook installed it completes. Tests reset `hook` to None when they finish (ticket 24)."""

    type: ClassVar[str] = "test.hook"
    version: ClassVar[int] = 1
    Config = HookConfig
    ports: ClassVar[tuple[str, ...]] = ("main",)
    hook: ClassVar[Callable[[StepContext], Awaitable[NodeResult]] | None] = None

    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        hook = HookNode.hook
        if hook is None:
            return Complete(output={"hook": False})
        return await hook(ctx)
