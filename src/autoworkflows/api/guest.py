"""Guest Workspace setup (spec "Auth, API keys and API", Guest Workspace).

`seed_guest_workspace` runs inside the transaction that creates a Guest Workspace. A later ticket
fills it with the sample Workflows. Until then it does nothing.
"""

import uuid

from sqlalchemy.ext.asyncio import AsyncConnection


async def seed_guest_workspace(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    """Hook for sample Workflows. No-op until the seeding ticket lands."""
    return None
