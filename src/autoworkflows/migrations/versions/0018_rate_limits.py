"""Outbound rate-limit buckets (ticket 38).

Placeholder in the migration chain, filled in by its ticket. A no-op until then.

Revision ID: 0018_rate_limits
Revises: 0017_error_workflow
Create Date: 2026-12-06

"""

from collections.abc import Sequence

revision: str = "0018_rate_limits"
down_revision: str | None = "0017_error_workflow"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
