"""Cancellation (ticket 26).

Placeholder in the migration chain, filled in by its ticket. A no-op until then.

Revision ID: 0022_cancellation
Revises: 0021_replay
Create Date: 2026-12-06

"""

from collections.abc import Sequence

revision: str = "0022_cancellation"
down_revision: str | None = "0021_replay"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
