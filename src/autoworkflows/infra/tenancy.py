"""Transactions that set the tenant for Row-Level Security (ADR-0005).

tenant_transaction sets app.workspace_id with set_config(..., true), so the value is local to
the transaction and safe behind a pooler. With no setting, every tenant policy matches no
row (fail closed). global_transaction opens a transaction with no tenant set, for global
tables.

The app has exactly one Workspace, the hidden local one (LOCAL_WORKSPACE_ID). Row-level security
and the two database roles stay, so a bug that forgets the tenant still fails closed.
"""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from autoworkflows.infra.schema import workspaces

# The id of the one Workspace. A constant, so every process and every restart agrees on it.
LOCAL_WORKSPACE_ID = uuid.UUID("00000000-0000-7000-8000-00000000a0a0")
LOCAL_WORKSPACE_NAME = "Local"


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
