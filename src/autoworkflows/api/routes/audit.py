"""Audit log read API (owner only). RLS limits every read to the caller's Workspace."""

from typing import Any

from fastapi import APIRouter
from sqlalchemy import select

from autoworkflows.api.context import OwnerContextDep
from autoworkflows.api.deps import EngineDep
from autoworkflows.api.pagination import DEFAULT_LIMIT, CursorParam, LimitParam, page
from autoworkflows.infra.schema import audit_log
from autoworkflows.infra.tenancy import tenant_transaction

router = APIRouter(tags=["audit"])

_COLUMNS = (
    audit_log.c.id,
    audit_log.c.actor_user_id,
    audit_log.c.actor_api_key_id,
    audit_log.c.action,
    audit_log.c.target_type,
    audit_log.c.target_id,
    audit_log.c.diff,
    audit_log.c.created_at,
)


@router.get("/audit-log")
async def list_audit_log(
    ctx: OwnerContextDep,
    engine: EngineDep,
    cursor: CursorParam = None,
    limit: LimitParam = DEFAULT_LIMIT,
) -> dict[str, Any]:
    query = select(*_COLUMNS).order_by(audit_log.c.id.desc()).limit(limit + 1)
    if cursor is not None:
        query = query.where(audit_log.c.id < cursor)
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        rows = [row._asdict() for row in (await conn.execute(query)).all()]
    return page(rows, limit, lambda row: row["id"])
