"""Node SDK: the declarations every Node type makes (spec: "Node plugin interface").

This module holds declarations only. Execution (the StepContext, Complete/Fail/Suspend
results, retries) comes in ticket 13. Nodes import only the domain, pydantic and the
standard library, so this file must stay free of infra, api and engine imports.
"""

from abc import ABC, abstractmethod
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


class StepContext:
    """Placeholder for the per-Step context passed to execute.

    TODO(ticket 13): replace with the real StepContext (resume, credentials, http, log,
    idempotency_key, side_effect, spawn_children).
    """


class NodeType(ABC):
    """Base class for Node types. Subclasses set the class attributes and implement execute."""

    type: ClassVar[str]
    version: ClassVar[int]
    Config: ClassVar[ConfigModel]
    ports: ClassVar[tuple[PortName, ...]] = ("main",)
    default_retry: ClassVar[RetryPolicy] = RetryPolicy()

    @abstractmethod
    async def execute(self, ctx: StepContext, config: Any) -> Any:
        """TODO(ticket 13): return Complete, Fail or Suspend. Not implemented yet."""
        raise NotImplementedError
