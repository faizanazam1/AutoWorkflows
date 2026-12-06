"""Cancellation (ticket 26).

A queued Run has no deadline until Admission starts it (migration 0016), and cancelling it while
it is queued finishes it without one. The check that every non-queued Run has a deadline is
relaxed to allow `cancelled` Runs with no deadline. No status is added: `cancelled` already exists.

Revision ID: 0022_cancellation
Revises: 0021_replay
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022_cancellation"
down_revision: str | None = "0021_replay"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("runs_deadline_at_check", "runs", type_="check")
    op.create_check_constraint(
        "runs_deadline_at_check",
        "runs",
        "status IN ('queued', 'cancelled') OR deadline_at IS NOT NULL",
    )


def downgrade() -> None:
    bind = op.get_bind()
    without_deadline = bind.execute(
        sa.text("SELECT count(*) FROM runs WHERE status = 'cancelled' AND deadline_at IS NULL")
    ).scalar_one()
    if without_deadline:
        raise RuntimeError(
            f"{without_deadline} cancelled Runs never started; cancel-while-queued must be undone "
            "by hand before downgrading"
        )
    op.drop_constraint("runs_deadline_at_check", "runs", type_="check")
    op.create_check_constraint(
        "runs_deadline_at_check", "runs", "status = 'queued' OR deadline_at IS NOT NULL"
    )
