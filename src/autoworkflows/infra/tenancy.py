"""Transactions that set the tenant for Row-Level Security (ADR-0005).

tenant_transaction sets app.workspace_id with set_config(..., true), so the value is local to
the transaction and safe behind a pooler. With no setting, every tenant policy matches no
row (fail closed). global_transaction opens a transaction with no tenant set, for global
tables.

Locally the app has exactly one Workspace, the hidden local one (LOCAL_WORKSPACE_ID). On the
hosted preview with Cloudflare Access, each signed-in email has its own (ensure_email_workspace,
ADR-0017). Row-level security and the two database roles stay, so a bug that forgets the tenant
still fails closed.
"""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from autoworkflows.infra.schema import workspaces

# The id of the one Workspace. A constant, so every process and every restart agrees on it.
LOCAL_WORKSPACE_ID = uuid.UUID("00000000-0000-7000-8000-00000000a0a0")
LOCAL_WORKSPACE_NAME = "Local"
# The namespace of the ids of per-email Workspaces (workspace_id_for_email). Never change it: every
# existing person's Workspace id is derived from it.
EMAIL_WORKSPACE_NAMESPACE = uuid.UUID("0b8f3c52-6a8e-4c43-9d0e-5f2d7a1e9c41")
# workspaces_name_length_check (migration 0004).
WORKSPACE_NAME_MAX = 100


class WorkspaceOwnerConflict(Exception):
    """Another Workspace already has this owner email under a different id."""


@asynccontextmanager
async def tenant_transaction(
    engine: AsyncEngine, workspace_id: uuid.UUID
) -> AsyncIterator[AsyncConnection]:
    async with engine.begin() as conn:
        await conn.execute(
            text("SELECT set_config('app.workspace_id', :workspace_id, true)"),
            {"workspace_id": str(workspace_id)},
        )
        yield conn


@asynccontextmanager
async def global_transaction(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    async with engine.begin() as conn:
        yield conn


async def ensure_local_workspace(engine: AsyncEngine) -> None:
    """Create the local Workspace if this database has none yet. Safe to call concurrently."""
    async with tenant_transaction(engine, LOCAL_WORKSPACE_ID) as conn:
        await conn.execute(
            pg_insert(workspaces)
            .values(id=LOCAL_WORKSPACE_ID, name=LOCAL_WORKSPACE_NAME)
            .on_conflict_do_nothing(index_elements=["id"])
        )


def workspace_id_for_email(email: str) -> uuid.UUID:
    """The id of the Workspace of a signed-in email (lower-cased by the caller).

    Derived from the email, so it is known before the row is read: the API role sees a Workspace
    only once its id is the transaction's tenant, so it could not look the row up by email.
    """
    return uuid.uuid5(EMAIL_WORKSPACE_NAMESPACE, email)


async def ensure_email_workspace(engine: AsyncEngine, email: str) -> uuid.UUID:
    """The Workspace of `email`, created on its first use. Safe to call concurrently: the second
    of two first requests finds the row the first inserted."""
    workspace_id = workspace_id_for_email(email)
    async with tenant_transaction(engine, workspace_id) as conn:
        await conn.execute(
            pg_insert(workspaces)
            .values(id=workspace_id, name=email[:WORKSPACE_NAME_MAX], owner_email=email)
            .on_conflict_do_nothing()
        )
        owner = (
            await conn.execute(
                select(workspaces.c.owner_email).where(workspaces.c.id == workspace_id)
            )
        ).one_or_none()
    if owner is None or owner.owner_email != email:
        raise WorkspaceOwnerConflict(email)
    return workspace_id
