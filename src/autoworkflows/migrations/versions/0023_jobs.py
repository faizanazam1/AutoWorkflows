"""Jobs queue, retention and space guard (ticket 31).

Placeholder in the migration chain, filled in by its ticket. A no-op until then.

Revision ID: 0023_jobs
Revises: 0022_cancellation
Create Date: 2026-12-06

"""

from collections.abc import Sequence

revision: str = "0023_jobs"
down_revision: str | None = "0022_cancellation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
