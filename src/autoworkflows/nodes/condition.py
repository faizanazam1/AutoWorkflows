"""Condition Node: branch on a JSONata Expression (spec: stories 27-28, "Node types").

The Expression is evaluated over {trigger, steps}, wrapped in `$boolean(...)` so that JSONata's own
truthiness rules decide the branch. The editor preview uses the same rules, so the preview and the
engine agree. The Step emits `true` or `false`; the Edges on the branch not taken are Skipped by
the engine. An undefined result (a missing path, say) counts as false.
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


class ConditionConfig(BaseModel):
    expression: str = expression_field(min_length=1)


class ConditionNode(NodeType):
    type: ClassVar[str] = "condition"
    version: ClassVar[int] = 1
    Config = ConditionConfig
    ports: ClassVar[tuple[str, ...]] = ("true", "false")
    expression_fields: ClassVar[tuple[str, ...]] = ("/expression",)
    # Evaluating an Expression is pure computation, so retrying it cannot help.
    default_retry: ClassVar[RetryPolicy] = RetryPolicy(max_attempts=1)

    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        assert isinstance(config, ConditionConfig)
        value = await ctx.evaluate(f"$boolean(({config.expression}))")
        if value is True:
            return Complete(output={"result": True}, port="true")
        return Complete(output={"result": False}, port="false")
