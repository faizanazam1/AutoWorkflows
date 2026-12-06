"""Workflows (tenant table): name, Draft graph JSON, and per-Workflow settings.

The active_version_id column is a plain uuid here. Its foreign key to the versions table is
added by the ticket that introduces Versions.

Revision ID: 0006_workflows
Revises: 0005_auth
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from autoworkflows.migrations.helpers import enable_tenant_rls

revision: str = "0006_workflows"
down_revision: str | None = "0005_auth"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_NOW = sa.text("app_now()")


def upgrade() -> None:
    op.create_table(
        "workflows",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "name",
            sa.Text(),
            sa.CheckConstraint("char_length(name) BETWEEN 1 AND 100", name="workflows_name_check"),
            nullable=False,
        ),
        sa.Column("draft", postgresql.JSONB(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("archived_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("active_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "max_concurrent_runs",
            sa.Integer(),
            sa.CheckConstraint(
                "max_concurrent_runs > 0", name="workflows_max_concurrent_runs_check"
            ),
            nullable=True,
        ),
        sa.Column(
            "on_limit",
            sa.Text(),
            sa.CheckConstraint("on_limit IN ('queue', 'drop')", name="workflows_on_limit_check"),
            nullable=False,
            server_default=sa.text("'queue'"),
        ),
        sa.Column(
            "run_timeout_s",
            sa.Integer(),
            sa.CheckConstraint(
                "run_timeout_s BETWEEN 1 AND 604800", name="workflows_run_timeout_s_check"
            ),
            nullable=False,
            server_default=sa.text("86400"),
        ),
        sa.Column("output_expression", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=APP_NOW,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=APP_NOW,
        ),
        sa.UniqueConstraint("workspace_id", "id", name="workflows_workspace_id_id_key"),
    )
    enable_tenant_rls("workflows")


def downgrade() -> None:
    op.drop_table("workflows")
