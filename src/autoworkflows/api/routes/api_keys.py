"""API keys: create (shown once), list without secrets, and revoke. Owners only, from a session.

A key can never manage keys. Its role is editor or viewer, and a key-authenticated caller is
refused here even if it somehow held the owner role.
"""

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import insert, select, update

from autoworkflows.api.context import RequestContext, RequestContextDep, new_api_key
from autoworkflows.api.deps import EngineDep
from autoworkflows.api.pagination import DEFAULT_LIMIT, CursorParam, LimitParam, page
from autoworkflows.api.problems import ProblemError
from autoworkflows.infra.audit import write_audit
from autoworkflows.infra.auth import hash_token
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import APP_NOW, api_keys
from autoworkflows.infra.tenancy import tenant_transaction

router = APIRouter(tags=["api-keys"])

Name = Annotated[str, Field(min_length=1, max_length=100)]
KeyRole = Literal["editor", "viewer"]

_LIST_COLUMNS = (
    api_keys.c.id,
    api_keys.c.name,
    api_keys.c.prefix,
    api_keys.c.role,
    api_keys.c.created_at,
    api_keys.c.last_used_at,
    api_keys.c.revoked_at,
)


class ApiKeyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    role: KeyRole


def _require_owner_session(ctx: RequestContext) -> None:
    """Owner role, from a session. API keys cannot manage API keys."""
    if ctx.api_key_id is not None or not ctx.is_owner:
        raise ProblemError(403, "forbidden", "This action needs the owner role in a session")


@router.post("/api-keys", status_code=201)
async def create_api_key(
    body: ApiKeyCreate,
    ctx: RequestContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    _require_owner_session(ctx)
    key, prefix = new_api_key()
    key_id = new_id()
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        row = (
            (
                await conn.execute(
                    insert(api_keys)
                    .values(
                        id=key_id,
                        workspace_id=ctx.workspace_id,
                        name=body.name,
                        prefix=prefix,
                        secret_hash=hash_token(key),
                        role=body.role,
                        created_by=ctx.user_id,
                    )
                    .returning(
                        api_keys.c.id,
                        api_keys.c.name,
                        api_keys.c.prefix,
                        api_keys.c.role,
                        api_keys.c.created_at,
                    )
                )
            )
            .mappings()
            .one()
        )
        await write_audit(
            conn,
            workspace_id=ctx.workspace_id,
            actor_user_id=ctx.user_id,
            actor_api_key_id=None,
            action="api_key.created",
            target_type="api_key",
            target_id=str(key_id),
            diff={"name": body.name, "role": body.role},
        )
    # The full key leaves the server only in this response. It is never stored or listed.
    return {**dict(row), "key": key}


@router.get("/api-keys")
async def list_api_keys(
    ctx: RequestContextDep,
    engine: EngineDep,
    cursor: CursorParam = None,
    limit: LimitParam = DEFAULT_LIMIT,
) -> dict[str, Any]:
    _require_owner_session(ctx)
    query = select(*_LIST_COLUMNS).order_by(api_keys.c.id.desc()).limit(limit + 1)
    if cursor is not None:
        query = query.where(api_keys.c.id < cursor)
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        rows = [dict(row) for row in (await conn.execute(query)).mappings().all()]
    return page(rows, limit, lambda row: row["id"])


@router.delete("/api-keys/{key_id}", status_code=204)
async def revoke_api_key(
    key_id: uuid.UUID,
    ctx: RequestContextDep,
    engine: EngineDep,
) -> Response:
    _require_owner_session(ctx)
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        row = (
            await conn.execute(
                select(api_keys.c.id, api_keys.c.revoked_at)
                .where(api_keys.c.id == key_id)
                .with_for_update()
            )
        ).one_or_none()
        if row is None:
            raise ProblemError(404, "not_found", "API key not found")
        # Revoking twice is a no-op: no second write and no second audit entry.
        if row.revoked_at is None:
            await conn.execute(
                update(api_keys).where(api_keys.c.id == key_id).values(revoked_at=APP_NOW)
            )
            await write_audit(
                conn,
                workspace_id=ctx.workspace_id,
                actor_user_id=ctx.user_id,
                actor_api_key_id=None,
                action="api_key.revoked",
                target_type="api_key",
                target_id=str(key_id),
                diff={},
            )
    return Response(status_code=204)
