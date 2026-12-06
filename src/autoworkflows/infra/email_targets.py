"""Who an email may be sent to on behalf of a Workspace (spec "Passwords and accounts").

A Guest Workspace is never an email target, and an owner's address counts only once it is
verified. The Email Node uses this, so a guest's flow cannot send mail.
"""

import uuid

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.infra.schema import memberships, users, workspaces


class NoSendTarget(Exception):
    """The Workspace has no address to send to. `code` is the Step's error class."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


async def require_send_target(conn: AsyncConnection, workspace_id: uuid.UUID) -> str:
    """The verified email of the Workspace owner. Raises NoSendTarget otherwise.

    Run inside `tenant_transaction` for `workspace_id`: the Workspace and membership rows are
    tenant-scoped under RLS. A guest Workspace refuses with `email_guest_workspace`; a Workspace
    with no owner, or an owner whose address is not verified, refuses with `email_unverified`.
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
    if row is not None and (row.kind == "guest" or row.is_guest):
        raise NoSendTarget("email_guest_workspace", "a guest Workspace cannot send email")
    if row is None or row.email_verified_at is None or row.email is None:
        raise NoSendTarget(
            "email_unverified", "the Workspace owner's email address is not verified"
        )
    return str(row.email)


async def verified_send_target(conn: AsyncConnection, workspace_id: uuid.UUID) -> str | None:
    """The verified email of the Workspace owner, or None (see require_send_target)."""
    try:
        return await require_send_target(conn, workspace_id)
    except NoSendTarget:
        return None
