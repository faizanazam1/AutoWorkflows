"""Sub-workflow Node: run a Body Workflow once as a Child Run (ticket 51, ADR-0009, spec
"Body Workflows").

The first call suspends with one child, `{item, index, input}`. The engine creates the Child Run
on the Body Workflow's version pinned at publish, and the Step waits. When the child finishes,
the Step resumes with `children_done`: a succeeded child's Workflow output becomes this Step's
output, and a failed or cancelled child fails the Step as `child_failed`.

The Loop Node (ticket 52) spawns many children through the same mechanism.
"""

import uuid
from typing import Any, ClassVar

from pydantic import BaseModel

from autoworkflows.nodes.sdk import (
    Complete,
    Fail,
    NodeResult,
    NodeType,
    RetryPolicy,
    StepContext,
    Suspend,
    body_workflow_field,
)


class SubworkflowConfig(BaseModel):
    # The Body Workflow in this Workspace. Publish pins its active version.
    workflow_id: uuid.UUID = body_workflow_field()
    # What the child receives as its `trigger.input`. Templates resolve as in any Node.
    input: Any = None


class SubworkflowNode(NodeType):
    type: ClassVar[str] = "subworkflow"
    version: ClassVar[int] = 1
    Config = SubworkflowConfig
    ports: ClassVar[tuple[str, ...]] = ("main",)
    # The id is a literal: a Template could otherwise pick a Body Workflow from the trigger payload.
    literal_fields: ClassVar[tuple[str, ...]] = ("/workflow_id",)
    body_workflow_fields: ClassVar[tuple[str, ...]] = ("/workflow_id",)
    # A child's failure is final: the child already retried its own Steps.
    default_retry: ClassVar[RetryPolicy] = RetryPolicy(max_attempts=1)

    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        assert isinstance(config, SubworkflowConfig)
        if ctx.resume is None:
            return Suspend(
                spawn_children=[{"item": None, "index": 0, "input": config.input}],
            )
        results = (ctx.resume.get("payload") or {}).get("results") or []
        if len(results) != 1:
            return Fail("child_failed", f"expected one child result, got {len(results)}")
        result = results[0]
        if result.get("ok"):
            return Complete(output=result.get("output"))
        error = result.get("error") or {}
        return Fail(
            "child_failed",
            f"the child Run ended as {error.get('error_class', 'failed')}: "
            f"{error.get('message', 'no detail')}",
        )
