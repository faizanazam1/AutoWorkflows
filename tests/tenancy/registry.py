"""Tenancy registry: which tables are not tenant tables, and how to make a tenant row.

Every new tenant table must add a factory here. The catalog guard fails the build otherwise.
Factories run on the owner connection (which bypasses RLS) so they can set up any Workspace.
"""

import uuid
from collections.abc import Awaitable, Callable

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import audit_log, memberships, users, workflows, workspaces

# Tables in schema public that are deliberately not tenant tables, each with its reason.
TENANT_TABLE_ALLOWLIST: dict[str, str] = {
    "alembic_version": "migration bookkeeping, not application data",
    "users": "global identity table: a user can belong to many Workspaces",
    "workspaces": "tenant root: its RLS policy is on id, checked by a dedicated test",
    "sessions": "global login sessions: a token hash and the Workspace the session acts in",
    "email_tokens": "global single-use email links: hold only a token hash, no tenant data",
}

RowFactory = Callable[[AsyncConnection, uuid.UUID], Awaitable[None]]


async def ensure_workspace(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    """Insert the workspace row if it is missing. Parent row for every tenant factory."""
    exists = await conn.execute(select(workspaces.c.id).where(workspaces.c.id == workspace_id))
    if exists.first() is None:
        await conn.execute(insert(workspaces).values(id=workspace_id, name=f"ws-{workspace_id}"))


async def _membership_row(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    await ensure_workspace(conn, workspace_id)
    user_id = new_id()
    await conn.execute(insert(users).values(id=user_id, email=f"user-{user_id}@example.test"))
    await conn.execute(
        insert(memberships).values(
            id=new_id(),
            workspace_id=workspace_id,
            user_id=user_id,
            role="owner",
        )
    )


async def _audit_log_row(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    await ensure_workspace(conn, workspace_id)
    await conn.execute(
        insert(audit_log).values(
            id=new_id(),
            workspace_id=workspace_id,
            action="workspace.settings_changed",
            target_type="workspace",
            target_id=str(workspace_id),
            diff={},
        )
    )


async def _workflow_row(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    await ensure_workspace(conn, workspace_id)
    await conn.execute(
        insert(workflows).values(
            id=new_id(),
            workspace_id=workspace_id,
            name="Test workflow",
            draft={"schema_version": 1, "nodes": [], "edges": []},
        )
    )


TENANT_ROW_FACTORIES: dict[str, RowFactory] = {
    "memberships": _membership_row,
    "audit_log": _audit_log_row,
    "workflows": _workflow_row,
}
