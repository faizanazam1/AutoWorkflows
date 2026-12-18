"""The AI credential kinds join the allowed kinds (ticket 04, the AI Node).

`anthropic`, `openai`, `gemini` and `openai_compatible` are the four provider credentials the AI
Node reads. Nothing else changes: their secrets are encrypted like every other kind's.

Revision ID: 0041_ai_credential_kinds
Revises: 0040_imap_poll_source

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0041_ai_credential_kinds"
down_revision: str | None = "0040_imap_poll_source"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = (
    "bearer",
    "header",
    "basic",
    "query",
    "discord_webhook",
    "slack_webhook",
    "smtp",
    "telegram_bot",
    "imap",
)
NEW_KINDS = (*OLD_KINDS, "anthropic", "openai", "gemini", "openai_compatible")


def _kind_check(kinds: Sequence[str]) -> str:
    return "kind IN (" + ", ".join(f"'{kind}'" for kind in kinds) + ")"


def upgrade() -> None:
    op.drop_constraint("credentials_kind_check", "credentials", type_="check")
    op.create_check_constraint("credentials_kind_check", "credentials", _kind_check(NEW_KINDS))


def downgrade() -> None:
    # An AI Credential cannot exist under the old constraint, so it goes with the downgrade.
    op.execute(
        "DELETE FROM credentials "
        "WHERE kind IN ('anthropic', 'openai', 'gemini', 'openai_compatible')"
    )
    op.drop_constraint("credentials_kind_check", "credentials", type_="check")
    op.create_check_constraint("credentials_kind_check", "credentials", _kind_check(OLD_KINDS))
