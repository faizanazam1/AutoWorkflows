"""Jobs queue, retention and space guard (ticket 31).

`jobs` is the queue for system Jobs (`prune` now; `cancel_run`, `poll_trigger` and
`reencrypt_credentials` later). It is a GLOBAL table: system work spans Workspaces. `workspace_id`
is set only for a Job about one Workspace, and cascades with it. `dedupe_key` is UNIQUE, so an
hourly singleton such as `prune:<hour>` is inserted once by any worker (ADR-0004).

`system_state` is a small global key/value table. The space guard caches its measurement of the
database size there (infra/storage.py).

Three self-references on tenant tables gain `ON DELETE SET NULL` on their reference column, so
prune can delete a finished Run that a later Replay, Re-run or reused Step still points at. The
pointer is cleared, not the row. The composite keys name only the reference column, because the
workspace_id column is NOT NULL.

Revision ID: 0023_jobs
Revises: 0022_cancellation
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID

revision: str = "0023_jobs"
down_revision: str | None = "0022_cancellation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (constraint, source table, source column, referenced table) for the self-references above.
_SET_NULL_FKS: tuple[tuple[str, str, str], ...] = (
    ("runs_replay_of_fkey", "runs", "replay_of_run_id"),
    ("runs_rerun_of_fkey", "runs", "rerun_of_run_id"),
    ("step_runs_reused_from_fkey", "step_runs", "reused_from_step_id"),
)


def upgrade() -> None:
    op.create_table(
        "jobs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("payload", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "available_at",
            TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("app_now()"),
        ),
        sa.Column("lease_id", UUID(as_uuid=True), nullable=True),
        sa.Column("lease_expires_at", TIMESTAMP(timezone=True), nullable=True),
        sa.Column("claimed_by", sa.Text(), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("dedupe_key", sa.Text(), nullable=True),
        sa.Column(
            "workspace_id",
            UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("app_now()"),
        ),
        sa.Column("finished_at", TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')", name="jobs_status_check"
        ),
        sa.CheckConstraint("attempt >= 0", name="jobs_attempt_check"),
        sa.UniqueConstraint("dedupe_key", name="jobs_dedupe_key_key"),
    )
    op.create_index(
        "jobs_available_at_idx",
        "jobs",
        ["available_at"],
        postgresql_where=sa.text("status = 'queued'"),
    )
    op.create_index(
        "jobs_lease_expires_at_idx",
        "jobs",
        ["lease_expires_at"],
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

    for constraint, table, column in _SET_NULL_FKS:
        op.drop_constraint(constraint, table, type_="foreignkey")
        op.create_foreign_key(
            constraint,
            table,
            table,
            ["workspace_id", column],
            ["workspace_id", "id"],
            ondelete=f"SET NULL ({column})",
        )


def downgrade() -> None:
    for constraint, table, column in _SET_NULL_FKS:
        op.drop_constraint(constraint, table, type_="foreignkey")
        op.create_foreign_key(
            constraint,
            table,
            table,
            ["workspace_id", column],
            ["workspace_id", "id"],
        )
    op.drop_table("system_state")
    op.drop_index("jobs_lease_expires_at_idx", table_name="jobs")
    op.drop_index("jobs_available_at_idx", table_name="jobs")
    op.drop_table("jobs")
