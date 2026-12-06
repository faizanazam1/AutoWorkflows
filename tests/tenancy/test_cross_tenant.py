"""Cross-tenant guard: as Workspace B, every tenant table reads empty while A's rows exist."""

import uuid

import pytest
from sqlalchemy import insert, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import memberships, users, workspaces
from autoworkflows.infra.tenancy import global_transaction, tenant_transaction
from tests.harness.database import TestDatabase
from tests.tenancy.catalog import tenant_table_names
from tests.tenancy.registry import TENANT_ROW_FACTORIES, ensure_workspace


async def _count(conn: AsyncConnection, table: str) -> int:
    result = await conn.execute(text(f'SELECT count(*) FROM "{table}"'))
    return int(result.scalar_one())


async def _visible_workspace_ids(conn: AsyncConnection) -> set[uuid.UUID]:
    result = await conn.execute(select(workspaces.c.id))
    return set(result.scalars().all())


async def test_workspace_a_rows_are_invisible_to_workspace_b(db: TestDatabase) -> None:
    workspace_a = new_id()
    workspace_b = new_id()

    # Setup as the owner, which bypasses RLS: a row for every tenant table under Workspace A.
    async with db.owner_engine.begin() as conn:
        tables = await tenant_table_names(conn)
        await ensure_workspace(conn, workspace_b)
        for table in tables:
            assert table in TENANT_ROW_FACTORIES, f"{table}: no row factory registered"
            await TENANT_ROW_FACTORIES[table](conn, workspace_a)

    assert "memberships" in tables

    # Write as Workspace A through aw_api: writes are allowed inside the tenant.
    async with db.owner_engine.begin() as conn:
        user_id = new_id()
        await conn.execute(insert(users).values(id=user_id, email=f"w-{user_id}@example.test"))
    async with tenant_transaction(db.api_engine, workspace_a) as conn:
        await conn.execute(
            insert(memberships).values(
                id=new_id(), workspace_id=workspace_a, user_id=user_id, role="editor"
            )
        )

    # Sanity: Workspace A sees its own rows in every tenant table.
    async with tenant_transaction(db.api_engine, workspace_a) as conn:
        for table in tables:
            assert await _count(conn, table) > 0, f"{table}: Workspace A cannot see its own rows"
        assert await _visible_workspace_ids(conn) == {workspace_a}

    # Workspace B reads nothing from any tenant table and sees only its own workspace row.
    async with tenant_transaction(db.api_engine, workspace_b) as conn:
        for table in tables:
            assert await _count(conn, table) == 0, f"{table}: Workspace B can read A's rows"
        assert await _visible_workspace_ids(conn) == {workspace_b}


async def test_missing_tenant_setting_reads_nothing(db: TestDatabase) -> None:
    """Fail closed: with app.workspace_id unset, every tenant table and workspaces read 0 rows."""
    workspace_a = new_id()
    async with db.owner_engine.begin() as conn:
        tables = await tenant_table_names(conn)
        for table in tables:
            await TENANT_ROW_FACTORIES[table](conn, workspace_a)

    async with global_transaction(db.api_engine) as conn:
        for table in tables:
            assert await _count(conn, table) == 0, f"{table}: visible with no tenant set"
        assert await _visible_workspace_ids(conn) == set()


async def test_insert_into_another_workspace_is_rejected(db: TestDatabase) -> None:
    """WITH CHECK: Workspace B cannot write a membership row that names Workspace A."""
    workspace_a = new_id()
    workspace_b = new_id()
    async with db.owner_engine.begin() as conn:
        await ensure_workspace(conn, workspace_a)
        await ensure_workspace(conn, workspace_b)
        user_id = new_id()
        await conn.execute(insert(users).values(id=user_id, email=f"x-{user_id}@example.test"))

    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_transaction(db.api_engine, workspace_b) as conn:
            await conn.execute(
                insert(memberships).values(
                    id=new_id(), workspace_id=workspace_a, user_id=user_id, role="viewer"
                )
            )
