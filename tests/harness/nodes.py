"""Test-only Node types. Registered in a fresh registry by the `node_registry` fixture.

ScriptedNode completes or fails on the outcome its config names, so a test chooses what each
Step does. EchoNode completes with what it was given, so a test can read the data flow.
"""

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
