"""Who is making a request, and in which Workspace.

`get_request_context` is the single authentication dependency every tenant route uses. It
reads the session cookie (ticket 06). Ticket 09 adds API keys. Tests that need an authenticated
caller can use `app.dependency_overrides[get_request_context]`.
"""

import hmac
import re
import secrets
import uuid
from dataclasses import dataclass
from typing import Annotated, Literal, cast

from fastapi import Depends, Request, Response
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.api.problems import ProblemError
from autoworkflows.infra.auth import hash_token, new_raw_token
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import api_keys, memberships, sessions, workspaces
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


_API_KEY_HEX = re.compile(r"[0-9a-f]{8}")
AUTH_PATH_PREFIX = "/api/v1/auth/"


def new_api_key() -> tuple[str, str]:
    """Return (full key, prefix). The full key is shown once. Only its sha256 is stored."""
    prefix = secrets.token_hex(4)  # 8 lowercase hex characters, matching _API_KEY_HEX
    return f"aw_live_{prefix}_{secrets.token_urlsafe(32)}", prefix


def parse_api_key(raw: str) -> tuple[str, str] | None:
    """Split `aw_live_<prefix>_<secret>` into (prefix, secret). None if malformed.

    The secret is URL-safe base64, so it may contain `_` and `-`. Split at most three times.
    """
    parts = raw.split("_", 3)
    if len(parts) != 4 or parts[0] != "aw" or parts[1] != "live":
        return None
    prefix, secret = parts[2], parts[3]
    if _API_KEY_HEX.fullmatch(prefix) is None or not secret:
        return None
    return prefix, secret


def _bearer_token(request: Request) -> str | None:
    """The raw Bearer value if an Authorization header is present, else None."""
    header = request.headers.get("authorization")
    if header is None:
        return None
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer":
        return ""
    return token.strip()


async def _authenticate_api_key(request: Request, token: str) -> RequestContext:
    """Authenticate an API key. Every failure gives the same 401, so callers learn nothing."""
    unauthenticated = ProblemError(401, "unauthenticated", "Authentication required")
    if request.url.path.startswith(AUTH_PATH_PREFIX):
        # API keys are for the REST API only. Login, sessions and account routes refuse them.
        raise unauthenticated
    parsed = parse_api_key(token)
    if parsed is None:
        raise unauthenticated
    prefix, _ = parsed
    engine = request.app.state.engine

    # The prefix is the only Workspace-free handle, so it goes through the api_key_lookup policy.
    async with global_transaction(engine) as conn:
        await conn.execute(
            text("SELECT set_config('app.api_key_prefix', :prefix, true)"), {"prefix": prefix}
        )
        row = (
            await conn.execute(
                select(
                    api_keys.c.id,
                    api_keys.c.workspace_id,
                    api_keys.c.role,
                    api_keys.c.secret_hash,
                    api_keys.c.revoked_at,
                ).where(api_keys.c.prefix == prefix)
            )
        ).one_or_none()
    if row is None or row.revoked_at is not None:
        raise unauthenticated
    if not hmac.compare_digest(row.secret_hash, hash_token(token)):
        raise unauthenticated

    async with tenant_transaction(engine, row.workspace_id) as conn:
        await conn.execute(
            update(api_keys).where(api_keys.c.id == row.id).values(last_used_at=_APP_NOW)
        )
    return RequestContext(
        workspace_id=row.workspace_id,
        role=cast(Role, row.role),
        user_id=None,
        api_key_id=row.id,
    )


async def get_request_context(request: Request, response: Response) -> RequestContext:
    # An Authorization header means an API key attempt. Cookies are ignored then, so a key
    # request never carries a session.
    if request.headers.get("authorization") is not None:
        token = _bearer_token(request)
        if not token:
            raise ProblemError(401, "unauthenticated", "Authentication required")
        return await _authenticate_api_key(request, token)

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
        if role is not None:
            # A Guest Workspace expires 24 h after its last activity (spec "Data limits").
            await conn.execute(
                update(workspaces)
                .where(workspaces.c.id == workspace_id, workspaces.c.kind == "guest")
                .values(last_activity_at=_APP_NOW)
            )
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
