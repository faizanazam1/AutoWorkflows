"""Graph JSON model (spec: "Graph model, Edge states and trigger rules").

These models describe the shape of a Draft as stored and submitted. Shape errors come from
pydantic; semantic rules run in validation.py. Unknown fields are rejected so that typos
(`form` for `from`) surface as errors instead of being dropped silently.
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

TriggerRule = Literal["none_failed_min_one_success", "all_success", "all_done", "one_success"]
DEFAULT_TRIGGER_RULE: TriggerRule = "none_failed_min_one_success"

# The implicit port every Node has. Always a valid Edge port.
ERROR_PORT = "error"


class RetrySpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_attempts: int = Field(ge=1, le=10)
    base_delay_s: float = Field(gt=0)
    max_delay_s: float = Field(gt=0)


class NodeSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    type: str
    type_version: int
    name: str = ""
    config: dict[str, Any] = Field(default_factory=dict)
    retry: RetrySpec | None = None
    timeout_s: int | None = Field(default=None, ge=1, le=300)
    trigger_rule: TriggerRule = DEFAULT_TRIGGER_RULE
    ui: dict[str, Any] | None = None


class EdgeSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    from_: str = Field(alias="from")
    port: str
    to: str


class Graph(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1]
    nodes: list[NodeSpec]
    edges: list[EdgeSpec]
