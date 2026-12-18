"""The `telegram_bot` Credential kind joins the allowed kinds (outbound integrations, ticket 03).

A Telegram bot token is `{token}` (domain/credentials.py). The credentials table's kind check
lists the allowed kinds, so the list grows by one. Downgrading removes the telegram_bot
Credentials first, since they cannot exist under the old check.

Revision ID: 0039_telegram_bot_kind
Revises: 0038_slack_webhook_kind
Create Date: 2026-12-18

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0039_telegram_bot_kind"
down_revision: str | None = "0038_slack_webhook_kind"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = ("bearer", "header", "basic", "query", "discord_webhook", "slack_webhook", "smtp")
NEW_KINDS = (*OLD_KINDS, "telegram_bot")


def _kind_check(kinds: Sequence[str]) -> str:
    return "kind IN (" + ", ".join(f"'{kind}'" for kind in kinds) + ")"


def upgrade() -> None:
    op.drop_constraint("credentials_kind_check", "credentials", type_="check")
    op.create_check_constraint("credentials_kind_check", "credentials", _kind_check(NEW_KINDS))


def downgrade() -> None:
    op.execute("DELETE FROM credentials WHERE kind = 'telegram_bot'")
    op.drop_constraint("credentials_kind_check", "credentials", type_="check")
    op.create_check_constraint("credentials_kind_check", "credentials", _kind_check(OLD_KINDS))
