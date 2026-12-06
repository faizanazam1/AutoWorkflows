"""Guest accounts: users with no email and no password, flagged by is_guest.

A Guest Workspace is a real users row with email NULL and password_hash NULL, plus a session.
Claiming it (signup from a guest session) sets email and password_hash and clears is_guest.
The CHECK keeps the two states apart. The UNIQUE constraint on the citext email still allows
many NULLs, so many guests can exist at once.

Revision ID: 0010_guests
Revises: 0009_workflow_versions
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010_guests"
down_revision: str | None = "0009_workflow_versions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Global table, not a tenant table: users span Workspaces. No RLS change.
    op.alter_column("users", "email", nullable=True)
    op.add_column(
        "users",
        sa.Column("is_guest", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.create_check_constraint(
        "users_guest_shape_check",
        "users",
        "(is_guest AND email IS NULL) OR (NOT is_guest AND email IS NOT NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("users_guest_shape_check", "users", type_="check")
    op.drop_column("users", "is_guest")
    op.execute("DELETE FROM users WHERE email IS NULL")
    op.alter_column("users", "email", nullable=False)
