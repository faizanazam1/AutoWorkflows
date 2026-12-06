"""Side-effect records and the platform email budget (ticket 39).

`side_effects` is a tenant table with one row per (Workspace, key). The key is the Lineage key
(`lineage_id:node_key`), so a retry or a Replay of the same Step finds the row written before the
first send and returns its recorded result instead of sending again.

`platform_usage_counters` is a global table: one row per (metric, UTC day) for the platform-wide
email budget (300/day: 250 for Workflow emails, 50 reserved for account emails). It cannot be a
`usage_counters` row because that table references a Workspace.

Revision ID: 0019_side_effects
Revises: 0018_rate_limits
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from autoworkflows.migrations.helpers import enable_tenant_rls

revision: str = "0019_side_effects"
down_revision: str | None = "0018_rate_limits"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "side_effects",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("result", postgresql.JSONB(), nullable=True),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("app_now()"),
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("app_now()"),
        ),
        sa.CheckConstraint("status IN ('pending', 'done')", name="side_effects_status_check"),
        sa.UniqueConstraint("workspace_id", "key", name="side_effects_workspace_id_key_key"),
        sa.UniqueConstraint("workspace_id", "id", name="side_effects_workspace_id_id_key"),
    )
    enable_tenant_rls("side_effects")

    op.create_table(
        "platform_usage_counters",
        sa.Column("metric", sa.Text(), nullable=False),
        sa.Column("window_start", postgresql.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.CheckConstraint("count >= 0", name="platform_usage_counters_count_check"),
        sa.PrimaryKeyConstraint("metric", "window_start", name="platform_usage_counters_pkey"),
    )


def downgrade() -> None:
    op.drop_table("platform_usage_counters")
    op.drop_table("side_effects")
