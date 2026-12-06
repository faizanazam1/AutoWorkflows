"""Error workflow setting (ticket 29).

Placeholder in the migration chain, filled in by its ticket. A no-op until then.

Revision ID: 0017_error_workflow
Revises: 0016_admission
Create Date: 2026-12-06

"""

from collections.abc import Sequence

revision: str = "0017_error_workflow"
down_revision: str | None = "0016_admission"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
