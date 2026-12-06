"""Admission (spec "Versions, Admission and Workflow settings", ticket 30).

The Workflow columns `max_concurrent_runs` and `on_limit` already exist (0006). This revision
adds what a queued Run needs:

- `runs.deadline_at` may be NULL. A queued Run has no deadline until Admission starts it, so the
  deadline is counted from the start of the Run, not from its creation. A CHECK keeps every
  other Run deadlined.
- An index on (workflow_id, status, id). It serves "count running Runs of a Workflow" and
  "oldest queued Run of a Workflow" (ORDER BY id) under the Workflow row lock. It replaces
  runs_workflow_id_status_idx, whose columns are a prefix of this one.

Revision ID: 0016_admission
Revises: 0015_quotas
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0016_admission"
down_revision: str | None = "0015_quotas"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "runs",
        "deadline_at",
        existing_type=postgresql.TIMESTAMP(timezone=True),
        nullable=True,
    )
    op.create_check_constraint(
        "runs_deadline_at_check",
        "runs",
        "status = 'queued' OR deadline_at IS NOT NULL",
    )
    op.create_index("runs_workflow_id_status_id_idx", "runs", ["workflow_id", "status", "id"])
    op.drop_index("runs_workflow_id_status_idx", table_name="runs")


def downgrade() -> None:
    # Queued Runs have no deadline, and the older schema cannot hold them. Refuse rather than
    # invent deadlines or delete the Runs.
    queued = (
        op.get_bind().execute(sa.text("SELECT count(*) FROM runs WHERE status = 'queued'")).scalar()
    )
    if queued:
        raise RuntimeError(f"{queued} queued Runs exist; start or drop them before downgrading")
    op.create_index("runs_workflow_id_status_idx", "runs", ["workflow_id", "status"])
    op.drop_index("runs_workflow_id_status_id_idx", table_name="runs")
    op.drop_constraint("runs_deadline_at_check", "runs", type_="check")
    op.alter_column(
        "runs",
        "deadline_at",
        existing_type=postgresql.TIMESTAMP(timezone=True),
        nullable=False,
    )
