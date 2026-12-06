"""Audit log (tenant table) and workspace name length check.

Revision ID: 0004_audit_log
Revises: 0003_workspaces_memberships
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from autoworkflows.migrations.helpers import enable_tenant_rls

revision: str = "0004_audit_log"
down_revision: str | None = "0003_workspaces_memberships"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_NOW = sa.text("app_now()")


def upgrade() -> None:
    op.create_check_constraint(
        "workspaces_name_length_check",
        "workspaces",
        "char_length(name) BETWEEN 1 AND 100",
    )

    op.create_table(
        "audit_log",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "actor_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        # No FK yet: the api_keys table is introduced later.
        sa.Column("actor_api_key_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("target_type", sa.Text(), nullable=False),
        sa.Column("target_id", sa.Text(), nullable=True),
        sa.Column(
            "diff",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=APP_NOW,
        ),
        sa.UniqueConstraint("workspace_id", "id", name="audit_log_workspace_id_id_key"),
    )
    op.create_index(
        "audit_log_workspace_id_id_idx",
        "audit_log",
        ["workspace_id", sa.text("id DESC")],
    )
    enable_tenant_rls("audit_log")


def downgrade() -> None:
    op.drop_table("audit_log")
    op.drop_constraint("workspaces_name_length_check", "workspaces", type_="check")
