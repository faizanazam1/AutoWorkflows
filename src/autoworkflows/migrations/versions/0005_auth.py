"""Server-side sessions and single-use email tokens (global tables, no RLS).

Both tables hold only sha256 hashes of raw tokens. Sessions carry the Workspace the session
acts in. Expiry is enforced in SQL against app_now().

Revision ID: 0005_auth
Revises: 0004_audit_log
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_auth"
down_revision: str | None = "0004_audit_log"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_NOW = sa.text("app_now()")


def upgrade() -> None:
    # Global table, not a tenant table: a session is a user's login, and it names the
    # Workspace it acts in. No RLS.
    op.create_table(
        "sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("token_hash", postgresql.BYTEA(), nullable=False, unique=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=APP_NOW,
        ),
        sa.Column(
            "last_used_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=APP_NOW,
        ),
        sa.Column("expires_at", postgresql.TIMESTAMP(timezone=True), nullable=False),
    )
    op.create_index("sessions_user_id_idx", "sessions", ["user_id"])

    # Global table, not a tenant table. Holds verify_email and password_reset tokens.
    op.create_table(
        "email_tokens",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "purpose",
            sa.Text(),
            sa.CheckConstraint(
                "purpose IN ('verify_email', 'password_reset')",
                name="email_tokens_purpose_check",
            ),
            nullable=False,
        ),
        sa.Column("token_hash", postgresql.BYTEA(), nullable=False, unique=True),
        sa.Column("expires_at", postgresql.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("used_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=APP_NOW,
        ),
    )
    op.create_index("email_tokens_user_id_idx", "email_tokens", ["user_id"])

    # Login has no Workspace yet, so it cannot set app.workspace_id. It reads the user's own
    # memberships with app.user_id instead. This policy is SELECT-only and matches only the
    # caller's own rows. Policies are OR-ed, so tenant_isolation is unchanged.
    op.execute(
        "CREATE POLICY membership_self_read ON memberships FOR SELECT "
        "USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)"
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS membership_self_read ON memberships")
    op.drop_index("email_tokens_user_id_idx", table_name="email_tokens")
    op.drop_table("email_tokens")
    op.drop_index("sessions_user_id_idx", table_name="sessions")
    op.drop_table("sessions")
