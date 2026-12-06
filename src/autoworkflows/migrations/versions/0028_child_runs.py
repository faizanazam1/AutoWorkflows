"""Sub-workflow node and Child Runs (ticket 51).

Placeholder in the migration chain, filled in by its ticket. A no-op until then.

Revision ID: 0028_child_runs
Revises: 0027_wait_tokens
Create Date: 2026-12-06

"""

from collections.abc import Sequence

revision: str = "0028_child_runs"
down_revision: str | None = "0027_wait_tokens"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
