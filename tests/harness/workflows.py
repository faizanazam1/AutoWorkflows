"""Helpers that build Workflows through the HTTP API, so tests never write rows directly."""

from typing import Any

from httpx import AsyncClient

API = "/api/v1/workflows"


def node(key: str, node_type: str = "test.scripted", **config: Any) -> dict[str, Any]:
    return {"key": key, "type": node_type, "type_version": 1, "config": config}


def edge(edge_id: str, source: str, to: str, port: str = "main") -> dict[str, Any]:
    return {"id": edge_id, "from": source, "port": port, "to": to}


def graph(nodes: list[dict[str, Any]], edges: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"schema_version": 1, "nodes": nodes, "edges": edges or []}


async def publish_workflow(client: AsyncClient, draft: dict[str, Any], name: str = "Tracer") -> str:
    """Create a Workflow with this Draft, publish it, and return its id."""
    created = await client.post(API, json={"name": name, "draft": draft})
    assert created.status_code == 201, created.text
    workflow_id: str = created.json()["id"]
    published = await client.post(f"{API}/{workflow_id}/publish")
    assert published.status_code == 201, published.text
    return workflow_id
