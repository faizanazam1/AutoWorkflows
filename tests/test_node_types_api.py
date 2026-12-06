"""GET /api/v1/node-types: the Node catalog the editor draws from (spec: "Node types").

The editor needs each type's ports to draw handles, its expression fields to rename Step
references, and its config JSON Schema for the generated forms (ticket 44).
"""

from httpx import AsyncClient

from tests.harness.auth import AsWorkspace, WorkspaceFactory

API = "/api/v1/node-types"


async def test_lists_every_registered_node_type_with_ports_and_schema(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")

    response = await client.get(API)

    assert response.status_code == 200
    by_type = {(item["type"], item["type_version"]): item for item in response.json()}
    assert ("test.scripted", 1) in by_type
    assert ("condition", 1) in by_type
    assert ("transform", 1) in by_type
    assert ("http", 1) in by_type


async def test_reports_ports_and_expression_fields(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")

    items = {(i["type"], i["type_version"]): i for i in (await client.get(API)).json()}

    assert items[("test.scripted", 1)]["ports"] == ["main", "alt"]
    assert items[("condition", 1)]["ports"] == ["true", "false"]
    assert items[("condition", 1)]["expression_fields"] == ["/expression"]
    assert items[("transform", 1)]["expression_fields"] == ["/expression"]
    assert items[("http", 1)]["expression_fields"] == ["/select"]


async def test_config_schema_is_the_json_schema_of_the_config_model(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")

    items = {(i["type"], i["type_version"]): i for i in (await client.get(API)).json()}

    schema = items[("transform", 1)]["config_schema"]
    assert schema["type"] == "object"
    assert "expression" in schema["properties"]
    assert "expression" in schema["required"]


async def test_requires_a_signed_in_caller(app_client: AsyncClient) -> None:
    response = await app_client.get(API)
    assert response.status_code == 401
