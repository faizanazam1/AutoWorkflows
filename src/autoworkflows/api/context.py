"""Who is making a request, and in which Workspace.

`get_request_context` is the single authentication dependency every tenant route uses. It
reads the session cookie (ticket 06). Ticket 09 adds API keys. Tests that need an authenticated
caller can use `app.dependency_overrides[get_request_context]`.
"""

import uuid
from dataclasses import dataclass
from typing import Annotated, Literal

from fastapi import Depends, Request, Response
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.api.problems import ProblemError
from autoworkflows.infra.auth import hash_token, new_raw_token
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import memberships, sessions
from autoworkflows.infra.tenancy import global_transaction, tenant_transaction

Role = Literal["owner", "editor", "viewer"]

SESSION_COOKIE = "aw_session"
# Sessions last 14 days from the last use. The SQL interval and the cookie Max-Age must agree.
SESSION_INTERVAL_SQL = "14 days"
SESSION_MAX_AGE_SECONDS = 14 * 24 * 60 * 60

_APP_NOW_PLUS_TTL = text(f"app_now() + interval '{SESSION_INTERVAL_SQL}'")
_APP_NOW = text("app_now()")


@dataclass(frozen=True)
class RequestContext:
    workspace_id: uuid.UUID
    role: Role
    user_id: uuid.UUID | None = None
    api_key_id: uuid.UUID | None = None

    @property
    def can_edit(self) -> bool:
        return self.role in ("owner", "editor")

    @property
    def is_owner(self) -> bool:
        return self.role == "owner"


def set_session_cookie(response: Response, raw_token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        raw_token,
        max_age=SESSION_MAX_AGE_SECONDS,
        path="/",
        httponly=True,
        secure=True,
        samesite="lax",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, secure=True, samesite="lax")


async def issue_session(conn: AsyncConnection, user_id: uuid.UUID, workspace_id: uuid.UUID) -> str:
    """Insert a sessions row for this Workspace and return the raw cookie token (shown once)."""
    raw = new_raw_token()
    await conn.execute(
        sessions.insert().values(
            id=new_id(),
            token_hash=hash_token(raw),
            user_id=user_id,
            workspace_id=workspace_id,
            expires_at=_APP_NOW_PLUS_TTL,
        )
    )
    return raw


async def get_request_context(request: Request, response: Response) -> RequestContext:
    raw = request.cookies.get(SESSION_COOKIE)
    if not raw:
        raise ProblemError(401, "unauthenticated", "Authentication required")
    engine = request.app.state.engine

    # Renew on use: a live session gets a fresh 14-day expiry. Expired or unknown sessions match
    # no row.
    async with global_transaction(engine) as conn:
        renewed = (
            await conn.execute(
                update(sessions)
                .where(sessions.c.token_hash == hash_token(raw), sessions.c.expires_at > _APP_NOW)
                .values(last_used_at=_APP_NOW, expires_at=_APP_NOW_PLUS_TTL)
                .returning(sessions.c.user_id, sessions.c.workspace_id)
            )
        ).first()
    if renewed is None:
        raise ProblemError(401, "unauthenticated", "Authentication required")
    user_id, workspace_id = renewed.user_id, renewed.workspace_id

    async with tenant_transaction(engine, workspace_id) as conn:
        role = (
            await conn.execute(
                select(memberships.c.role).where(
                    memberships.c.workspace_id == workspace_id,
                    memberships.c.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
    if role is None:
        # The membership was removed after the session was made.
        raise ProblemError(401, "unauthenticated", "Authentication required")

    set_session_cookie(response, raw)
    return RequestContext(workspace_id=workspace_id, role=role, user_id=user_id)


def require_editor(ctx: "RequestContextDep") -> RequestContext:
    if not ctx.can_edit:
        raise ProblemError(403, "forbidden", "This action needs the editor or owner role")
    return ctx


def require_owner(ctx: "RequestContextDep") -> RequestContext:
    if not ctx.is_owner:
        raise ProblemError(403, "forbidden", "This action needs the owner role")
    return ctx


RequestContextDep = Annotated[RequestContext, Depends(get_request_context)]
EditorContextDep = Annotated[RequestContext, Depends(require_editor)]
OwnerContextDep = Annotated[RequestContext, Depends(require_owner)]
