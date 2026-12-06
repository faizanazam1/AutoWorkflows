"""Core table definitions. The single place api and engine import table objects from.

Schema changes go through a migration in src/autoworkflows/migrations/versions. These
definitions must match the migrations. Time columns default to app_now(), never the
clock function that the lint forbids.
"""

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import BYTEA, CITEXT, JSONB, TIMESTAMP, UUID

metadata = MetaData()

APP_NOW = text("app_now()")

workspaces = Table(
    "workspaces",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("name", Text, nullable=False),
    Column(
        "kind",
        Text,
        CheckConstraint("kind IN ('normal', 'guest')", name="workspaces_kind_check"),
        nullable=False,
        server_default=text("'normal'"),
    ),
    Column("settings", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column(
        "last_activity_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=APP_NOW,
    ),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
)

# Global table, not a tenant table: users span Workspaces.
users = Table(
    "users",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("email", CITEXT, nullable=False, unique=True),
    Column("password_hash", Text, nullable=True),
    Column("email_verified_at", TIMESTAMP(timezone=True), nullable=True),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
)

memberships = Table(
    "memberships",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "workspace_id",
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column(
        "user_id",
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column(
        "role",
        Text,
        CheckConstraint("role IN ('owner', 'editor', 'viewer')", name="memberships_role_check"),
        nullable=False,
    ),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    UniqueConstraint("workspace_id", "id", name="memberships_workspace_id_id_key"),
    UniqueConstraint("workspace_id", "user_id", name="memberships_workspace_id_user_id_key"),
)

# Append-only record of changes, written in the same transaction as the change it records.
audit_log = Table(
    "audit_log",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "workspace_id",
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column(
        "actor_user_id",
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    ),
    # No FK yet: the api_keys table is introduced later.
    Column("actor_api_key_id", UUID(as_uuid=True), nullable=True),
    Column("action", Text, nullable=False),
    Column("target_type", Text, nullable=False),
    Column("target_id", Text, nullable=True),
    Column("diff", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    UniqueConstraint("workspace_id", "id", name="audit_log_workspace_id_id_key"),
    Index("audit_log_workspace_id_id_idx", "workspace_id", text("id DESC")),
)

# Global table, not a tenant table: a session is a user's login and names the Workspace it
# acts in. Only the sha256 of the cookie token is stored.
sessions = Table(
    "sessions",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("token_hash", BYTEA, nullable=False, unique=True),
    Column(
        "user_id",
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column(
        "workspace_id",
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    Column("last_used_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    Column("expires_at", TIMESTAMP(timezone=True), nullable=False),
    Index("sessions_user_id_idx", "user_id"),
)

# Global table, not a tenant table. Single-use links (email verification, later password reset).
# Only the sha256 of the token is stored.
email_tokens = Table(
    "email_tokens",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "user_id",
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column(
        "purpose",
        Text,
        CheckConstraint(
            "purpose IN ('verify_email', 'password_reset')", name="email_tokens_purpose_check"
        ),
        nullable=False,
    ),
    Column("token_hash", BYTEA, nullable=False, unique=True),
    Column("expires_at", TIMESTAMP(timezone=True), nullable=False),
    Column("used_at", TIMESTAMP(timezone=True), nullable=True),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    Index("email_tokens_user_id_idx", "user_id"),
)

# Tenant table. Draft is the mutable graph JSON. active_version_id has no foreign key yet:
# the versions table arrives with Publish.
workflows = Table(
    "workflows",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "workspace_id",
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column(
        "name",
        Text,
        CheckConstraint("char_length(name) BETWEEN 1 AND 100", name="workflows_name_check"),
        nullable=False,
    ),
    Column("draft", JSONB, nullable=False),
    Column("enabled", Boolean, nullable=False, server_default=text("false")),
    Column("archived_at", TIMESTAMP(timezone=True), nullable=True),
    Column("active_version_id", UUID(as_uuid=True), nullable=True),
    Column(
        "max_concurrent_runs",
        Integer,
        CheckConstraint("max_concurrent_runs > 0", name="workflows_max_concurrent_runs_check"),
        nullable=True,
    ),
    Column(
        "on_limit",
        Text,
        CheckConstraint("on_limit IN ('queue', 'drop')", name="workflows_on_limit_check"),
        nullable=False,
        server_default=text("'queue'"),
    ),
    Column(
        "run_timeout_s",
        Integer,
        CheckConstraint("run_timeout_s BETWEEN 1 AND 604800", name="workflows_run_timeout_s_check"),
        nullable=False,
        server_default=text("86400"),
    ),
    Column("output_expression", Text, nullable=True),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    Column("updated_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    UniqueConstraint("workspace_id", "id", name="workflows_workspace_id_id_key"),
)
