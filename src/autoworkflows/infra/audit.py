"""Audit log writes and diff summaries.

write_audit runs on the caller's connection, so the audit row commits or rolls back together
with the change it records. Callers must pass JSON-serialisable values in `diff`.
"""

import uuid
from typing import Any

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import audit_log

# The actor of local mode: the one local owner (ADR-0012). On the hosted preview with Cloudflare
# Access the actor is the person's email instead (ADR-0017). Defined here so infra does not import
# the api package.
LOCAL_ACTOR = "local"


async def write_audit(
    conn: AsyncConnection,
    *,
    workspace_id: uuid.UUID,
    actor: str,
    action: str,
    target_type: str,
    target_id: str | None,
    diff: dict[str, Any],
) -> None:
    await conn.execute(
        insert(audit_log).values(
            id=new_id(),
            workspace_id=workspace_id,
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            diff=diff,
        )
    )


def diff_summary(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Return {field: {"from": old, "to": new}} for each field whose value changed.

    A field missing on one side counts as None. Unchanged fields are left out.
    """
    summary: dict[str, Any] = {}
    for field in before.keys() | after.keys():
        old = before.get(field)
        new = after.get(field)
        if old != new:
            summary[field] = {"from": old, "to": new}
    return summary
