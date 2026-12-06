"""Core table definitions. The single place api and engine import table objects from.

Schema changes go through a migration in src/autoworkflows/migrations/versions. These
definitions must match the migrations. Time columns default to app_now(), never the
clock function that the lint forbids.
"""

from sqlalchemy import (
    CheckConstraint,
    Column,
    ForeignKey,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import CITEXT, JSONB, TIMESTAMP, UUID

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
