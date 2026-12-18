"""The `resend` Credential kind joins the allowed kinds (ticket 05, Resend as an Email transport).

Revision ID: 0039_resend_kind
Revises: 0038_slack_webhook_kind
Create Date: 2026-12-18

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0039_resend_kind"
down_revision: str | None = "0038_slack_webhook_kind"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = ("bearer", "header", "basic", "query", "discord_webhook", "slack_webhook", "smtp")
NEW_KINDS = (*OLD_KINDS, "resend")


def _kind_check(kinds: Sequence[str]) -> str:
    return "kind IN (" + ", ".join(f"'{kind}'" for kind in kinds) + ")"


def upgrade() -> None:
    op.drop_constraint("credentials_kind_check", "credentials", type_="check")
    op.create_check_constraint("credentials_kind_check", "credentials", _kind_check(NEW_KINDS))


def downgrade() -> None:
    # A resend Credential cannot exist under the old constraint, so it goes with the downgrade.
    op.execute("DELETE FROM credentials WHERE kind = 'resend'")
    op.drop_constraint("credentials_kind_check", "credentials", type_="check")
    op.create_check_constraint("credentials_kind_check", "credentials", _kind_check(OLD_KINDS))
