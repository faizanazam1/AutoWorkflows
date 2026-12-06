"""The Node types every deployment ships with. `nodes.registry.default_registry` registers them."""

from typing import Final

from autoworkflows.nodes.condition import ConditionNode
from autoworkflows.nodes.delay import DelayNode
from autoworkflows.nodes.discord import DiscordNode
from autoworkflows.nodes.email import EmailNode
from autoworkflows.nodes.http import HttpNode
from autoworkflows.nodes.sdk import NodeType
from autoworkflows.nodes.transform import TransformNode

BUILTIN_NODE_TYPES: Final[tuple[type[NodeType], ...]] = (
    TransformNode,
    HttpNode,
    ConditionNode,
    EmailNode,
    DiscordNode,
    DelayNode,
)
