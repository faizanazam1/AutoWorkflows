"""Wait for webhook resume tokens (ticket 49).

Placeholder in the migration chain, filled in by its ticket. A no-op until then.

Revision ID: 0027_wait_tokens
Revises: 0026_run_timeouts
Create Date: 2026-12-06

"""

from collections.abc import Sequence

revision: str = "0027_wait_tokens"
down_revision: str | None = "0026_run_timeouts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
