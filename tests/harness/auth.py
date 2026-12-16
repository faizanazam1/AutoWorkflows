"""Test helpers: Workspaces and clients that act in them.

The app has one local owner in one hidden Workspace. Most tests use the real local Workspace
through `app_client`. Tests that need more than one Workspace (the tenant-isolation tests) create
extra ones here and drive them through a dependency override.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from sqlalchemy import insert

from autoworkflows.api.context import RequestContext, get_request_context
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import workspaces
from tests.harness.database import TestDatabase

# The Host every test client sends. It is on the local allowlist.
TEST_BASE_URL = "http://localhost"


@dataclass
class CreatedWorkspace:
    id: uuid.UUID


class WorkspaceFactory:
    def __init__(self, db: TestDatabase) -> None:
        self._db = db

    async def create(self, name: str = "Test Workspace") -> CreatedWorkspace:
        ws_id = new_id()
        async with self._db.owner_engine.begin() as conn:
            await conn.execute(insert(workspaces).values(id=ws_id, name=name))
        return CreatedWorkspace(id=ws_id)


class AsWorkspace:
    """`await as_workspace(ws.id)` returns a client acting as the local owner of that Workspace.

    All clients share one app, so the override reads the Workspace from a per-client header. A
    request without the header gets the app's own local Workspace, as in production.
    """

    _HEADER = "X-Test-Context"

    def __init__(self, app: FastAPI) -> None:
        self._app = app
        self._contexts: dict[str, RequestContext] = {}
        self._clients: list[AsyncClient] = []
        original = app.dependency_overrides.get(get_request_context, get_request_context)

        async def _override(request: Request) -> RequestContext:
            key = request.headers.get(self._HEADER)
            if key is not None and key in self._contexts:
                return self._contexts[key]
            context: RequestContext = await original(request)
            return context

        app.dependency_overrides[get_request_context] = _override

    async def __call__(self, workspace_id: uuid.UUID, role: str = "owner") -> AsyncClient:
        """`role` is accepted and ignored: there are no roles. It keeps older call sites working."""
        del role
        key = uuid.uuid4().hex
        self._contexts[key] = RequestContext(workspace_id=workspace_id)
        client = AsyncClient(
            transport=ASGITransport(app=self._app),
            base_url=TEST_BASE_URL,
            headers={"X-Requested-With": "test", self._HEADER: key},
        )
        self._clients.append(client)
        return client

    async def aclose(self) -> None:
        for client in self._clients:
            await client.aclose()
        self._app.dependency_overrides.pop(get_request_context, None)
