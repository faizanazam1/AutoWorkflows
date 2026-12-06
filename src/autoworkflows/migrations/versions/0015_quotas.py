"""Per-Workspace quota counters (spec "Outbound integrations and protection", ticket 37).

`usage_counters` holds one row per (Workspace, metric, window). Runs and Steps per day are
counted here. The daily window is the UTC day, computed in SQL from app_now() (ADR-0008).
Increments are a single upsert, so a count can never be lost or doubled under concurrency.

Revision ID: 0015_quotas
Revises: 0014_credentials
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from autoworkflows.migrations.helpers import enable_tenant_rls

revision: str = "0015_quotas"
down_revision: str | None = "0014_credentials"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "usage_counters",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("metric", sa.Text(), nullable=False),
        sa.Column(
            "window_start",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
        ),
        sa.Column("count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.CheckConstraint("count >= 0", name="usage_counters_count_check"),
        sa.UniqueConstraint(
            "workspace_id",
            "metric",
            "window_start",
            name="usage_counters_window_key",
        ),
        sa.UniqueConstraint("workspace_id", "id", name="usage_counters_workspace_id_id_key"),
    )
    enable_tenant_rls("usage_counters")


def downgrade() -> None:
    op.drop_table("usage_counters")
