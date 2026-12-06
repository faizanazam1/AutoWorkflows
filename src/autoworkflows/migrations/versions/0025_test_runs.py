"""Test Runs (ticket 46).

Placeholder in the migration chain, filled in by its ticket. A no-op until then.

Revision ID: 0025_test_runs
Revises: 0024_suspend
Create Date: 2026-12-06

"""

from collections.abc import Sequence

revision: str = "0025_test_runs"
down_revision: str | None = "0024_suspend"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
