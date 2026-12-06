"""Cascading cancellation (ticket 53).

Placeholder in the migration chain, filled in by its ticket. A no-op until then.

Revision ID: 0032_cascade_cancel
Revises: 0031_approvals
Create Date: 2026-12-06

"""

from collections.abc import Sequence

revision: str = "0032_cascade_cancel"
down_revision: str | None = "0031_approvals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
