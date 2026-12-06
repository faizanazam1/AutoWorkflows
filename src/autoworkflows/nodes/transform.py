"""Transform Node: reshape data with a JSONata Expression (spec: "Node types", "Expressions and
Templates").

The Expression is evaluated over {trigger, steps}, and its result is the Step's output. The
Expression is a raw field (expression_fields), so the engine does not resolve {{ }} in it.
"""

from typing import ClassVar

from pydantic import BaseModel

from autoworkflows.nodes.sdk import (
    Complete,
    NodeResult,
    NodeType,
    RetryPolicy,
    StepContext,
    expression_field,
)


class TransformConfig(BaseModel):
    expression: str = expression_field(min_length=1)


class TransformNode(NodeType):
    type: ClassVar[str] = "transform"
    version: ClassVar[int] = 1
    Config = TransformConfig
    ports: ClassVar[tuple[str, ...]] = ("main",)
    expression_fields: ClassVar[tuple[str, ...]] = ("/expression",)
    # A Transform is pure computation, so retrying it cannot help.
    default_retry: ClassVar[RetryPolicy] = RetryPolicy(max_attempts=1)

    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        assert isinstance(config, TransformConfig)
        return Complete(output=await ctx.evaluate(config.expression))
