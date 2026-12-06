"""Side-effect records for Email and Discord (ticket 39).

Placeholder in the migration chain, filled in by its ticket. A no-op until then.

Revision ID: 0019_side_effects
Revises: 0018_rate_limits
Create Date: 2026-12-06

"""

from collections.abc import Sequence

revision: str = "0019_side_effects"
down_revision: str | None = "0018_rate_limits"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
