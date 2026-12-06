"""Who an email may be sent to on behalf of a Workspace (spec "Passwords and accounts").

A Guest Workspace is never an email target, and an owner's address counts only once it is
verified. The Email Node uses this, so a guest's flow cannot send mail.
"""

import uuid

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.infra.schema import memberships, users, workspaces


async def verified_send_target(conn: AsyncConnection, workspace_id: uuid.UUID) -> str | None:
    """The verified email of the Workspace owner, or None.

    Run inside `tenant_transaction` for `workspace_id`: the Workspace and membership rows are
    tenant-scoped under RLS. Returns None for a guest Workspace, a Workspace with no owner, and
    an owner whose email is not verified.
    """
    row = (
        await conn.execute(
            select(
                users.c.email,
                users.c.email_verified_at,
                users.c.is_guest,
                workspaces.c.kind,
            )
            .select_from(workspaces)
            .join(
                memberships,
                and_(
                    memberships.c.workspace_id == workspaces.c.id,
                    memberships.c.role == "owner",
                ),
            )
            .join(users, users.c.id == memberships.c.user_id)
            .where(workspaces.c.id == workspace_id)
            .order_by(memberships.c.created_at, memberships.c.id)
            .limit(1)
        )
    ).first()
    if row is None or row.kind == "guest" or row.is_guest:
        return None
    if row.email_verified_at is None or row.email is None:
        return None
    return str(row.email)
