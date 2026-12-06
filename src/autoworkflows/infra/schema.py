"""Core table definitions. The single place api and engine import table objects from.

Schema changes go through a migration in src/autoworkflows/migrations/versions. These
definitions must match the migrations. Time columns default to app_now(), never the
clock function that the lint forbids.
"""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    PrimaryKeyConstraint,
    SmallInteger,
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
    # Fair scheduling (ticket 41, engine-design.md "Fair scheduling"). running_steps counts this
    # Workspace's `running` Steps (and the pending_slot_release ones). The claim takes a slot and
    # every exit from running gives one back; the scheduler recounts it every minute. The API role
    # cannot change these (migration 0033).
    Column(
        "running_steps",
        Integer,
        CheckConstraint("running_steps >= 0", name="workspaces_running_steps_check"),
        nullable=False,
        server_default=text("0"),
    ),
    Column(
        "max_running_steps",
        Integer,
        CheckConstraint("max_running_steps >= 1", name="workspaces_max_running_steps_check"),
        nullable=False,
        server_default=text("3"),
    ),
    Column("last_claimed_at", TIMESTAMP(timezone=True), nullable=True),
    # The Workspace's error workflow (ticket 29). The composite FK keeps it in this Workspace;
    # ON DELETE SET NULL names only the column, so the Workspace id is never nulled.
    Column("error_workflow_id", UUID(as_uuid=True), nullable=True),
    ForeignKeyConstraint(
        ["id", "error_workflow_id"],
        ["workflows.workspace_id", "workflows.id"],
        name="workspaces_error_workflow_fkey",
        ondelete="SET NULL (error_workflow_id)",
    ),
)

# Global table, not a tenant table: users span Workspaces. A guest has no email and no password
# (is_guest), and the CHECK keeps guests and email accounts apart.
users = Table(
    "users",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("email", CITEXT, nullable=True, unique=True),
    Column("password_hash", Text, nullable=True),
    Column("email_verified_at", TIMESTAMP(timezone=True), nullable=True),
    Column("is_guest", Boolean, nullable=False, server_default=text("false")),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    CheckConstraint(
        "(is_guest AND email IS NULL) OR (NOT is_guest AND email IS NOT NULL)",
        name="users_guest_shape_check",
    ),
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
    Column("actor_api_key_id", UUID(as_uuid=True), nullable=True),
    Column("action", Text, nullable=False),
    Column("target_type", Text, nullable=False),
    Column("target_id", Text, nullable=True),
    Column("diff", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    UniqueConstraint("workspace_id", "id", name="audit_log_workspace_id_id_key"),
    Index("audit_log_workspace_id_id_idx", "workspace_id", text("id DESC")),
    ForeignKeyConstraint(
        ["workspace_id", "actor_api_key_id"],
        ["api_keys.workspace_id", "api_keys.id"],
        name="audit_log_workspace_actor_api_key_fkey",
    ),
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

# Global table, not a tenant table. One row per FAILED login, keyed by client IP and email, for
# the 5-per-15-minutes throttle. Holds no tenant data.
login_attempts = Table(
    "login_attempts",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("ip", Text, nullable=False),
    Column("email", CITEXT, nullable=False),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    Index("login_attempts_ip_email_created_at_idx", "ip", "email", "created_at"),
)

# Tenant table. Only the sha256 of the full key string is stored. The prefix is the public lookup
# handle. Authentication finds the row through the SELECT-only api_key_lookup policy.
api_keys = Table(
    "api_keys",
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
        CheckConstraint("char_length(name) BETWEEN 1 AND 100", name="api_keys_name_check"),
        nullable=False,
    ),
    Column("prefix", Text, nullable=False, unique=True),
    Column("secret_hash", BYTEA, nullable=False),
    Column(
        "role",
        Text,
        CheckConstraint("role IN ('editor', 'viewer')", name="api_keys_role_check"),
        nullable=False,
    ),
    Column(
        "created_by",
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    ),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    Column("last_used_at", TIMESTAMP(timezone=True), nullable=True),
    Column("revoked_at", TIMESTAMP(timezone=True), nullable=True),
    UniqueConstraint("workspace_id", "id", name="api_keys_workspace_id_id_key"),
)

# Tenant table. Draft is the mutable graph JSON. active_version_id is a composite foreign key to
# workflow_versions (below), deferred so a Publish can insert the Version and point at it in one
# transaction.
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
    ForeignKeyConstraint(
        ["workspace_id", "active_version_id"],
        ["workflow_versions.workspace_id", "workflow_versions.id"],
        name="workflows_active_version_fkey",
        deferrable=True,
        initially="DEFERRED",
    ),
)

