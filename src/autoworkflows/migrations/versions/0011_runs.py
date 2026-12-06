"""Runs, Steps and Step Attempts: the engine's queue and its history (engine-design.md "Tables").

step_runs is the queue (ADR-0001). runs carries the pending_steps counter that finalizes a Run
(ADR-0002). All three are tenant tables. Columns that later tickets use (lineage, replay, rerun,
parent, item_index, depth, deferrals, state, reused_from_step_id, handled) are created now so
that those tickets do not need to migrate the same tables again.

Revision ID: 0011_runs
Revises: 0010_guests
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from autoworkflows.migrations.helpers import enable_tenant_rls

revision: str = "0011_runs"
down_revision: str | None = "0010_guests"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_NOW = sa.text("app_now()")

RUN_STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")
RUN_TRIGGER_KINDS = (
    "manual",
    "webhook",
    "cron",
    "poll",
    "error_workflow",
    "child",
    "test",
    "replay",
    "rerun",
)
STEP_STATUSES = (
    "pending",
    "queued",
    "running",
    "waiting",
    "succeeded",
    "failed",
    "skipped",
    "upstream_failed",
    "cancelled",
)
ATTEMPT_OUTCOMES = (
    "succeeded",
    "failed",
    "retry_scheduled",
    "lease_expired",
    "suspended",
    "cancelled",
    "timeout",
)


def _in_list(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("workflow_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workflow_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "status",
            sa.Text(),
            sa.CheckConstraint(_in_list("status", RUN_STATUSES), name="runs_status_check"),
            nullable=False,
        ),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column(
            "trigger_kind",
            sa.Text(),
            sa.CheckConstraint(
                _in_list("trigger_kind", RUN_TRIGGER_KINDS), name="runs_trigger_kind_check"
            ),
            nullable=False,
        ),
        sa.Column("trigger_payload", postgresql.JSONB(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.Column("lineage_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("replay_of_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("rerun_of_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("parent_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        # FK to step_runs is added after that table exists (see below).
        sa.Column("parent_step_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("item_index", sa.Integer(), nullable=True),
        sa.Column("depth", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "pending_steps",
            sa.Integer(),
            sa.CheckConstraint("pending_steps >= 0", name="runs_pending_steps_check"),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "unhandled_failures",
            sa.Integer(),
            sa.CheckConstraint("unhandled_failures >= 0", name="runs_unhandled_failures_check"),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("deadline_at", postgresql.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("output", postgresql.JSONB(), nullable=True),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=APP_NOW,
        ),
        sa.Column("started_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("finished_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.UniqueConstraint("workspace_id", "id", name="runs_workspace_id_id_key"),
        sa.UniqueConstraint("workflow_id", "idempotency_key", name="runs_workflow_idempotency_key"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "workflow_id"],
            ["workflows.workspace_id", "workflows.id"],
            name="runs_workflow_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "workflow_version_id"],
            ["workflow_versions.workspace_id", "workflow_versions.id"],
            name="runs_workflow_version_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "replay_of_run_id"],
            ["runs.workspace_id", "runs.id"],
            name="runs_replay_of_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "rerun_of_run_id"],
            ["runs.workspace_id", "runs.id"],
            name="runs_rerun_of_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "parent_run_id"],
            ["runs.workspace_id", "runs.id"],
            name="runs_parent_run_fkey",
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "runs_workspace_id_id_idx",
        "runs",
        ["workspace_id", sa.text("id DESC")],
    )
    op.create_index("runs_workflow_id_status_idx", "runs", ["workflow_id", "status"])
    enable_tenant_rls("runs")

    op.create_table(
        "step_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("node_key", sa.Text(), nullable=False),
        sa.Column("node_type", sa.Text(), nullable=False),
        sa.Column("type_version", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Text(),
            sa.CheckConstraint(_in_list("status", STEP_STATUSES), name="step_runs_status_check"),
            nullable=False,
        ),
        sa.Column(
            "pending_deps",
            sa.Integer(),
            sa.CheckConstraint("pending_deps >= 0", name="step_runs_pending_deps_check"),
            nullable=False,
        ),
        sa.Column(
            "edge_states",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("deferrals", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("available_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("lease_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("lease_expires_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("claimed_by", sa.Text(), nullable=True),
        sa.Column("input", postgresql.JSONB(), nullable=True),
        sa.Column("output", postgresql.JSONB(), nullable=True),
        sa.Column("error", postgresql.JSONB(), nullable=True),
        sa.Column("emitted_port", sa.Text(), nullable=True),
        sa.Column("handled", sa.Boolean(), nullable=True),
        sa.Column("state", postgresql.JSONB(), nullable=True),
        sa.Column("reused_from_step_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=APP_NOW,
        ),
        sa.Column("started_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("finished_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=APP_NOW,
        ),
        sa.UniqueConstraint("workspace_id", "id", name="step_runs_workspace_id_id_key"),
        sa.UniqueConstraint("run_id", "node_key", name="step_runs_run_node_key_key"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "run_id"],
            ["runs.workspace_id", "runs.id"],
            name="step_runs_run_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "reused_from_step_id"],
            ["step_runs.workspace_id", "step_runs.id"],
            name="step_runs_reused_from_fkey",
        ),
    )
    op.create_index(
        "step_runs_available_at_idx",
        "step_runs",
        ["available_at"],
        postgresql_where=sa.text("status IN ('queued', 'waiting')"),
    )
    op.create_index(
        "step_runs_lease_expires_at_idx",
        "step_runs",
        ["lease_expires_at"],
        postgresql_where=sa.text("status = 'running'"),
    )
    enable_tenant_rls("step_runs")

    op.create_foreign_key(
        "runs_parent_step_fkey",
        "runs",
        "step_runs",
        ["workspace_id", "parent_step_id"],
        ["workspace_id", "id"],
        ondelete="CASCADE",
    )

    op.create_table(
        "step_attempts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("step_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column(
            "started_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=APP_NOW,
        ),
        sa.Column("finished_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "outcome",
            sa.Text(),
            sa.CheckConstraint(
                _in_list("outcome", ATTEMPT_OUTCOMES), name="step_attempts_outcome_check"
            ),
            nullable=True,
        ),
        sa.Column("error_class", sa.Text(), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.UniqueConstraint("workspace_id", "id", name="step_attempts_workspace_id_id_key"),
        sa.UniqueConstraint("step_id", "attempt_no", name="step_attempts_step_attempt_no_key"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "step_id"],
            ["step_runs.workspace_id", "step_runs.id"],
            name="step_attempts_step_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "run_id"],
            ["runs.workspace_id", "runs.id"],
            name="step_attempts_run_fkey",
            ondelete="CASCADE",
        ),
    )
    enable_tenant_rls("step_attempts")


def downgrade() -> None:
    op.drop_table("step_attempts")
    op.drop_constraint("runs_parent_step_fkey", "runs", type_="foreignkey")
    op.drop_index("step_runs_lease_expires_at_idx", table_name="step_runs")
    op.drop_index("step_runs_available_at_idx", table_name="step_runs")
    op.drop_table("step_runs")
    op.drop_index("runs_workflow_id_status_idx", table_name="runs")
    op.drop_index("runs_workspace_id_id_idx", table_name="runs")
    op.drop_table("runs")
