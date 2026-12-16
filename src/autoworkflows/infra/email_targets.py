"""Where Workflow email goes.

The app has no accounts, so there is no owner address. The recipient is the Workspace setting
`email_to`, a plain address the user sets. Until the SMTP work replaces this module, a Workspace
with no `email_to` has nowhere to send, and the Email Node fails with `email_unverified`
(kept as the error class so Workflows and tests that expect it keep working).
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.infra.schema import workspaces

EMAIL_TO_KEY = "email_to"


class NoSendTarget(Exception):
    """The Workspace has no address to send to. `code` is the Step's error class."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


async def require_send_target(conn: AsyncConnection, workspace_id: uuid.UUID) -> str:
    """The Workspace's `email_to` setting. Raises NoSendTarget when it is not set.

    Run inside `tenant_transaction` for `workspace_id`: the Workspace row is tenant-scoped.
    """
    settings = (
        await conn.execute(select(workspaces.c.settings).where(workspaces.c.id == workspace_id))
    ).scalar_one_or_none()
    address = (settings or {}).get(EMAIL_TO_KEY)
    if not isinstance(address, str) or not address:
        raise NoSendTarget("email_unverified", "the Workspace has no email address to send to")
    return address
