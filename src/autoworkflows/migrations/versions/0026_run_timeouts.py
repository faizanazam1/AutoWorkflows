"""Scheduler loop and Run timeouts (ticket 27).

Placeholder in the migration chain, filled in by its ticket. A no-op until then.

Revision ID: 0026_run_timeouts
Revises: 0025_test_runs
Create Date: 2026-12-06

"""

from collections.abc import Sequence

revision: str = "0026_run_timeouts"
down_revision: str | None = "0025_test_runs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
