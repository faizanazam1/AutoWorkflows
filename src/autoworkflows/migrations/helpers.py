"""RLS helpers for migrations. Every migration that adds a tenant table calls these.

Tenant rules (ADR-0005, spec "Tenancy and isolation"):
- A tenant table has a NOT NULL workspace_id column and UNIQUE (workspace_id, id).
- It has RLS enabled and FORCED, with the tenant_isolation policy below.
- Composite foreign keys: a FK from tenant table X to tenant table Y must be
  (workspace_id, y_id) REFERENCES y (workspace_id, id). The workspace_id must sit in the
  same position on both sides. FKs to the root (workspaces(id)) and to global tables
  (users) are single-column, because those tables are not tenant tables.
- The root table workspaces is enforced on its own id, with enable_root_rls().
"""

from alembic import op

TENANT_POLICY = "tenant_isolation"
ROOT_POLICY = "workspace_isolation"
CURRENT_WORKSPACE = "NULLIF(current_setting('app.workspace_id', true), '')::uuid"


def enable_tenant_rls(table: str) -> None:
    """Enable and force RLS on a tenant table, and add the tenant_isolation policy.

    A missing app.workspace_id makes CURRENT_WORKSPACE NULL, so no row matches (fail closed).
    """
    op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
    op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
    op.execute(
        f'CREATE POLICY {TENANT_POLICY} ON "{table}" '
        f"USING (workspace_id = {CURRENT_WORKSPACE}) "
        f"WITH CHECK (workspace_id = {CURRENT_WORKSPACE})"
    )


def enable_root_rls(table: str) -> None:
    """Enable and force RLS on the root table workspaces, keyed on its own id."""
    op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
    op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
    op.execute(
        f'CREATE POLICY {ROOT_POLICY} ON "{table}" '
        f"USING (id = {CURRENT_WORKSPACE}) "
        f"WITH CHECK (id = {CURRENT_WORKSPACE})"
    )
