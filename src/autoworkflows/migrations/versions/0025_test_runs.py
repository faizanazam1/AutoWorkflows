"""Test Runs (ticket 46): a unique index so each Draft content hash has one hidden test Version.

Revision ID: 0025_test_runs
Revises: 0024_suspend
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025_test_runs"
down_revision: str | None = "0024_suspend"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A Test Run snapshots the Draft into a hidden `kind=test` Version. The same content hash
    # reuses that Version, so this index is the database's guarantee of one per hash.
    op.create_index(
        "workflow_versions_test_content_hash_key",
        "workflow_versions",
        ["workflow_id", "kind", "content_hash"],
        unique=True,
        postgresql_where=sa.text("kind = 'test'"),
    )


def downgrade() -> None:
    op.drop_index("workflow_versions_test_content_hash_key", table_name="workflow_versions")
