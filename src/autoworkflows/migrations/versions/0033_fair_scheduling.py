"""Fair scheduling (ticket 41).

Placeholder in the migration chain, filled in by its ticket. A no-op until then.

Revision ID: 0033_fair_scheduling
Revises: 0032_cascade_cancel
Create Date: 2026-12-06

"""

from collections.abc import Sequence

revision: str = "0033_fair_scheduling"
down_revision: str | None = "0032_cascade_cancel"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
