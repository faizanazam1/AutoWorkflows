"""Key rotation job (ticket 33).

Placeholder in the migration chain, filled in by its ticket. A no-op until then.

Revision ID: 0029_key_rotation
Revises: 0028_child_runs
Create Date: 2026-12-06

"""

from collections.abc import Sequence

revision: str = "0029_key_rotation"
down_revision: str | None = "0028_child_runs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
