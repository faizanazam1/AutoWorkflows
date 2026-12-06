"""Outbound rate-limit buckets (ticket 38, spec "Outbound integrations and protection").

`rate_limit_buckets` holds one token bucket per (Workspace, bucket key). The bucket key is a Node
type's rate_limit_key (for example http:<host>) or webhook:<trigger id>. The refill is computed in
SQL from updated_at, the time of the last grant (infra/rate_limits.py).

Revision ID: 0018_rate_limits
Revises: 0017_error_workflow
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from autoworkflows.migrations.helpers import enable_tenant_rls

revision: str = "0018_rate_limits"
down_revision: str | None = "0017_error_workflow"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "rate_limit_buckets",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("bucket_key", sa.Text(), nullable=False),
        sa.Column("tokens", sa.Float(), nullable=False),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("app_now()"),
        ),
        sa.CheckConstraint("tokens >= 0", name="rate_limit_buckets_tokens_check"),
        sa.UniqueConstraint("workspace_id", "bucket_key", name="rate_limit_buckets_key"),
        sa.UniqueConstraint("workspace_id", "id", name="rate_limit_buckets_workspace_id_id_key"),
    )
    enable_tenant_rls("rate_limit_buckets")


def downgrade() -> None:
    op.drop_table("rate_limit_buckets")
