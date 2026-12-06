"""Replay and Re-run (ticket 28).

The lineage, replay and re-run columns and step_runs.reused_from_step_id were added by earlier
migrations. This adds runs.replay_points: the Node keys a Replay starts from, so a Replay that is
queued by Admission plans its Steps the same way when it is admitted.

Revision ID: 0021_replay
Revises: 0020_leases
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0021_replay"
down_revision: str | None = "0020_leases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("replay_points", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("runs", "replay_points")
