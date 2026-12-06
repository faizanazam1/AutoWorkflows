"""The Node type catalog the visual editor draws from (spec: "Node types").

Each registered Node type is listed with the ports its handles are drawn from, the fields that
hold raw JSONata Expressions (so the editor can rename Step references in them), and the JSON
Schema of its config. Any signed-in caller can read it; the catalog is the same for every
Workspace.
"""

from typing import Any, cast

from fastapi import APIRouter, Request
from pydantic import BaseModel

from autoworkflows.api.context import RequestContextDep
from autoworkflows.nodes.registry import NodeRegistry

router = APIRouter(tags=["workflows"])


class NodeTypeOut(BaseModel):
    type: str
    type_version: int
    ports: list[str]
    expression_fields: list[str]
    config_schema: dict[str, Any]


@router.get("/node-types", response_model=list[NodeTypeOut])
async def list_node_types(request: Request, _ctx: RequestContextDep) -> list[NodeTypeOut]:
    registry: NodeRegistry = request.app.state.node_registry
    return [
        NodeTypeOut(
            type=node_cls.type,
            type_version=node_cls.version,
            ports=list(node_cls.ports),
            expression_fields=list(node_cls.expression_fields),
            config_schema=cast("dict[str, Any]", node_cls.Config.model_json_schema()),
        )
        for node_cls in registry.types()
    ]
