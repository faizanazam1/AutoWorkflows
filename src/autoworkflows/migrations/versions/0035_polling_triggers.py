"""Polling Trigger (ticket 54).

A polling Trigger (`triggers.kind = 'poll'`) keeps its next poll instant in `next_fire_at`, like a
cron Trigger. The poll state lives on the Trigger: `baseline_done`, `consecutive_failures`, and the
`disabled_at` / `disabled_reason` pair set after ten consecutive failures. `next_fire_at` may now be
set for kind 'poll' as well as 'cron', and is NULL while a poll Trigger is disabled.

`poll_seen_keys` is the seen-set: one row per item key of a poll Trigger. Its primary key makes
insert-on-conflict the membership test, and the prune Job trims it by age and by count.

Revision ID: 0035_polling_triggers
Revises: 0034_loop_node
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from autoworkflows.migrations.helpers import enable_tenant_rls

revision: str = "0035_polling_triggers"
down_revision: str | None = "0034_loop_node"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "triggers",
        sa.Column("baseline_done", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column(
        "triggers",
        sa.Column("poll_generation", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.add_column(
        "triggers",
        sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_check_constraint(
        "triggers_consecutive_failures_check",
        "triggers",
        "consecutive_failures >= 0",
    )
    op.add_column(
        "triggers",
        sa.Column("disabled_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
    )
    op.add_column("triggers", sa.Column("disabled_reason", sa.Text(), nullable=True))
    op.drop_constraint("triggers_next_fire_at_check", "triggers", type_="check")
    op.create_check_constraint(
        "triggers_next_fire_at_check",
        "triggers",
        "kind IN ('cron', 'poll') OR next_fire_at IS NULL",
    )
    op.create_check_constraint(
        "triggers_disabled_check",
        "triggers",
        "disabled_at IS NULL OR (kind = 'poll' AND next_fire_at IS NULL)",
    )
    op.create_index(
        "triggers_poll_due_idx",
        "triggers",
        ["next_fire_at"],
        postgresql_where=sa.text("kind = 'poll'"),
    )

    op.create_table(
        "poll_seen_keys",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("trigger_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("key_hash", sa.Text(), nullable=False),
        sa.Column(
            "first_seen_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("app_now()"),
        ),
        sa.CheckConstraint("char_length(key_hash) = 64", name="poll_seen_keys_key_hash_check"),
        sa.PrimaryKeyConstraint("trigger_id", "key_hash", name="poll_seen_keys_pkey"),
        sa.UniqueConstraint("workspace_id", "id", name="poll_seen_keys_workspace_id_id_key"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "trigger_id"],
            ["triggers.workspace_id", "triggers.id"],
            name="poll_seen_keys_trigger_fkey",
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "poll_seen_keys_trigger_first_seen_idx",
        "poll_seen_keys",
        ["trigger_id", sa.text("first_seen_at DESC")],
    )
    enable_tenant_rls("poll_seen_keys")


def downgrade() -> None:
    op.drop_table("poll_seen_keys")
    op.drop_index("triggers_poll_due_idx", table_name="triggers")
    op.drop_constraint("triggers_disabled_check", "triggers", type_="check")
    op.drop_constraint("triggers_next_fire_at_check", "triggers", type_="check")
    op.create_check_constraint(
        "triggers_next_fire_at_check",
        "triggers",
        "kind = 'cron' OR next_fire_at IS NULL",
    )
    op.drop_column("triggers", "disabled_reason")
    op.drop_column("triggers", "disabled_at")
    op.drop_constraint("triggers_consecutive_failures_check", "triggers", type_="check")
    op.drop_column("triggers", "consecutive_failures")
    op.drop_column("triggers", "poll_generation")
    op.drop_column("triggers", "baseline_done")
