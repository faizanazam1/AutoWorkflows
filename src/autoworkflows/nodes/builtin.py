"""The Node types every deployment ships with. `nodes.registry.default_registry` registers them."""

from typing import Final

from autoworkflows.nodes.ai import AiNode
from autoworkflows.nodes.approval import ApprovalNode
from autoworkflows.nodes.condition import ConditionNode
from autoworkflows.nodes.delay import DelayNode
from autoworkflows.nodes.discord import DiscordNode
from autoworkflows.nodes.email import EmailNode
from autoworkflows.nodes.google_sheets import GoogleSheetsNode
from autoworkflows.nodes.http import HttpNode
from autoworkflows.nodes.loop import LoopNode
from autoworkflows.nodes.sdk import NodeType
from autoworkflows.nodes.slack import SlackNode
from autoworkflows.nodes.subworkflow import SubworkflowNode
from autoworkflows.nodes.telegram import TelegramNode
from autoworkflows.nodes.transform import TransformNode
from autoworkflows.nodes.wait import WaitNode

BUILTIN_NODE_TYPES: Final[tuple[type[NodeType], ...]] = (
    TransformNode,
    HttpNode,
    ConditionNode,
    EmailNode,
    DiscordNode,
    GoogleSheetsNode,
    DelayNode,
    WaitNode,
    SubworkflowNode,
    ApprovalNode,
    LoopNode,
    SlackNode,
    TelegramNode,
    AiNode,
)
