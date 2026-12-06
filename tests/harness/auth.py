"""Test helpers for authenticated callers and Workspace setup."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from sqlalchemy import insert

from autoworkflows.api.context import RequestContext, Role, get_request_context
from autoworkflows.api.problems import ProblemError
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import memberships, users, workspaces
from tests.harness.database import TestDatabase


@dataclass
class CreatedWorkspace:
    id: uuid.UUID
    owner_user_id: uuid.UUID


class WorkspaceFactory:
    def __init__(self, db: TestDatabase) -> None:
        self._db = db

    async def create(self, name: str = "Test Workspace", kind: str = "normal") -> CreatedWorkspace:
        ws_id, user_id = new_id(), new_id()
        async with self._db.owner_engine.begin() as conn:
            await conn.execute(insert(workspaces).values(id=ws_id, name=name, kind=kind))
            await conn.execute(
                insert(users).values(
                    id=user_id, email=f"owner-{user_id}@example.test", password_hash=None
                )
            )
            await conn.execute(
                insert(memberships).values(
                    id=new_id(), workspace_id=ws_id, user_id=user_id, role="owner"
                )
            )
        return CreatedWorkspace(id=ws_id, owner_user_id=user_id)


class AsWorkspace:
    """`await as_workspace(ws.id, "editor")` returns a client acting as that Workspace and role.

    All clients share one app, so the override reads the caller from a per-client header.
    """

    _HEADER = "X-Test-Context"

    def __init__(self, app: FastAPI) -> None:
        self._app = app
        self._contexts: dict[str, RequestContext] = {}
        self._clients: list[AsyncClient] = []

        async def _override(request: Request) -> RequestContext:
            key = request.headers.get(self._HEADER)
            if key is None or key not in self._contexts:
                # Requests without a helper client are unauthenticated, as in production.
                raise ProblemError(401, "unauthenticated", "Authentication required")
            return self._contexts[key]

        app.dependency_overrides[get_request_context] = _override

    async def __call__(
        self,
        workspace_id: uuid.UUID,
        role: Role = "owner",
        user_id: uuid.UUID | None = None,
        api_key_id: uuid.UUID | None = None,
    ) -> AsyncClient:
        key = uuid.uuid4().hex
        self._contexts[key] = RequestContext(
            workspace_id=workspace_id, role=role, user_id=user_id, api_key_id=api_key_id
        )
        client = AsyncClient(
            transport=ASGITransport(app=self._app),
            base_url="http://test",
            headers={"X-Requested-With": "test", self._HEADER: key},
        )
        self._clients.append(client)
        return client

    async def aclose(self) -> None:
        for client in self._clients:
            await client.aclose()
        self._app.dependency_overrides.pop(get_request_context, None)
