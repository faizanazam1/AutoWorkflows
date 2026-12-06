"""Credentials (tenant table) and the encryption canary (global table).

A credential holds one API secret, encrypted with AES-256-GCM (infra/crypto.py). The row stores
key_version (which key of the SECRET_KEYS keyring encrypted it), a fresh 96-bit nonce, and the
ciphertext. The AAD is workspace_id || credential_id, so a ciphertext copied to another row does
not decrypt. The plaintext is a JSON object whose shape depends on kind (see the API and the
secret models in infra/crypto.py).

crypto_canary is a global table with one row. Startup encrypts a fixed constant with it, or, if
the row exists, decrypts it. A key set that cannot decrypt the canary stops the process before it
serves (spec user story 96). It holds no tenant data, so it is allowlisted in the catalog guard.

Revision ID: 0014_credentials
Revises: 0013_triggers
Create Date: 2026-12-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from autoworkflows.migrations.helpers import enable_tenant_rls

revision: str = "0014_credentials"
down_revision: str | None = "0013_triggers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_NOW = sa.text("app_now()")

CREDENTIAL_KINDS = ("bearer", "header", "basic", "query", "discord_webhook")


def _in_list(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "credentials",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "name",
            sa.Text(),
            sa.CheckConstraint(
                "char_length(name) BETWEEN 1 AND 100", name="credentials_name_check"
            ),
            nullable=False,
        ),
        sa.Column(
            "kind",
            sa.Text(),
            sa.CheckConstraint(_in_list("kind", CREDENTIAL_KINDS), name="credentials_kind_check"),
            nullable=False,
        ),
        sa.Column("key_version", sa.Text(), nullable=False),
        sa.Column("nonce", postgresql.BYTEA(), nullable=False),
        sa.Column("ciphertext", postgresql.BYTEA(), nullable=False),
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
        sa.UniqueConstraint("workspace_id", "id", name="credentials_workspace_id_id_key"),
        sa.UniqueConstraint("workspace_id", "name", name="credentials_workspace_id_name_key"),
    )
    enable_tenant_rls("credentials")

    op.create_table(
        "crypto_canary",
        sa.Column(
            "id",
            sa.SmallInteger(),
            sa.CheckConstraint("id = 1", name="crypto_canary_id_check"),
            primary_key=True,
        ),
        sa.Column("key_version", sa.Text(), nullable=False),
        sa.Column("nonce", postgresql.BYTEA(), nullable=False),
        sa.Column("ciphertext", postgresql.BYTEA(), nullable=False),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=APP_NOW,
        ),
    )


def downgrade() -> None:
    op.drop_table("crypto_canary")
    op.drop_table("credentials")
