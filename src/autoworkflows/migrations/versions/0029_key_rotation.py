"""Key rotation job (ticket 33).

No schema change. `credentials.key_version` and the nonce already exist, and the
`reencrypt_credentials` Job uses the `jobs` table as it is. The revision stays in the chain so
the head assertion in tests/test_migrations.py and the revision ids stay stable.

Revision ID: 0029_key_rotation
Revises: 0028_child_runs
Create Date: 2026-12-06

"""

from collections.abc import Sequence

revision: str = "0029_key_rotation"
down_revision: str | None = "0028_child_runs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
