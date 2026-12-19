"""The IMAP source of the polling Trigger (ticket 08, spec "Triggers").

- `triggers.poll_state` (JSONB, nullable) holds per-source state of a polling Trigger. The IMAP
  source stores the mailbox's UIDVALIDITY there; a change of it starts a new Baseline. Existing
  Triggers have NULL, which is the state of an HTTP source.
- The `imap` Credential kind joins the allowed kinds.

Revision ID: 0040_imap_poll_source
Revises: 0039_telegram_bot_kind
Create Date: 2026-12-18

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0040_imap_poll_source"
down_revision: str | None = "0039_telegram_bot_kind"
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
)
NEW_KINDS = (*OLD_KINDS, "imap")


def _kind_check(kinds: Sequence[str]) -> str:
    return "kind IN (" + ", ".join(f"'{kind}'" for kind in kinds) + ")"


def upgrade() -> None:
    op.add_column("triggers", sa.Column("poll_state", JSONB(), nullable=True))
    op.drop_constraint("credentials_kind_check", "credentials", type_="check")
    op.create_check_constraint("credentials_kind_check", "credentials", _kind_check(NEW_KINDS))


def downgrade() -> None:
    # An imap Credential cannot exist under the old constraint, so it goes with the downgrade.
    op.execute("DELETE FROM credentials WHERE kind = 'imap'")
    op.drop_constraint("credentials_kind_check", "credentials", type_="check")
    op.create_check_constraint("credentials_kind_check", "credentials", _kind_check(OLD_KINDS))
    op.drop_column("triggers", "poll_state")
