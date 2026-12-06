"""Scheduler loop and Run timeouts (ticket 27).

The Workflow column `run_timeout_s` (CHECK 1..604800, default 86400) and `runs.deadline_at` already
exist (0006, 0011, 0016). The scheduler finds overdue Runs by `deadline_at` among running Runs, so
this revision adds the partial index it scans, and nothing else.

Revision ID: 0026_run_timeouts
Revises: 0025_test_runs
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0026_run_timeouts"
down_revision: str | None = "0025_test_runs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "runs_deadline_at_idx",
        "runs",
        ["deadline_at"],
        postgresql_where=sa.text("status = 'running'"),
    )


def downgrade() -> None:
    op.drop_index("runs_deadline_at_idx", table_name="runs")
