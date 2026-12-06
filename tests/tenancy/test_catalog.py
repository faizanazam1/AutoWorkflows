"""Catalog guard: fails the build if a tenant table is missing an isolation property."""

from sqlalchemy import text

from tests.harness.database import TestDatabase
from tests.tenancy.catalog import check_tenant_catalog, tenant_table_names


async def test_every_non_allowlisted_table_is_a_complete_tenant_table(db: TestDatabase) -> None:
    async with db.owner_engine.connect() as conn:
        problems = await check_tenant_catalog(conn)
        tables = await tenant_table_names(conn)
    assert "memberships" in tables, "the guard must be checking at least memberships"
    assert not problems, "tenant catalog problems:\n" + "\n".join(problems)


async def test_workspaces_root_has_forced_rls_and_a_policy(db: TestDatabase) -> None:
    async with db.owner_engine.connect() as conn:
        result = await conn.execute(
            text(
                """
                SELECT c.relrowsecurity, c.relforcerowsecurity,
                       (SELECT count(*) FROM pg_policies p
                         WHERE p.schemaname = 'public' AND p.tablename = 'workspaces') AS policies
                FROM pg_class c
                WHERE c.oid = 'public.workspaces'::regclass
                """
            )
        )
        rls, forced, policies = result.one()
    assert rls, "workspaces: row level security is not enabled"
    assert forced, "workspaces: row level security is not forced"
    assert policies >= 1, "workspaces: no RLS policy"


async def test_scratch_single_column_tenant_fk_is_flagged(db: TestDatabase) -> None:
    """The checker rejects a single-column FK between tenant tables and accepts a composite one."""
    statements = [
        """
        CREATE TABLE scratch_parent (
          workspace_id uuid NOT NULL,
          id uuid NOT NULL,
          UNIQUE (id),
          UNIQUE (workspace_id, id)
        )
        """,
        """
        CREATE TABLE scratch_bad_child (
          workspace_id uuid NOT NULL,
          id uuid NOT NULL,
          parent_id uuid NOT NULL REFERENCES scratch_parent (id),
          UNIQUE (workspace_id, id)
        )
        """,
        """
        CREATE TABLE scratch_good_child (
          workspace_id uuid NOT NULL,
          id uuid NOT NULL,
          parent_id uuid NOT NULL,
          FOREIGN KEY (workspace_id, parent_id) REFERENCES scratch_parent (workspace_id, id),
          UNIQUE (workspace_id, id)
        )
        """,
    ]
    async with db.owner_engine.begin() as conn:
        for statement in statements:
            await conn.execute(text(statement))
    async with db.owner_engine.connect() as conn:
        problems = await check_tenant_catalog(conn)

    bad = [p for p in problems if "scratch_bad_child" in p and "foreign key" in p]
    good = [p for p in problems if "scratch_good_child" in p and "foreign key" in p]
    assert bad, "a single-column FK between tenant tables was not flagged"
    assert not good, f"a composite FK was wrongly flagged: {good}"
