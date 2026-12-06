"""In-code registry of Node types, and the adapter that lets domain validation use it.

`default_registry` holds the built-in Node types (nodes.builtin). Tests build their own
NodeRegistry and pass it to create_app.
"""

from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from autoworkflows.nodes.builtin import BUILTIN_NODE_TYPES
from autoworkflows.nodes.sdk import NodeType


class NodeRegistry:
    def __init__(self) -> None:
        self._types: dict[tuple[str, int], type[NodeType]] = {}

    def register(self, node_cls: type[NodeType]) -> None:
        key = (node_cls.type, node_cls.version)
        if key in self._types:
            raise ValueError(f"node type {key[0]!r} version {key[1]} is already registered")
        self._types[key] = node_cls

    def get(self, type: str, version: int) -> type[NodeType] | None:
        return self._types.get((type, version))

    def types(self) -> list[type[NodeType]]:
        """All registered Node classes, ordered by (type, version)."""
        return [self._types[key] for key in sorted(self._types)]


default_registry = NodeRegistry()
for _node_cls in BUILTIN_NODE_TYPES:
    default_registry.register(_node_cls)


class _NodeTypeInfo:
    """Domain view of one registered Node type: ports, expression fields, config validation."""

    def __init__(self, node_cls: type[NodeType]) -> None:
        self._node_cls = node_cls

    @property
    def ports(self) -> tuple[str, ...]:
        return self._node_cls.ports

    @property
    def expression_fields(self) -> tuple[str, ...]:
        return self._node_cls.expression_fields

    @property
    def body_workflow_fields(self) -> tuple[str, ...]:
        return self._node_cls.body_workflow_fields

    @property
    def local_expression_roots(self) -> Mapping[str, str]:
        return self._node_cls.local_expression_roots

    def validate_config(self, config: dict[str, Any]) -> list[tuple[str, str, str]]:
        try:
            self._node_cls.Config.model_validate(config)
        except ValidationError as exc:
            return [
                (_pointer(err["loc"]), str(err["type"]), str(err["msg"])) for err in exc.errors()
            ]
        return []


def _pointer(loc: Any) -> str:
    """JSON pointer relative to the config object: "" for the root, "/a/0/b" otherwise."""
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in loc)


class RegistryCatalog:
    """Adapts a NodeRegistry to the domain NodeCatalog protocol."""

    def __init__(self, registry: NodeRegistry) -> None:
        self._registry = registry

    def lookup(self, type: str, version: int) -> _NodeTypeInfo | None:
        node_cls = self._registry.get(type, version)
        return None if node_cls is None else _NodeTypeInfo(node_cls)
