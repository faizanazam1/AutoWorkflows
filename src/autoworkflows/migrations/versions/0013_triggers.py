"""Triggers (tenant table) and the body hash that tells a repeated Idempotency-Key from a reuse.

A Trigger starts Runs of one Workflow. Only kind='webhook' is built now; 'cron' and 'poll' are
allowed by the CHECK so their tickets need no new constraint. A webhook Trigger has a
webhook_token, the URL capability in /hooks/{token}. The token is 32 random bytes, base64url.

The token is stored in plaintext, on purpose. It is a URL capability the author must be able to
view again in the editor, the same as Slack or Zapier webhook URLs. Rotation replaces it at once,
so the old value stops matching. The token column is UNIQUE, and the SELECT-only
webhook_token_lookup policy lets intake find the row before the Workspace is known. That policy
matches only the token the caller set in app.webhook_token, the same pattern as api_key_lookup
(0008).

runs.idempotency_body_hash is the sha256 hex of the raw request body of a webhook Run. Intake
compares it with a repeat's body hash to answer 200 (same body) or 409 (different body).

Revision ID: 0013_triggers
Revises: 0012_run_events
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from autoworkflows.migrations.helpers import enable_tenant_rls

revision: str = "0013_triggers"
down_revision: str | None = "0012_run_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_NOW = sa.text("app_now()")

TRIGGER_KINDS = ("webhook", "cron", "poll")


def _in_list(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "triggers",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("workflow_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "kind",
            sa.Text(),
            sa.CheckConstraint(_in_list("kind", TRIGGER_KINDS), name="triggers_kind_check"),
            nullable=False,
        ),
        sa.Column(
            "config",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("webhook_token", sa.Text(), nullable=True, unique=True),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=APP_NOW,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=APP_NOW,
        ),
        # A webhook Trigger has a token; no other kind does (yet).
        sa.CheckConstraint(
            "(kind = 'webhook') = (webhook_token IS NOT NULL)",
            name="triggers_webhook_token_check",
        ),
        sa.UniqueConstraint("workspace_id", "id", name="triggers_workspace_id_id_key"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "workflow_id"],
            ["workflows.workspace_id", "workflows.id"],
            name="triggers_workflow_fkey",
            ondelete="CASCADE",
        ),
    )
    enable_tenant_rls("triggers")

    # Intake lookup by token, before the Workspace is known. SELECT-only, and it matches only the
    # token the caller set. Policies are OR-ed, so tenant_isolation is unchanged.
    op.execute(
        "CREATE POLICY webhook_token_lookup ON triggers FOR SELECT "
        "USING (webhook_token = NULLIF(current_setting('app.webhook_token', true), ''))"
    )

    op.add_column("runs", sa.Column("idempotency_body_hash", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("runs", "idempotency_body_hash")
    op.execute("DROP POLICY IF EXISTS webhook_token_lookup ON triggers")
    op.drop_table("triggers")
