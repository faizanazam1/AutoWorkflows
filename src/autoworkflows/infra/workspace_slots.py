"""Running slots of a Workspace (engine-design.md "Fair scheduling", ticket 41).

`workspaces.running_steps` counts the Steps of the Workspace that are `running`. The claim takes a
slot when it starts a Step from `queued` or `waiting`, and every transaction that moves a Step out
of `running` gives one back through release_running_slots. It lives in infra, not engine, because
`runs` (which ends Runs) needs it too and must not import engine.
"""

import uuid

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.infra.schema import workspaces


async def release_running_slots(
    conn: AsyncConnection, workspace_id: uuid.UUID, count: int = 1
) -> None:
    """Give back `count` running slots of a Workspace: one per Step that left `running`. Every
    caller runs it as the last lock-taking write of its transaction, after the Run and Workflow
    locks, so no other transaction waits on the Workspace row while holding a lock it needs."""
    await conn.execute(
        update(workspaces)
        .where(workspaces.c.id == workspace_id)
        .values(running_steps=workspaces.c.running_steps - count)
    )
