"""Local mode: drop the identity layer.

The app has one local owner in one hidden Workspace, so these go: users, memberships, sessions,
email_tokens, login_attempts and api_keys (with their policies and foreign keys), the Guest
Workspace columns of `workspaces` (kind, last_activity_at), and every column that named a user.

- audit_log: `actor_user_id` and `actor_api_key_id` become one `actor` text column. Old rows
  become "local".
- approvals.decided_by: uuid to text. A decided approval reads "local".
- workflow_versions.created_by: dropped.

Row-level security, composite foreign keys and the two database roles are unchanged. Old
migrations are not edited.

Revision ID: 0036_local_mode
Revises: 0035_polling_triggers
Create Date: 2026-12-16

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from autoworkflows.migrations.helpers import enable_tenant_rls

revision: str = "0036_local_mode"
down_revision: str | None = "0035_polling_triggers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_NOW = sa.text("app_now()")
API_ROLE = "aw_api"


def upgrade() -> None:
    # audit_log: one actor column.
    op.drop_constraint("audit_log_workspace_actor_api_key_fkey", "audit_log", type_="foreignkey")
    op.add_column(
        "audit_log",
        sa.Column("actor", sa.Text(), nullable=False, server_default=sa.text("'local'")),
    )
    op.drop_column("audit_log", "actor_user_id")
    op.drop_column("audit_log", "actor_api_key_id")

    op.drop_column("workflow_versions", "created_by")

    op.drop_column("approvals", "decided_by")
    op.add_column("approvals", sa.Column("decided_by", sa.Text(), nullable=True))
    op.execute("UPDATE approvals SET decided_by = 'local' WHERE status IN ('approved', 'rejected')")

    op.drop_table("api_keys")
    op.drop_table("login_attempts")
    op.drop_table("email_tokens")
    op.drop_table("sessions")
    op.drop_table("memberships")
    op.drop_table("users")

    # Dropping the columns drops their column-level UPDATE grants with them.
    op.drop_constraint("workspaces_kind_check", "workspaces", type_="check")
    op.drop_column("workspaces", "kind")
    op.drop_column("workspaces", "last_activity_at")


def downgrade() -> None:
    op.add_column(
        "workspaces",
        sa.Column(
            "last_activity_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=APP_NOW,
        ),
    )
    op.add_column(
        "workspaces",
        sa.Column("kind", sa.Text(), nullable=False, server_default=sa.text("'normal'")),
    )
    op.create_check_constraint("workspaces_kind_check", "workspaces", "kind IN ('normal', 'guest')")
    op.execute(f"GRANT UPDATE (kind, last_activity_at) ON workspaces TO {API_ROLE}")

    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("email", postgresql.CITEXT(), nullable=True, unique=True),
        sa.Column("password_hash", sa.Text(), nullable=True),
        sa.Column("email_verified_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("is_guest", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=APP_NOW,
        ),
        sa.CheckConstraint(
            "(is_guest AND email IS NULL) OR (NOT is_guest AND email IS NOT NULL)",
            name="users_guest_shape_check",
        ),
    )
    op.create_table(
        "memberships",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "role",
            sa.Text(),
            sa.CheckConstraint(
                "role IN ('owner', 'editor', 'viewer')", name="memberships_role_check"
            ),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=APP_NOW,
        ),
        sa.UniqueConstraint("workspace_id", "id", name="memberships_workspace_id_id_key"),
        sa.UniqueConstraint("workspace_id", "user_id", name="memberships_workspace_id_user_id_key"),
    )
    enable_tenant_rls("memberships")
    op.execute(
        "CREATE POLICY membership_self_read ON memberships FOR SELECT "
        "USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)"
    )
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
    op.create_table(
        "api_keys",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "name",
            sa.Text(),
            sa.CheckConstraint("char_length(name) BETWEEN 1 AND 100", name="api_keys_name_check"),
            nullable=False,
        ),
        sa.Column("prefix", sa.Text(), nullable=False, unique=True),
        sa.Column("secret_hash", postgresql.BYTEA(), nullable=False),
        sa.Column(
            "role",
            sa.Text(),
            sa.CheckConstraint("role IN ('editor', 'viewer')", name="api_keys_role_check"),
            nullable=False,
        ),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=APP_NOW,
        ),
        sa.Column("last_used_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("revoked_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.UniqueConstraint("workspace_id", "id", name="api_keys_workspace_id_id_key"),
    )
    enable_tenant_rls("api_keys")
    op.execute(
        "CREATE POLICY api_key_lookup ON api_keys FOR SELECT "
        "USING (prefix = NULLIF(current_setting('app.api_key_prefix', true), ''))"
    )

    op.drop_column("approvals", "decided_by")
    op.add_column(
        "approvals",
        sa.Column(
            "decided_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "workflow_versions",
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )

    op.add_column(
        "audit_log", sa.Column("actor_api_key_id", postgresql.UUID(as_uuid=True), nullable=True)
    )
    op.add_column(
        "audit_log",
        sa.Column(
            "actor_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.drop_column("audit_log", "actor")
    op.create_foreign_key(
        "audit_log_workspace_actor_api_key_fkey",
        "audit_log",
        "api_keys",
        ["workspace_id", "actor_api_key_id"],
        ["workspace_id", "id"],
    )
