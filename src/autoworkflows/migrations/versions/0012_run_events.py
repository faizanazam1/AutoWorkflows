"""Run events: the per-Run timeline behind the timeline cursor and the live SSE stream.

Events are numbered per Run (``seq``), not globally, because SSE resumes with ``Last-Event-ID``
and ids must follow commit order within a Run. Writers bump ``runs.event_seq`` under the Run row
lock, which serializes every event writer for one Run. ``run_events`` is append-only.

Revision ID: 0012_run_events
Revises: 0011_runs
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from autoworkflows.migrations.helpers import enable_tenant_rls

revision: str = "0012_run_events"
down_revision: str | None = "0011_runs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_NOW = sa.text("app_now()")

EVENT_KINDS = ("run_status", "step_status", "log")


def upgrade() -> None:
    op.add_column(
        "runs",
        sa.Column("event_seq", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
    )

    op.create_table(
        "run_events",
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("step_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("node_key", sa.Text(), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=True),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=APP_NOW,
        ),
        sa.PrimaryKeyConstraint("run_id", "seq", name="run_events_pkey"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "run_id"],
            ["runs.workspace_id", "runs.id"],
            name="run_events_run_fkey",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("workspace_id", "id", name="run_events_workspace_id_id_key"),
        sa.CheckConstraint(
            f"kind IN ({', '.join(repr(k) for k in EVENT_KINDS)})",
            name="run_events_kind_check",
        ),
        sa.CheckConstraint("seq > 0", name="run_events_seq_check"),
    )
    op.create_index("run_events_workspace_id_run_id_idx", "run_events", ["workspace_id", "run_id"])

    # Append-only: events are history, never edited or moved.
    op.execute(
        """
        CREATE FUNCTION reject_run_events_update() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'run_events is append-only';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        "CREATE TRIGGER run_events_append_only BEFORE UPDATE ON run_events "
        "FOR EACH ROW EXECUTE FUNCTION reject_run_events_update();"
    )

    enable_tenant_rls("run_events")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS run_events_append_only ON run_events")
    op.execute("DROP FUNCTION IF EXISTS reject_run_events_update()")
    op.drop_table("run_events")
    op.drop_column("runs", "event_seq")