# Tenant table. Immutable: a BEFORE UPDATE trigger (migration 0009) rejects every UPDATE. DELETE
# happens only by cascade from the Workflow or the Workspace.
workflow_versions = Table(
    "workflow_versions",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "workspace_id",
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("workflow_id", UUID(as_uuid=True), nullable=False),
    Column("version_no", Integer, nullable=False),
    Column(
        "kind",
        Text,
        CheckConstraint("kind IN ('published', 'test')", name="workflow_versions_kind_check"),
        nullable=False,
    ),
    Column("graph", JSONB, nullable=False),
    Column("content_hash", Text, nullable=False),
    Column("output_expression", Text, nullable=True),
    Column("body_versions", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column(
        "created_by",
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    ),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    UniqueConstraint("workspace_id", "id", name="workflow_versions_workspace_id_id_key"),
    UniqueConstraint(
        "workflow_id", "kind", "version_no", name="workflow_versions_workflow_kind_no_key"
    ),
    # Test Runs (ticket 46) dedupe their hidden Versions: one test Version per content hash.
    Index(
        "workflow_versions_test_content_hash_key",
        "workflow_id",
        "kind",
        "content_hash",
        unique=True,
        postgresql_where=text("kind = 'test'"),
    ),
    ForeignKeyConstraint(
        ["workspace_id", "workflow_id"],
        ["workflows.workspace_id", "workflows.id"],
        name="workflow_versions_workflow_fkey",
        ondelete="CASCADE",
    ),
)

# Tenant table. One Run of a published Workflow Version. pending_steps counts non-terminal Steps;
# the transaction that takes it to 0 finalizes the Run (ADR-0002). Lineage and parent columns are
# filled by later tickets (replay, rerun, child Runs).
runs = Table(
    "runs",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "workspace_id",
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("workflow_id", UUID(as_uuid=True), nullable=False),
    Column("workflow_version_id", UUID(as_uuid=True), nullable=False),
    Column(
        "status",
        Text,
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')",
            name="runs_status_check",
        ),
        nullable=False,
    ),
    Column("failure_reason", Text, nullable=True),
    Column(
        "trigger_kind",
        Text,
        CheckConstraint(
            "trigger_kind IN ('manual', 'webhook', 'cron', 'poll', 'error_workflow', 'child', "
            "'test', 'replay', 'rerun')",
            name="runs_trigger_kind_check",
        ),
        nullable=False,
    ),
    Column("trigger_payload", JSONB, nullable=False),
    Column("idempotency_key", Text, nullable=True),
    # sha256 hex of the raw webhook body (migration 0013). Tells a same-body repeat from a reuse.
    Column("idempotency_body_hash", Text, nullable=True),
    Column("lineage_id", UUID(as_uuid=True), nullable=False),
    Column("replay_of_run_id", UUID(as_uuid=True), nullable=True),
    Column("rerun_of_run_id", UUID(as_uuid=True), nullable=True),
    # The Node keys a Replay starts from (migration 0021). Stored so a queued Replay plans its
    # Steps the same way when Admission starts it.
    Column("replay_points", JSONB, nullable=True),
    Column("parent_run_id", UUID(as_uuid=True), nullable=True),
    Column("parent_step_id", UUID(as_uuid=True), nullable=True),
    Column("item_index", Integer, nullable=True),
    Column("depth", Integer, nullable=False, server_default=text("0")),
    Column(
        "pending_steps",
        Integer,
        CheckConstraint("pending_steps >= 0", name="runs_pending_steps_check"),
        nullable=False,
        server_default=text("0"),
    ),
    Column(
        "unhandled_failures",
        Integer,
        CheckConstraint("unhandled_failures >= 0", name="runs_unhandled_failures_check"),
        nullable=False,
        server_default=text("0"),
    ),
    # NULL while queued: the deadline starts at Admission (migration 0016). A Run cancelled while
    # queued keeps it NULL (migration 0022).
    Column("deadline_at", TIMESTAMP(timezone=True), nullable=True),
    Column("output", JSONB, nullable=True),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    Column("started_at", TIMESTAMP(timezone=True), nullable=True),
    Column("finished_at", TIMESTAMP(timezone=True), nullable=True),
    # Last run_events.seq handed out for this Run. Bumped under the Run row lock (runs/events.py).
    Column("event_seq", BigInteger, nullable=False, server_default=text("0")),
    UniqueConstraint("workspace_id", "id", name="runs_workspace_id_id_key"),
    UniqueConstraint("workflow_id", "idempotency_key", name="runs_workflow_idempotency_key"),
    CheckConstraint(
        "status IN ('queued', 'cancelled') OR deadline_at IS NOT NULL",
        name="runs_deadline_at_check",
    ),
    Index("runs_workspace_id_id_idx", "workspace_id", text("id DESC")),
    Index("runs_workflow_id_status_id_idx", "workflow_id", "status", "id"),
    # The Child Runs of one Sub-workflow or Loop Step, found when the Step resumes (ticket 51).
    Index(
        "runs_parent_step_id_idx",
        "parent_step_id",
        postgresql_where=text("parent_step_id IS NOT NULL"),
    ),
    # The scheduler's timeout scan (engine/scheduler.py): running Runs by deadline (migration 0026).
    Index(
        "runs_deadline_at_idx",
        "deadline_at",
        postgresql_where=text("status = 'running'"),
    ),
    ForeignKeyConstraint(
        ["workspace_id", "workflow_id"],
        ["workflows.workspace_id", "workflows.id"],
        name="runs_workflow_fkey",
        ondelete="CASCADE",
    ),
    ForeignKeyConstraint(
        ["workspace_id", "workflow_version_id"],
        ["workflow_versions.workspace_id", "workflow_versions.id"],
        name="runs_workflow_version_fkey",
        ondelete="CASCADE",
    ),
    ForeignKeyConstraint(
        ["workspace_id", "replay_of_run_id"],
        ["runs.workspace_id", "runs.id"],
        name="runs_replay_of_fkey",
        ondelete="SET NULL (replay_of_run_id)",
    ),
    ForeignKeyConstraint(
        ["workspace_id", "rerun_of_run_id"],
        ["runs.workspace_id", "runs.id"],
        name="runs_rerun_of_fkey",
        ondelete="SET NULL (rerun_of_run_id)",
    ),
    ForeignKeyConstraint(
        ["workspace_id", "parent_run_id"],
        ["runs.workspace_id", "runs.id"],
        name="runs_parent_run_fkey",
        ondelete="CASCADE",
    ),
    ForeignKeyConstraint(
        ["workspace_id", "parent_step_id"],
        ["step_runs.workspace_id", "step_runs.id"],
        name="runs_parent_step_fkey",
        use_alter=True,
        ondelete="CASCADE",
    ),
)

