"""Loop Node (ticket 52).

The Loop Node needs no schema change: its progress is the Child Runs (`parent_step_id`,
`item_index`) and the Step's `state` (the items, the input and the settings). This revision keeps
its slot in the chain.

Revision ID: 0034_loop_node
Revises: 0033_fair_scheduling
Create Date: 2026-12-06

"""

from collections.abc import Sequence

revision: str = "0034_loop_node"
down_revision: str | None = "0033_fair_scheduling"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
