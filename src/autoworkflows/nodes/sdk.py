"""Node SDK: the declarations every Node type makes (spec: "Node plugin interface").

The declarations, the result types an executor returns (Complete, Fail, Suspend) and the
StepContext it receives. Executors never touch the database or the clock: the engine builds the
context and stores the result. Nodes import only the domain, pydantic and the standard library,
so this file must stay free of infra, api and engine imports.
"""

import uuid
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from pydantic import BaseModel

PortName = str

# Alias for the config model class. NodeType has a class variable named `type`, which shadows
# the builtin inside its class body, so the annotation below cannot spell type[...] directly.
ConfigModel = type[BaseModel]

# The implicit port every Node has. Always valid for an Edge; not listed in `ports`.
ERROR_PORT: PortName = "error"


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 4
    base_delay_s: float = 2.0
    max_delay_s: float = 300.0


@dataclass(frozen=True)
class Complete:
    """The Step succeeded and emitted `port`. Its output is stored and feeds downstream Steps."""

    output: Any = None
    port: PortName = "main"


@dataclass(frozen=True)
class Fail:
    """The Step failed. Unhandled unless an error edge routes it (ticket 13 treats all as fatal)."""

    error_class: str
    message: str
    retryable: bool = False


@dataclass(frozen=True)
class Suspend:
    """The Step waits (ticket 48). Not executed by the engine yet."""

    wake_at_s: float | None = None
    resume_token: str | None = None
    spawn_children: Any = None
    state: Any = None


NodeResult = Complete | Fail | Suspend


def _discard_log(message: str) -> None:
    """Run log sink until Run events arrive (ticket 14)."""
    del message


@dataclass(frozen=True)
class StepContext:
    """Everything an executor may read about the Step it runs.

    `steps` maps each Node key of the Run to {"output": ...}. The output is None unless that
    Step has succeeded. `trigger` is the Run's trigger payload. `resume` is None on a first
    execution (resumption arrives with ticket 48).
    """

    run_id: uuid.UUID
    step_id: uuid.UUID
    workspace_id: uuid.UUID
    node_key: str
    attempt: int
    idempotency_key: str
    trigger: Any
    steps: Mapping[str, Mapping[str, Any]]
    resume: dict[str, Any] | None = None
    log: Callable[[str], None] = _discard_log


class NodeType(ABC):
    """Base class for Node types. Subclasses set the class attributes and implement execute."""

    type: ClassVar[str]
    version: ClassVar[int]
    Config: ClassVar[ConfigModel]
    ports: ClassVar[tuple[PortName, ...]] = ("main",)
    # JSON pointers (relative to config) of fields holding a raw JSONata Expression, such as a
    # Transform's "/expression". They are parsed and reference-checked, never scanned for {{ }}.
    expression_fields: ClassVar[tuple[str, ...]] = ()
    default_retry: ClassVar[RetryPolicy] = RetryPolicy()

    @abstractmethod
    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        """Return exactly one of Complete, Fail or Suspend. `config` is a validated Config."""
        raise NotImplementedError
