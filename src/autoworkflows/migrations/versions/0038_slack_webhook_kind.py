"""The `slack_webhook` Credential kind joins the allowed kinds (ticket 02, Slack Node).

Revision ID: 0038_slack_webhook_kind
Revises: 0037_remove_hosted_limits
Create Date: 2026-12-18

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0038_slack_webhook_kind"
down_revision: str | None = "0037_remove_hosted_limits"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = ("bearer", "header", "basic", "query", "discord_webhook", "smtp")
NEW_KINDS = (*OLD_KINDS, "slack_webhook")


def _kind_check(kinds: Sequence[str]) -> str:
    return "kind IN (" + ", ".join(f"'{kind}'" for kind in kinds) + ")"


def upgrade() -> None:
    op.drop_constraint("credentials_kind_check", "credentials", type_="check")
    op.create_check_constraint("credentials_kind_check", "credentials", _kind_check(NEW_KINDS))


def downgrade() -> None:
    # A slack_webhook Credential cannot exist under the old constraint, so it goes with the
    # downgrade.
    op.execute("DELETE FROM credentials WHERE kind = 'slack_webhook'")
    op.drop_constraint("credentials_kind_check", "credentials", type_="check")
    op.create_check_constraint("credentials_kind_check", "credentials", _kind_check(OLD_KINDS))
