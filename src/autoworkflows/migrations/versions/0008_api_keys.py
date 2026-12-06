"""API keys (tenant table) and the audit_log foreign key that waited for it.

Only the sha256 of the full key string is stored. The prefix is a public, unique lookup handle:
authentication has no Workspace yet, so it finds the row through the SELECT-only api_key_lookup
policy, which matches one prefix at a time. With no prefix set, that policy matches no row.

Revision ID: 0008_api_keys
Revises: 0007_login_attempts
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from autoworkflows.migrations.helpers import enable_tenant_rls

revision: str = "0008_api_keys"
down_revision: str | None = "0007_login_attempts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_NOW = sa.text("app_now()")


def upgrade() -> None:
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

    # Login-style lookup by prefix, before the Workspace is known. SELECT-only and matches only
    # the row whose prefix the caller set. Policies are OR-ed, so tenant_isolation is unchanged.
    op.execute(
        "CREATE POLICY api_key_lookup ON api_keys FOR SELECT "
        "USING (prefix = NULLIF(current_setting('app.api_key_prefix', true), ''))"
    )

    # The audit_log column was added before api_keys existed. The composite key keeps an actor
    # api key in the same Workspace. MATCH SIMPLE (the default) lets NULL through.
    op.create_foreign_key(
        "audit_log_workspace_actor_api_key_fkey",
        "audit_log",
        "api_keys",
        ["workspace_id", "actor_api_key_id"],
        ["workspace_id", "id"],
    )


def downgrade() -> None:
    op.drop_constraint("audit_log_workspace_actor_api_key_fkey", "audit_log", type_="foreignkey")
    op.execute("DROP POLICY IF EXISTS api_key_lookup ON api_keys")
    op.drop_table("api_keys")
