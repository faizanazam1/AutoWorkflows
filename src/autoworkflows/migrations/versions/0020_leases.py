"""Lease recovery (ticket 24).

Placeholder in the migration chain, filled in by its ticket. A no-op until then.

Revision ID: 0020_leases
Revises: 0019_side_effects
Create Date: 2026-12-06

"""

from collections.abc import Sequence

revision: str = "0020_leases"
down_revision: str | None = "0019_side_effects"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
