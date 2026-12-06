"""Polling Trigger (ticket 54).

Placeholder in the migration chain, filled in by its ticket. A no-op until then.

Revision ID: 0035_polling_triggers
Revises: 0034_loop_node
Create Date: 2026-12-06

"""

from collections.abc import Sequence

revision: str = "0035_polling_triggers"
down_revision: str | None = "0034_loop_node"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
