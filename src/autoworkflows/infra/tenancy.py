"""Transactions that set the tenant for Row-Level Security (ADR-0005).

tenant_transaction sets app.workspace_id with set_config(..., true), so the value is local to
the transaction and safe behind a pooler. With no setting, every tenant policy matches no
row (fail closed). global_transaction opens a transaction with no tenant set, for global
tables such as users.
"""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine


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
