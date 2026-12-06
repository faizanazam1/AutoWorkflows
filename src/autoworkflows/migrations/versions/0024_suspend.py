"""Suspend, resume and the Delay node (ticket 48).

`waiting` (status), `available_at` (the wake time), `state` (the node-private suspend state) and
the `suspended` Attempt outcome already exist from the queue migrations. This adds the one column
they lack: `resume`, the resume the next Attempt receives, `{"reason": "timer", "payload": null}`
once a timer wake claims the Step. It stays set across lapses and retries until the Step leaves
the resumed phase (it completes, fails for good, or suspends again), so a resumed executor is
always called with its resume, however many Attempts that takes.

Revision ID: 0024_suspend
Revises: 0023_jobs
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0024_suspend"
down_revision: str | None = "0023_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("step_runs", sa.Column("resume", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("step_runs", "resume")