# Tenant table, and the queue (ADR-0001). A Step is claimed by the claim query in engine/queue.py
# and completed under a lease_id fence (ADR-0002).
step_runs = Table(
    "step_runs",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "workspace_id",
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("run_id", UUID(as_uuid=True), nullable=False),
    Column("node_key", Text, nullable=False),
    Column("node_type", Text, nullable=False),
    Column("type_version", Integer, nullable=False),
    Column(
        "status",
        Text,
        CheckConstraint(
            "status IN ('pending', 'queued', 'running', 'waiting', 'succeeded', 'failed', "
            "'skipped', 'upstream_failed', 'cancelled')",
            name="step_runs_status_check",
        ),
        nullable=False,
    ),
    Column(
        "pending_deps",
        Integer,
        CheckConstraint("pending_deps >= 0", name="step_runs_pending_deps_check"),
        nullable=False,
    ),
    Column("edge_states", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("attempt", Integer, nullable=False, server_default=text("0")),
    Column("deferrals", Integer, nullable=False, server_default=text("0")),
    Column("available_at", TIMESTAMP(timezone=True), nullable=True),
    Column("lease_id", UUID(as_uuid=True), nullable=True),
    Column("lease_expires_at", TIMESTAMP(timezone=True), nullable=True),
    Column("claimed_by", Text, nullable=True),
    Column("input", JSONB, nullable=True),
    Column("output", JSONB, nullable=True),
    Column("error", JSONB, nullable=True),
    Column("emitted_port", Text, nullable=True),
    Column("handled", Boolean, nullable=True),
    Column("state", JSONB, nullable=True),
    # The resume the next Attempt receives (ticket 48, migration 0024). Null until a timer wake.
    Column("resume", JSONB, nullable=True),
    # Set when a Run is ended while this Step was running. Its Workspace slot is released by the
    # scheduler (engine/fairness.py), which clears the flag in the same step (ticket 41).
    Column("pending_slot_release", Boolean, nullable=False, server_default=text("false")),
    # A Wait's resume token (ticket 49, migration 0027): the sha256 hex of the token, UNIQUE, the
    # lookup key of POST /hooks/resume/{token}; the time it resumed the Step; and the resume URL,
    # sealed with the keyring while the Step waits (cleared when it leaves waiting).
    Column("resume_token_hash", Text, nullable=True),
    Column("resume_token_used_at", TIMESTAMP(timezone=True), nullable=True),
    Column("resume_url_key_version", Text, nullable=True),
    Column("resume_url_nonce", LargeBinary, nullable=True),
    Column("resume_url_ciphertext", LargeBinary, nullable=True),
    Column("reused_from_step_id", UUID(as_uuid=True), nullable=True),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    Column("started_at", TIMESTAMP(timezone=True), nullable=True),
    Column("finished_at", TIMESTAMP(timezone=True), nullable=True),
    Column("updated_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    UniqueConstraint("workspace_id", "id", name="step_runs_workspace_id_id_key"),
    UniqueConstraint("run_id", "node_key", name="step_runs_run_node_key_key"),
    UniqueConstraint("resume_token_hash", name="step_runs_resume_token_hash_key"),
    Index(
        "step_runs_available_at_idx",
        "available_at",
        postgresql_where=text("status IN ('queued', 'waiting')"),
    ),
    Index(
        "step_runs_lease_expires_at_idx",
        "lease_expires_at",
        postgresql_where=text("status = 'running'"),
    ),
    # The fair claim probes one Workspace's due Steps and lapsed leases (engine/queue.py).
    Index(
        "step_runs_workspace_available_at_idx",
        "workspace_id",
        "available_at",
        postgresql_where=text("status IN ('queued', 'waiting')"),
    ),
    Index(
        "step_runs_workspace_lease_expires_at_idx",
        "workspace_id",
        "lease_expires_at",
        postgresql_where=text("status = 'running'"),
    ),
    ForeignKeyConstraint(
        ["workspace_id", "run_id"],
        ["runs.workspace_id", "runs.id"],
        name="step_runs_run_fkey",
        ondelete="CASCADE",
    ),
    ForeignKeyConstraint(
        ["workspace_id", "reused_from_step_id"],
        ["step_runs.workspace_id", "step_runs.id"],
        name="step_runs_reused_from_fkey",
        ondelete="SET NULL (reused_from_step_id)",
    ),
)

# Tenant table. One row per Attempt; attempt_no is unique per Step.
step_attempts = Table(
    "step_attempts",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "workspace_id",
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("step_id", UUID(as_uuid=True), nullable=False),
    Column("run_id", UUID(as_uuid=True), nullable=False),
    Column("attempt_no", Integer, nullable=False),
    Column("started_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    Column("finished_at", TIMESTAMP(timezone=True), nullable=True),
    Column(
        "outcome",
        Text,
        CheckConstraint(
            "outcome IN ('succeeded', 'failed', 'retry_scheduled', 'lease_expired', 'suspended', "
            "'cancelled', 'timeout')",
            name="step_attempts_outcome_check",
        ),
        nullable=True,
    ),
    Column("error_class", Text, nullable=True),
    Column("message", Text, nullable=True),
    UniqueConstraint("workspace_id", "id", name="step_attempts_workspace_id_id_key"),
    UniqueConstraint("step_id", "attempt_no", name="step_attempts_step_attempt_no_key"),
    ForeignKeyConstraint(
        ["workspace_id", "step_id"],
        ["step_runs.workspace_id", "step_runs.id"],
        name="step_attempts_step_fkey",
        ondelete="CASCADE",
    ),
    ForeignKeyConstraint(
        ["workspace_id", "run_id"],
        ["runs.workspace_id", "runs.id"],
        name="step_attempts_run_fkey",
        ondelete="CASCADE",
    ),
)

# Tenant table, append-only (a BEFORE UPDATE trigger from migration 0012 rejects UPDATE). One row
# per Run event: the Run timeline and the SSE source. seq is per Run and is the SSE id and the
# timeline cursor. It is allocated under the Run row lock, so it follows commit order.
run_events = Table(
    "run_events",
    metadata,
    Column(
        "workspace_id",
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("run_id", UUID(as_uuid=True), nullable=False),
    Column(
        "seq", BigInteger, CheckConstraint("seq > 0", name="run_events_seq_check"), nullable=False
    ),
    Column("id", UUID(as_uuid=True), nullable=False),
    Column(
        "kind",
        Text,
        CheckConstraint(
            "kind IN ('run_status', 'step_status', 'log')", name="run_events_kind_check"
        ),
        nullable=False,
    ),
    Column("step_id", UUID(as_uuid=True), nullable=True),
    Column("node_key", Text, nullable=True),
    Column("attempt", Integer, nullable=True),
    Column("data", JSONB, nullable=False),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    PrimaryKeyConstraint("run_id", "seq", name="run_events_pkey"),
    UniqueConstraint("workspace_id", "id", name="run_events_workspace_id_id_key"),
    Index("run_events_workspace_id_run_id_idx", "workspace_id", "run_id"),
    ForeignKeyConstraint(
        ["workspace_id", "run_id"],
        ["runs.workspace_id", "runs.id"],
        name="run_events_run_fkey",
        ondelete="CASCADE",
    ),
)


# Tenant table (ticket 50). One row per Approval Step's suspend: the request an editor decides
# through POST /approvals/{id}/decision. `status` leaves 'pending' once, by a decision or by the
# timeout. The waiting Step is step_id, so a Step has at most one approval. The pending list reads
# only approvals whose Step is still waiting.
approvals = Table(
    "approvals",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "workspace_id",
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("run_id", UUID(as_uuid=True), nullable=False),
    Column("step_id", UUID(as_uuid=True), nullable=False),
    Column("node_key", Text, nullable=False),
    Column("workflow_id", UUID(as_uuid=True), nullable=False),
    Column("message", Text, nullable=True),
    Column("status", Text, nullable=False),
    Column(
        "decided_by",
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    ),
    Column("comment", Text, nullable=True),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    Column("decided_at", TIMESTAMP(timezone=True), nullable=True),
    CheckConstraint(
        "status IN ('pending', 'approved', 'rejected', 'timed_out')",
        name="approvals_status_check",
    ),
    CheckConstraint(
        "comment IS NULL OR char_length(comment) <= 2000",
        name="approvals_comment_check",
    ),
    UniqueConstraint("workspace_id", "id", name="approvals_workspace_id_id_key"),
    UniqueConstraint("workspace_id", "step_id", name="approvals_workspace_id_step_id_key"),
    Index("approvals_workspace_id_id_idx", "workspace_id", text("id DESC")),
    ForeignKeyConstraint(
        ["workspace_id", "run_id"],
        ["runs.workspace_id", "runs.id"],
        name="approvals_run_fkey",
        ondelete="CASCADE",
    ),
    ForeignKeyConstraint(
        ["workspace_id", "step_id"],
        ["step_runs.workspace_id", "step_runs.id"],
        name="approvals_step_fkey",
        ondelete="CASCADE",
    ),
    ForeignKeyConstraint(
        ["workspace_id", "workflow_id"],
        ["workflows.workspace_id", "workflows.id"],
        name="approvals_workflow_fkey",
    ),
)


# Tenant table. A Trigger starts Runs of one Workflow: kind 'webhook' (migration 0013) or 'cron'
# (migration 0030). webhook_token is the URL capability in /hooks/{token}; it is UNIQUE and looked
# up through the SELECT-only webhook_token_lookup policy (migration 0013), so intake finds the row
# before the Workspace is known. next_fire_at is the next instant a cron Trigger fires (UTC),
# NULL for other kinds. The scheduler finds due cron Triggers through the partial index below.
triggers = Table(
    "triggers",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "workspace_id",
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("workflow_id", UUID(as_uuid=True), nullable=False),
    Column(
        "kind",
        Text,
        CheckConstraint("kind IN ('webhook', 'cron', 'poll')", name="triggers_kind_check"),
        nullable=False,
    ),
    Column("config", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("webhook_token", Text, nullable=True, unique=True),
    Column("next_fire_at", TIMESTAMP(timezone=True), nullable=True),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    Column("updated_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    # Polling state (migration 0035). baseline_done is false until the first successful poll
    # after the Trigger is enabled or its request changes. consecutive_failures counts failed polls
    # since the last success. disabled_reason is set when the Trigger is disabled (NULL otherwise).
    Column("baseline_done", Boolean, nullable=False, server_default=text("false")),
    # Counts each Baseline reset. A poll Job's dedupe key includes it, so a reset back to an
    # instant that already has a poll Job still enqueues its poll.
    Column("poll_generation", BigInteger, nullable=False, server_default=text("0")),
    Column(
        "consecutive_failures",
        Integer,
        CheckConstraint("consecutive_failures >= 0", name="triggers_consecutive_failures_check"),
        nullable=False,
        server_default=text("0"),
    ),
    Column("disabled_at", TIMESTAMP(timezone=True), nullable=True),
    Column("disabled_reason", Text, nullable=True),
    CheckConstraint(
        "(kind = 'webhook') = (webhook_token IS NOT NULL)",
        name="triggers_webhook_token_check",
    ),
    CheckConstraint(
        "kind IN ('cron', 'poll') OR next_fire_at IS NULL",
        name="triggers_next_fire_at_check",
    ),
    CheckConstraint(
        "disabled_at IS NULL OR (kind = 'poll' AND next_fire_at IS NULL)",
        name="triggers_disabled_check",
    ),
    UniqueConstraint("workspace_id", "id", name="triggers_workspace_id_id_key"),
    ForeignKeyConstraint(
        ["workspace_id", "workflow_id"],
        ["workflows.workspace_id", "workflows.id"],
        name="triggers_workflow_fkey",
        ondelete="CASCADE",
    ),
    Index("triggers_cron_due_idx", "next_fire_at", postgresql_where=text("kind = 'cron'")),
    Index("triggers_poll_due_idx", "next_fire_at", postgresql_where=text("kind = 'poll'")),
)

# Tenant table (migration 0035, ticket 54). The seen-set of a polling Trigger: one row per item
# key that has started a Run (or was recorded by the Baseline). The primary key makes
# INSERT ... ON CONFLICT DO NOTHING the membership test. key_hash is sha256 of the canonical key.
# Rows older than 30 days, or beyond the newest 10,000 of a Trigger, are pruned by the prune Job.
poll_seen_keys = Table(
    "poll_seen_keys",
    metadata,
    Column("id", UUID(as_uuid=True), nullable=False, server_default=text("gen_random_uuid()")),
    Column(
        "workspace_id",
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("trigger_id", UUID(as_uuid=True), nullable=False),
    Column(
        "key_hash",
        Text,
        CheckConstraint("char_length(key_hash) = 64", name="poll_seen_keys_key_hash_check"),
        nullable=False,
    ),
    Column("first_seen_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    PrimaryKeyConstraint("trigger_id", "key_hash", name="poll_seen_keys_pkey"),
    UniqueConstraint("workspace_id", "id", name="poll_seen_keys_workspace_id_id_key"),
    ForeignKeyConstraint(
        ["workspace_id", "trigger_id"],
        ["triggers.workspace_id", "triggers.id"],
        name="poll_seen_keys_trigger_fkey",
        ondelete="CASCADE",
    ),
    Index("poll_seen_keys_trigger_first_seen_idx", "trigger_id", text("first_seen_at DESC")),
)


# Tenant table (migration 0015). One row per Workspace, metric and window; the counter for a
# daily quota is bumped with an upsert. The daily window starts at UTC midnight.
usage_counters = Table(
    "usage_counters",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "workspace_id",
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("metric", Text, nullable=False),
    Column("window_start", TIMESTAMP(timezone=True), nullable=False),
    Column("count", Integer, nullable=False, server_default=text("0")),
    CheckConstraint("count >= 0", name="usage_counters_count_check"),
    UniqueConstraint("workspace_id", "metric", "window_start", name="usage_counters_window_key"),
    UniqueConstraint("workspace_id", "id", name="usage_counters_workspace_id_id_key"),
)

# Tenant table (migration 0018, ticket 38). One token bucket per Workspace and bucket key (a Node
# type's rate_limit_key, or webhook:<trigger id>). The refill is computed from updated_at, the
# time of the last grant, in SQL (infra/rate_limits.py). A denied take writes nothing.
rate_limit_buckets = Table(
    "rate_limit_buckets",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "workspace_id",
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("bucket_key", Text, nullable=False),
    Column("tokens", Float, nullable=False),
    Column(
        "updated_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("app_now()")
    ),
    CheckConstraint("tokens >= 0", name="rate_limit_buckets_tokens_check"),
    UniqueConstraint("workspace_id", "bucket_key", name="rate_limit_buckets_key"),
    UniqueConstraint("workspace_id", "id", name="rate_limit_buckets_workspace_id_id_key"),
)

# Tenant table (migration 0019). The record of a non-idempotent action (an email send), keyed on the
# Lineage key. `pending` is written before the action and `done` (with its result) after it.
side_effects = Table(
    "side_effects",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "workspace_id",
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("key", Text, nullable=False),
    Column("kind", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("result", JSONB, nullable=True),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    Column("updated_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    CheckConstraint("status IN ('pending', 'done')", name="side_effects_status_check"),
    UniqueConstraint("workspace_id", "key", name="side_effects_workspace_id_key_key"),
    UniqueConstraint("workspace_id", "id", name="side_effects_workspace_id_id_key"),
)

# Global table (migration 0019): the platform-wide email budget per UTC day. Not a tenant table.
platform_usage_counters = Table(
    "platform_usage_counters",
    metadata,
    Column("metric", Text, nullable=False),
    Column("window_start", TIMESTAMP(timezone=True), nullable=False),
    Column("count", Integer, nullable=False, server_default=text("0")),
    CheckConstraint("count >= 0", name="platform_usage_counters_count_check"),
    PrimaryKeyConstraint("metric", "window_start", name="platform_usage_counters_pkey"),
)

# Global table (migration 0023): system Jobs, the queue that Steps are drained ahead of. Not a
# tenant table: system work spans Workspaces. workspace_id is set only for a Job about one
# Workspace. dedupe_key makes an hourly singleton (`prune:<hour>`) insert once (ADR-0004).
jobs = Table(
    "jobs",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("kind", Text, nullable=False),
    Column("payload", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column(
        "status",
        Text,
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')", name="jobs_status_check"
        ),
        nullable=False,
    ),
    Column("available_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    Column("lease_id", UUID(as_uuid=True), nullable=True),
    Column("lease_expires_at", TIMESTAMP(timezone=True), nullable=True),
    Column("claimed_by", Text, nullable=True),
    Column(
        "attempt",
        Integer,
        CheckConstraint("attempt >= 0", name="jobs_attempt_check"),
        nullable=False,
        server_default=text("0"),
    ),
    Column("error", Text, nullable=True),
    Column("dedupe_key", Text, nullable=True),
    Column(
        "workspace_id",
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=True,
    ),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    Column("finished_at", TIMESTAMP(timezone=True), nullable=True),
    UniqueConstraint("dedupe_key", name="jobs_dedupe_key_key"),
    Index(
        "jobs_available_at_idx",
        "available_at",
        postgresql_where=text("status = 'queued'"),
    ),
    Index(
        "jobs_lease_expires_at_idx",
        "lease_expires_at",
        postgresql_where=text("status = 'running'"),
    ),
)

# Global table (migration 0023): a small key/value row set. The space guard keeps its database
# size measurement here, so requests do not measure per call (infra/storage.py).
system_state = Table(
    "system_state",
    metadata,
    Column("key", Text, primary_key=True),
    Column("value", JSONB, nullable=False),
    Column("updated_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
)

# Tenant table. The secret is AES-256-GCM (infra/crypto.py). key_version names the keyring key
# that encrypted it, and the AAD is workspace_id || id. Plaintext never leaves the server.
credentials = Table(
    "credentials",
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
        CheckConstraint("char_length(name) BETWEEN 1 AND 100", name="credentials_name_check"),
        nullable=False,
    ),
    Column(
        "kind",
        Text,
        CheckConstraint(
            "kind IN ('bearer', 'header', 'basic', 'query', 'discord_webhook')",
            name="credentials_kind_check",
        ),
        nullable=False,
    ),
    Column("key_version", Text, nullable=False),
    Column("nonce", BYTEA, nullable=False),
    Column("ciphertext", BYTEA, nullable=False),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    Column("updated_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
    UniqueConstraint("workspace_id", "id", name="credentials_workspace_id_id_key"),
    UniqueConstraint("workspace_id", "name", name="credentials_workspace_id_name_key"),
)

# Global table with one row: the encryption canary (infra/crypto.py verify_canary). Holds no
# tenant data, so it is allowlisted in tests/tenancy/registry.py.
crypto_canary = Table(
    "crypto_canary",
    metadata,
    Column(
        "id",
        SmallInteger,
        CheckConstraint("id = 1", name="crypto_canary_id_check"),
        primary_key=True,
    ),
    Column("key_version", Text, nullable=False),
    Column("nonce", BYTEA, nullable=False),
    Column("ciphertext", BYTEA, nullable=False),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=APP_NOW),
)
