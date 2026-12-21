"""Per-Workspace count quotas in the API (ADR-0018): Workflows and Credentials.

The limits come from the QUOTA_MAX_* settings; unset means no limit, the local default. A check
takes a transaction-level advisory lock on the Workspace and the counted thing first, so two
concurrent creates cannot both take the last place. It runs in the caller's transaction, before
its insert.
"""

import uuid
from typing import Any

from fastapi import Request
from sqlalchemy import Table, func, select, text
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.api.problems import ProblemError
from autoworkflows.infra.schema import credentials, workflows

_LOCK_SQL = text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))")


async def ensure_room(
    conn: AsyncConnection,
    *,
    workspace_id: uuid.UUID,
    table: Table,
    limit: int | None,
    what: str,
    extra: tuple[Any, ...] = (),
) -> None:
    """Raise 409 `quota_exceeded` when the Workspace already holds `limit` rows of `table` (those
    matching `extra`). `what` names them in the message, in the plural."""
    if limit is None:
        return
    await conn.execute(_LOCK_SQL, {"key": f"quota:{table.name}:{workspace_id}"})
    count = (
        await conn.execute(
            select(func.count())
            .select_from(table)
            .where(table.c.workspace_id == workspace_id, *extra)
        )
    ).scalar_one()
    if count >= limit:
        raise ProblemError(
            409,
            "quota_exceeded",
            f"This workspace has reached its limit of {limit} {what}",
            f"Delete or archive some {what} to make room.",
        )


async def ensure_workflow_room(
    conn: AsyncConnection, request: Request, workspace_id: uuid.UUID
) -> None:
    """Refuse a new Workflow when the Workspace holds QUOTA_MAX_WORKFLOWS that are not archived."""
    await ensure_room(
        conn,
        workspace_id=workspace_id,
        table=workflows,
        limit=request.app.state.settings.quota_max_workflows,
        what="workflows",
        extra=(workflows.c.archived_at.is_(None),),
    )


async def ensure_credential_room(
    conn: AsyncConnection, request: Request, workspace_id: uuid.UUID
) -> None:
    """Refuse a new Credential when the Workspace holds QUOTA_MAX_CREDENTIALS."""
    await ensure_room(
        conn,
        workspace_id=workspace_id,
        table=credentials,
        limit=request.app.state.settings.quota_max_credentials,
        what="credentials",
    )
