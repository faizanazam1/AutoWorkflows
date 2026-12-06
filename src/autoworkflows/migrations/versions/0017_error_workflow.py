"""Error workflow setting (ticket 29, spec "Error workflow").

Adds `workspaces.error_workflow_id`, the Workspace's error workflow. Its composite foreign key
(id, error_workflow_id) -> workflows (workspace_id, id) guarantees that it names a Workflow of
the same Workspace. ON DELETE SET NULL names only the column, so deleting the Workflow clears
the setting and never the Workspace id.

The value used to live in `workspaces.settings` JSON (unvalidated). A row whose JSON names a
live Workflow of its own Workspace moves into the column. The JSON key is then removed.

Revision ID: 0017_error_workflow
Revises: 0016_admission
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0017_error_workflow"
down_revision: str | None = "0016_admission"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FK_NAME = "workspaces_error_workflow_fkey"


def upgrade() -> None:
    op.add_column(
        "workspaces",
        sa.Column("error_workflow_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.execute(
        f"ALTER TABLE workspaces ADD CONSTRAINT {FK_NAME} "
        "FOREIGN KEY (id, error_workflow_id) REFERENCES workflows (workspace_id, id) "
        "ON DELETE SET NULL (error_workflow_id)"
    )
    op.execute(
        """
        UPDATE workspaces w
        SET error_workflow_id = f.id
        FROM workflows f
        WHERE f.workspace_id = w.id
          AND f.id = (w.settings->>'error_workflow_id')::uuid
          AND f.archived_at IS NULL
          AND f.active_version_id IS NOT NULL
        """
    )
    op.execute("UPDATE workspaces SET settings = settings - 'error_workflow_id'")


def downgrade() -> None:
    op.execute(
        """
        UPDATE workspaces
        SET settings = settings || jsonb_build_object('error_workflow_id', error_workflow_id::text)
        WHERE error_workflow_id IS NOT NULL
        """
    )
    op.drop_constraint(FK_NAME, "workspaces", type_="foreignkey")
    op.drop_column("workspaces", "error_workflow_id")
