"""Wait-for-webhook resume tokens (ticket 49, spec "Durable waits").

A Wait Step suspends with a one-time resume token. The engine stores only its sha256 hex digest
(`resume_token_hash`, UNIQUE, so one digest names one Step). `resume_token_used_at` records that
the token resumed the Step, so a second call is told apart from an unknown token (409, not 404).

The resume URL itself is needed later, by Steps that run while the Wait is waiting
(`steps.<key>.resume_url`), so the engine keeps it sealed with the keyring (AES-GCM, the same
keyring as credentials), with the Step's identity as AAD. It is cleared once the Step leaves
`waiting`. The three `resume_url_*` columns are that ciphertext.

The lookup at POST /hooks/resume/{token} happens before the Workspace is known, so it uses the
SELECT-only resume_token_lookup policy, keyed on app.resume_token_hash. The same pattern as
webhook_token_lookup (0013) and api_key_lookup (0008). tenant_isolation still guards every other
read and every write.

Revision ID: 0027_wait_tokens
Revises: 0026_run_timeouts
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0027_wait_tokens"
down_revision: str | None = "0026_run_timeouts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("step_runs", sa.Column("resume_token_hash", sa.Text(), nullable=True))
    op.create_unique_constraint(
        "step_runs_resume_token_hash_key", "step_runs", ["resume_token_hash"]
    )
    op.add_column(
        "step_runs",
        sa.Column("resume_token_used_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
    )
    op.add_column("step_runs", sa.Column("resume_url_key_version", sa.Text(), nullable=True))
    op.add_column("step_runs", sa.Column("resume_url_nonce", sa.LargeBinary(), nullable=True))
    op.add_column("step_runs", sa.Column("resume_url_ciphertext", sa.LargeBinary(), nullable=True))
    # Intake lookup by hash, before the Workspace is known. SELECT-only, and it matches only the
    # digest the caller set. Policies are OR-ed, so tenant_isolation is unchanged.
    op.execute(
        "CREATE POLICY resume_token_lookup ON step_runs FOR SELECT "
        "USING (resume_token_hash = NULLIF(current_setting('app.resume_token_hash', true), ''))"
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS resume_token_lookup ON step_runs")
    op.drop_column("step_runs", "resume_url_ciphertext")
    op.drop_column("step_runs", "resume_url_nonce")
    op.drop_column("step_runs", "resume_url_key_version")
    op.drop_column("step_runs", "resume_token_used_at")
    op.drop_constraint("step_runs_resume_token_hash_key", "step_runs", type_="unique")
    op.drop_column("step_runs", "resume_token_hash")
