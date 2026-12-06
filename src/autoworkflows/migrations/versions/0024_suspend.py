"""Suspend, resume and the Delay node (ticket 48).

Placeholder in the migration chain, filled in by its ticket. A no-op until then.

Revision ID: 0024_suspend
Revises: 0023_jobs
Create Date: 2026-12-06

"""

from collections.abc import Sequence

revision: str = "0024_suspend"
down_revision: str | None = "0023_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
