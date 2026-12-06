"""Fair scheduling (ticket 41, engine-design.md "Fair scheduling").

The claim round-robins across Workspaces (least recently claimed first) and caps each one at
`max_running_steps` running Steps. This adds:

- `workspaces.running_steps`: the running Steps of the Workspace, kept by the claim and by every
  exit from `running`. It starts at 0. A Workspace with Steps running when this migration runs is
  recounted by the scheduler's drift correction within a minute of the upgrade.
- `workspaces.max_running_steps` (default 3, at least 1): the per-Workspace cap.
- `workspaces.last_claimed_at`: the round-robin order. NULL means never claimed.
- `step_runs.pending_slot_release`: set when a Run is ended while one of its Steps was running.
  The API ends Runs, and the API role may not write the Workspace row, so the scheduler releases
  these slots (engine/fairness.py) and clears the flag.
- Two partial indexes on `step_runs` by (workspace_id, ...) so the claim probes one Workspace.
- The API role loses UPDATE on `workspaces` and gets it back only for the columns it sets today
  (name, kind, settings, error_workflow_id, last_activity_at). A tenant cannot raise its own cap
  or move its counters. The engine role keeps its table-level UPDATE.

Revision ID: 0033_fair_scheduling
Revises: 0032_cascade_cancel
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import TIMESTAMP

revision: str = "0033_fair_scheduling"
down_revision: str | None = "0032_cascade_cancel"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

API_ROLE = "aw_api"
# The workspaces columns the API role sets (api/routes/workspace.py, api/context.py,
# api/routes/auth.py).
API_UPDATABLE_COLUMNS = ("name", "kind", "settings", "error_workflow_id", "last_activity_at")


def upgrade() -> None:
    op.add_column(
        "workspaces",
        sa.Column("running_steps", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "workspaces",
        sa.Column("max_running_steps", sa.Integer(), server_default=sa.text("3"), nullable=False),
    )
    op.add_column(
        "workspaces",
        sa.Column("last_claimed_at", TIMESTAMP(timezone=True), nullable=True),
    )
    op.add_column(
        "step_runs",
        sa.Column(
            "pending_slot_release", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.create_check_constraint("workspaces_running_steps_check", "workspaces", "running_steps >= 0")
    op.create_check_constraint(
        "workspaces_max_running_steps_check", "workspaces", "max_running_steps >= 1"
    )
    op.create_index(
        "step_runs_workspace_available_at_idx",
        "step_runs",
        ["workspace_id", "available_at"],
        postgresql_where=sa.text("status IN ('queued', 'waiting')"),
    )
    op.create_index(
        "step_runs_workspace_lease_expires_at_idx",
        "step_runs",
        ["workspace_id", "lease_expires_at"],
        postgresql_where=sa.text("status = 'running'"),
    )
    op.execute(f"REVOKE UPDATE ON workspaces FROM {API_ROLE}")
    op.execute(f"GRANT UPDATE ({', '.join(API_UPDATABLE_COLUMNS)}) ON workspaces TO {API_ROLE}")


def downgrade() -> None:
    op.execute(f"GRANT UPDATE ON workspaces TO {API_ROLE}")
    op.drop_index("step_runs_workspace_lease_expires_at_idx", table_name="step_runs")
    op.drop_index("step_runs_workspace_available_at_idx", table_name="step_runs")
    op.drop_constraint("workspaces_max_running_steps_check", "workspaces", type_="check")
    op.drop_constraint("workspaces_running_steps_check", "workspaces", type_="check")
    op.drop_column("step_runs", "pending_slot_release")
    op.drop_column("workspaces", "last_claimed_at")
    op.drop_column("workspaces", "max_running_steps")
    op.drop_column("workspaces", "running_steps")
