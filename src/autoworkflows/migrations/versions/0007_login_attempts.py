"""Failed login attempts, for throttling (global table, no RLS).

One row per failed login, keyed by the client IP and the submitted email. Successful logins
are not recorded. Only the throttle reads this table.

Revision ID: 0007_login_attempts
Revises: 0006_workflows
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007_login_attempts"
down_revision: str | None = "0006_workflows"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_NOW = sa.text("app_now()")


def upgrade() -> None:
    # Global table, not a tenant table: a failed login happens before any Workspace is known.
    op.create_table(
        "login_attempts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("ip", sa.Text(), nullable=False),
        sa.Column("email", postgresql.CITEXT(), nullable=False),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=APP_NOW,
        ),
    )
    op.create_index(
        "login_attempts_ip_email_created_at_idx",
        "login_attempts",
        ["ip", "email", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("login_attempts_ip_email_created_at_idx", table_name="login_attempts")
    op.drop_table("login_attempts")
