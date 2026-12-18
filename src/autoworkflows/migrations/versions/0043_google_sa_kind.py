"""The google_service_account Credential kind (ticket 07, spec "Secrets").

A service account key file, exchanged for access tokens by the engine (domain/google_jwt.py).
Only the allowed kinds of `credentials_kind_check` change.

Revision ID: 0043_google_sa_kind
Revises: 0042_resend_kind
Create Date: 2026-12-18

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0043_google_sa_kind"
down_revision: str | None = "0042_resend_kind"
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
    "anthropic",
    "openai",
    "gemini",
    "openai_compatible",
    "resend",
)
NEW_KINDS = (*OLD_KINDS, "google_service_account")


def _kind_check(kinds: Sequence[str]) -> str:
    return "kind IN (" + ", ".join(f"'{kind}'" for kind in kinds) + ")"


def upgrade() -> None:
    op.drop_constraint("credentials_kind_check", "credentials", type_="check")
    op.create_check_constraint("credentials_kind_check", "credentials", _kind_check(NEW_KINDS))


def downgrade() -> None:
    # A google_service_account Credential cannot exist under the old constraint, so it goes.
    op.execute("DELETE FROM credentials WHERE kind = 'google_service_account'")
    op.drop_constraint("credentials_kind_check", "credentials", type_="check")
    op.create_check_constraint("credentials_kind_check", "credentials", _kind_check(OLD_KINDS))
