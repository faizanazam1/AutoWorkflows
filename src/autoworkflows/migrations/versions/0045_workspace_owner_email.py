"""The owner email of a Workspace, for the hosted preview's per-person Workspaces (ADR-0017).

On the hosted preview with Cloudflare Access, each signed-in email gets its own Workspace, created
on that person's first request. The column is unique, so one email has one Workspace, and
nullable: the local Workspace (ADR-0012) has no owner email, and neither do rows created before
this migration. Existing Workspaces are left as they are; none is given to anyone.

The API role may insert the column (table-level INSERT) but not update it: its column-level UPDATE
grant (0033) does not name it, so a Workspace's owner never changes.

Revision ID: 0045_workspace_owner_email
Revises: 0044_credential_display_value
Create Date: 2026-12-20

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0045_workspace_owner_email"
down_revision: str | None = "0044_credential_display_value"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("workspaces", sa.Column("owner_email", sa.Text(), nullable=True))
    op.create_unique_constraint("workspaces_owner_email_key", "workspaces", ["owner_email"])
    op.create_check_constraint(
        "workspaces_owner_email_lower_check",
        "workspaces",
        "owner_email = lower(owner_email) AND char_length(owner_email) BETWEEN 3 AND 320",
    )


def downgrade() -> None:
    op.drop_constraint("workspaces_owner_email_lower_check", "workspaces", type_="check")
    op.drop_constraint("workspaces_owner_email_key", "workspaces", type_="unique")
    op.drop_column("workspaces", "owner_email")
