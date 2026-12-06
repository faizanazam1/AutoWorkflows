"""Workflow Versions (tenant table, immutable) and the active-version foreign key.

A Version is a snapshot of a Workflow's Draft taken at Publish. A BEFORE UPDATE trigger rejects
every UPDATE, so a stored Version can never change. DELETE stays allowed: it happens only by
cascade when the Workflow or its Workspace is deleted.

Revision ID: 0009_workflow_versions
Revises: 0008_api_keys
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from autoworkflows.migrations.helpers import enable_tenant_rls

revision: str = "0009_workflow_versions"
down_revision: str | None = "0008_api_keys"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_NOW = sa.text("app_now()")


def upgrade() -> None:
    op.create_table(
        "workflow_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("workflow_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column(
            "kind",
            sa.Text(),
            sa.CheckConstraint(
                "kind IN ('published', 'test')", name="workflow_versions_kind_check"
            ),
            nullable=False,
        ),
        sa.Column("graph", postgresql.JSONB(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("output_expression", sa.Text(), nullable=True),
        sa.Column(
            "body_versions",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=APP_NOW,
        ),
        sa.UniqueConstraint("workspace_id", "id", name="workflow_versions_workspace_id_id_key"),
        sa.UniqueConstraint(
            "workflow_id", "kind", "version_no", name="workflow_versions_workflow_kind_no_key"
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "workflow_id"],
            ["workflows.workspace_id", "workflows.id"],
            name="workflow_versions_workflow_fkey",
            ondelete="CASCADE",
        ),
    )
    enable_tenant_rls("workflow_versions")

    op.execute(
        """
        CREATE FUNCTION reject_workflow_version_update() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION 'workflow versions are immutable';
        END;
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER workflow_versions_immutable "
        "BEFORE UPDATE ON workflow_versions "
        "FOR EACH ROW EXECUTE FUNCTION reject_workflow_version_update()"
    )

    # Deferred so that a Workflow and its Version can be written in one transaction in either
    # order. The column is nullable, and a null active_version_id skips the check (MATCH SIMPLE).
    op.create_foreign_key(
        "workflows_active_version_fkey",
        "workflows",
        "workflow_versions",
        ["workspace_id", "active_version_id"],
        ["workspace_id", "id"],
        deferrable=True,
        initially="DEFERRED",
    )


def downgrade() -> None:
    op.drop_constraint("workflows_active_version_fkey", "workflows", type_="foreignkey")
    op.execute("DROP TRIGGER IF EXISTS workflow_versions_immutable ON workflow_versions")
    op.execute("DROP FUNCTION IF EXISTS reject_workflow_version_update()")
    op.drop_table("workflow_versions")
