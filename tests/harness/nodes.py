"""Test-only Node types. Registered in a fresh registry by the `node_registry` fixture.

ScriptedNode is a placeholder for the API tests: it validates like a real Node type, so
save-time validation can be exercised. Execution arrives with ticket 13, which extends this.
"""

from typing import Any, ClassVar, Literal

from pydantic import BaseModel

from autoworkflows.nodes.sdk import NodeType, StepContext


class ScriptedConfig(BaseModel):
    outcome: Literal["succeed", "fail"] = "succeed"
    output: Any = None


class ScriptedNode(NodeType):
    type: ClassVar[str] = "test.scripted"
    version: ClassVar[int] = 1
    # No annotation here: inside a class body the name `type` above shadows the builtin.
    Config = ScriptedConfig
    ports: ClassVar[tuple[str, ...]] = ("main", "alt")

    async def execute(self, ctx: StepContext, config: Any) -> Any:
        # TODO(ticket 13): execution. Not needed by the validation API tests.
        raise NotImplementedError
