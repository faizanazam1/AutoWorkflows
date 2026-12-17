"""Remove the hosted-plan machinery (editor redesign, ticket 02).

The app runs locally only, so what existed to protect a shared free host goes:

- `usage_counters` (per-Workspace daily quotas) and `platform_usage_counters` (the platform email
  budget) are dropped.
- `system_state` (the space guard's cached database size) is dropped.
- Fair scheduling goes: `workspaces.running_steps`, `max_running_steps` and `last_claimed_at`,
  `step_runs.pending_slot_release`, and the two Workspace-leading partial indexes the fair claim
  used. The claim uses the original `step_runs_available_at_idx` and
  `step_runs_lease_expires_at_idx` again.
- The `smtp` Credential kind joins the allowed kinds.

Revision ID: 0037_remove_hosted_limits
Revises: 0035_polling_triggers
Create Date: 2026-12-16

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP

from autoworkflows.migrations.helpers import enable_tenant_rls

revision: str = "0037_remove_hosted_limits"
down_revision: str | None = "0035_polling_triggers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = ("bearer", "header", "basic", "query", "discord_webhook")
NEW_KINDS = (*OLD_KINDS, "smtp")


def _kind_check(kinds: Sequence[str]) -> str:
    return "kind IN (" + ", ".join(f"'{kind}'" for kind in kinds) + ")"


def upgrade() -> None:
    op.drop_table("usage_counters")
    op.drop_table("platform_usage_counters")
    op.drop_table("system_state")

    op.drop_index("step_runs_workspace_lease_expires_at_idx", table_name="step_runs")
    op.drop_index("step_runs_workspace_available_at_idx", table_name="step_runs")
    op.drop_column("step_runs", "pending_slot_release")
    op.drop_constraint("workspaces_max_running_steps_check", "workspaces", type_="check")
    op.drop_constraint("workspaces_running_steps_check", "workspaces", type_="check")
    op.drop_column("workspaces", "last_claimed_at")
    op.drop_column("workspaces", "max_running_steps")
    op.drop_column("workspaces", "running_steps")

    op.drop_constraint("credentials_kind_check", "credentials", type_="check")
    op.create_check_constraint("credentials_kind_check", "credentials", _kind_check(NEW_KINDS))


def downgrade() -> None:
    # An smtp Credential cannot exist under the old constraint, so it goes with the downgrade.
    op.execute("DELETE FROM credentials WHERE kind = 'smtp'")
    op.drop_constraint("credentials_kind_check", "credentials", type_="check")
    op.create_check_constraint("credentials_kind_check", "credentials", _kind_check(OLD_KINDS))

    op.add_column(
        "workspaces",
        sa.Column("running_steps", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "workspaces",
        sa.Column("max_running_steps", sa.Integer(), server_default=sa.text("3"), nullable=False),
    )
    op.add_column(
        "workspaces", sa.Column("last_claimed_at", TIMESTAMP(timezone=True), nullable=True)
    )
    op.create_check_constraint("workspaces_running_steps_check", "workspaces", "running_steps >= 0")
    op.create_check_constraint(
        "workspaces_max_running_steps_check", "workspaces", "max_running_steps >= 1"
    )
    op.add_column(
        "step_runs",
        sa.Column(
            "pending_slot_release", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.create_index(
        "step_runs_workspace_available_at_idx",
        "step_runs",
        ["workspace_id", "available_at"],
        postgresql_where=sa.text("status IN ('queued', 'waiting')"),
    )
    op.create_index(
        "step_runs_workspace_lease_expires_at_idx",
        "step_runs",
        ["workspace_id", "lease_expires_at"],
        postgresql_where=sa.text("status = 'running'"),
    )

    op.create_table(
        "system_state",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("value", JSONB(), nullable=False),
        sa.Column(
            "updated_at",
            TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("app_now()"),
        ),
    )
    op.create_table(
        "platform_usage_counters",
        sa.Column("metric", sa.Text(), nullable=False),
        sa.Column("window_start", TIMESTAMP(timezone=True), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.CheckConstraint("count >= 0", name="platform_usage_counters_count_check"),
        sa.PrimaryKeyConstraint("metric", "window_start", name="platform_usage_counters_pkey"),
    )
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
        sa.Column("window_start", TIMESTAMP(timezone=True), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.CheckConstraint("count >= 0", name="usage_counters_count_check"),
        sa.UniqueConstraint(
            "workspace_id", "metric", "window_start", name="usage_counters_window_key"
        ),
        sa.UniqueConstraint("workspace_id", "id", name="usage_counters_workspace_id_id_key"),
    )
    enable_tenant_rls("usage_counters")
