"""Sub-workflow node and Child Runs (ticket 51).

The Child Run columns (`runs.parent_run_id`, `parent_step_id`, `item_index`, `depth`) and
`workflow_versions.body_versions` already exist from migrations 0009 and 0011, with their
composite foreign keys. This revision adds the index that finds a parent Step's Child Runs when
the Step resumes.

Revision ID: 0028_child_runs
Revises: 0027_wait_tokens
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0028_child_runs"
down_revision: str | None = "0027_wait_tokens"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "runs_parent_step_id_idx",
        "runs",
        ["parent_step_id"],
        postgresql_where=sa.text("parent_step_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("runs_parent_step_id_idx", table_name="runs")
