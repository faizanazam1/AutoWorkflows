"""Cron Trigger (ticket 36).

A cron Trigger (`triggers.kind = 'cron'`) keeps its next fire instant in `next_fire_at`, computed
from the database clock (ADR-0008). The scheduler claims due rows with SKIP LOCKED and advances
the column in the same transaction that creates the Run. `triggers_cron_due_idx` is the partial
index that scan reads. `next_fire_at` is NULL for every other kind, enforced by a CHECK.

Revision ID: 0030_cron_triggers
Revises: 0029_key_rotation
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0030_cron_triggers"
down_revision: str | None = "0029_key_rotation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "triggers",
        sa.Column("next_fire_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "triggers_next_fire_at_check",
        "triggers",
        "kind = 'cron' OR next_fire_at IS NULL",
    )
    op.create_index(
        "triggers_cron_due_idx",
        "triggers",
        ["next_fire_at"],
        postgresql_where=sa.text("kind = 'cron'"),
    )


def downgrade() -> None:
    op.drop_index("triggers_cron_due_idx", table_name="triggers")
    op.drop_constraint("triggers_next_fire_at_check", "triggers", type_="check")
    op.drop_column("triggers", "next_fire_at")
