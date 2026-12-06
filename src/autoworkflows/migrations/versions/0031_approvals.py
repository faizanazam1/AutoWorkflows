"""Approval Node (ticket 50, spec "Durable waits": Approval).

The `approvals` tenant table: one row per Approval Step's suspend. An editor decides it through the
API, and the decision resumes the Step on its `approved` or `rejected` port. A timeout sets
`timed_out`. `step_id` is unique per Workspace, so a Step has one approval. The composite foreign
keys tie the row to its Run, Step and Workflow in the same Workspace (ADR-0005).

Revision ID: 0031_approvals
Revises: 0030_cron_triggers
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from autoworkflows.migrations.helpers import enable_tenant_rls

revision: str = "0031_approvals"
down_revision: str | None = "0030_cron_triggers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "approvals",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("step_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("node_key", sa.Text(), nullable=False),
        sa.Column("workflow_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "decided_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("app_now()"),
        ),
        sa.Column("decided_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'timed_out')",
            name="approvals_status_check",
        ),
        sa.CheckConstraint(
            "comment IS NULL OR char_length(comment) <= 2000",
            name="approvals_comment_check",
        ),
        sa.UniqueConstraint("workspace_id", "id", name="approvals_workspace_id_id_key"),
        sa.UniqueConstraint("workspace_id", "step_id", name="approvals_workspace_id_step_id_key"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "run_id"],
            ["runs.workspace_id", "runs.id"],
            name="approvals_run_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "step_id"],
            ["step_runs.workspace_id", "step_runs.id"],
            name="approvals_step_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "workflow_id"],
            ["workflows.workspace_id", "workflows.id"],
            name="approvals_workflow_fkey",
        ),
    )
    op.create_index(
        "approvals_workspace_id_id_idx",
        "approvals",
        ["workspace_id", sa.text("id DESC")],
    )
    enable_tenant_rls("approvals")


def downgrade() -> None:
    op.drop_table("approvals")
