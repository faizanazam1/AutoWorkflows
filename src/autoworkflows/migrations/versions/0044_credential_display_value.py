"""A plaintext, non-secret display value on each Credential (ticket 11, Credentials page).

The API computes it from the secret when a Credential is created or its secret is replaced
(domain/credentials.py display_value). There is no backfill: the migration has no keyring, so it
cannot read existing secrets. Older Credentials show nothing until their secret is replaced.

Revision ID: 0044_credential_display_value
Revises: 0043_google_sa_kind
Create Date: 2026-12-18

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0044_credential_display_value"
down_revision: str | None = "0043_google_sa_kind"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("credentials", sa.Column("display_value", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("credentials", "display_value")
