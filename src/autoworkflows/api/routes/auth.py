"""Sign-up, email verification, login, logout and the current account (spec "Auth" section).

Every route here either runs with no tenant (global tables) or sets its tenant explicitly.
Email is sent only after the transaction that creates its token has committed.
"""

import uuid
from datetime import datetime

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.api.context import (
    SESSION_COOKIE,
    RequestContextDep,
    Role,
    clear_session_cookie,
    issue_session,
    set_session_cookie,
)
from autoworkflows.api.guest import seed_guest_workspace
from autoworkflows.api.problems import ProblemError, quota_problem
from autoworkflows.infra.auth import hash_password, hash_token, new_raw_token, verify_password
from autoworkflows.infra.email import EmailMessage, EmailSender
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import (
    email_tokens,
    login_attempts,
    memberships,
    sessions,
    users,
    workspaces,
)
from autoworkflows.infra.tenancy import global_transaction, tenant_transaction
from autoworkflows.runs.quotas import QuotaExceeded, reserve_account_email

router = APIRouter(prefix="/auth", tags=["auth"])

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+$"
VERIFY_TOKEN_LIFETIME_SQL = "48 hours"
RESET_TOKEN_LIFETIME_SQL = "30 minutes"
FIRST_WORKSPACE_NAME = "My Workspace"
GUEST_WORKSPACE_NAME = "Demo Workspace"
# Failed logins per (IP, email) inside the window before further attempts get 429.
LOGIN_FAILURE_LIMIT = 5
RESET_REQUEST_MESSAGE = "If that address has an account, we've sent a reset link."


class SignupIn(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=EMAIL_PATTERN)
    password: str = Field(min_length=10, max_length=200)


class LoginIn(BaseModel):
    email: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=200)


class TokenIn(BaseModel):
    token: str = Field(min_length=1, max_length=200)


class UserOut(BaseModel):
    id: uuid.UUID
    email: str | None
    email_verified: bool
    is_guest: bool


class WorkspaceOut(BaseModel):
    id: uuid.UUID
    name: str
    kind: str
    last_activity_at: datetime


class AccountOut(BaseModel):
    user: UserOut
    workspace: WorkspaceOut
    role: Role


class VerifiedOut(BaseModel):
    email_verified: bool


class ResendOut(BaseModel):
    verification_sent: bool


class ResetRequestIn(BaseModel):
    email: str = Field(min_length=1, max_length=254)


class ResetRequestOut(BaseModel):
    status: str


class PasswordResetIn(BaseModel):
    token: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=10, max_length=200)


class PasswordResetOut(BaseModel):
    password_reset: bool


class ChangePasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=10, max_length=200)


async def _account(engine: AsyncEngine, user_id: uuid.UUID, workspace_id: uuid.UUID) -> AccountOut:
    """Load the user, the Workspace this session acts in, and the caller's role there."""
    async with global_transaction(engine) as conn:
        user = (
            await conn.execute(
                select(
                    users.c.id, users.c.email, users.c.email_verified_at, users.c.is_guest
                ).where(users.c.id == user_id)
            )
        ).one()
    async with tenant_transaction(engine, workspace_id) as conn:
        ws = (
            await conn.execute(
                select(
                    workspaces.c.id,
                    workspaces.c.name,
                    workspaces.c.kind,
                    workspaces.c.last_activity_at,
                ).where(workspaces.c.id == workspace_id)
            )
        ).one()
        role = (
            await conn.execute(
                select(memberships.c.role).where(
                    memberships.c.workspace_id == workspace_id,
                    memberships.c.user_id == user_id,
                )
            )
        ).scalar_one()
    return AccountOut(
        user=UserOut(
            id=user.id,
            email=user.email,
            email_verified=user.email_verified_at is not None,
            is_guest=user.is_guest,
        ),
        workspace=WorkspaceOut(
            id=ws.id, name=ws.name, kind=ws.kind, last_activity_at=ws.last_activity_at
        ),
        role=role,
    )


def _verification_message(base_url: str, to: str, raw_token: str) -> EmailMessage:
    link = f"{base_url}/verify-email?token={raw_token}"
    return EmailMessage(
        to=to,
        subject="Verify your AutoWorkflows email",
        text=(
            "Confirm your email address to finish setting up your account:\n\n"
            f"{link}\n\n"
            "This link expires in 48 hours. If you did not sign up, ignore this email."
        ),
        category="account",
    )


def _reset_message(base_url: str, to: str, raw_token: str) -> EmailMessage:
    link = f"{base_url}/reset-password?token={raw_token}"
    return EmailMessage(
        to=to,
        subject="Reset your AutoWorkflows password",
        text=(
            "Use this link to choose a new password:\n\n"
            f"{link}\n\n"
            "This link expires in 30 minutes and works once. If you did not ask for a reset, "
            "ignore this email; your password is unchanged."
        ),
        category="account",
    )


async def _send(request: Request, message: EmailMessage) -> None:
    if message.category == "account":
        # Account email has its own share of the platform's daily budget (spec "Email"). Past it,
        # the request is refused (429) and nothing is sent. The refusal rolls the count back.
        settings = request.app.state.settings
        async with global_transaction(request.app.state.engine) as conn:
            try:
                await reserve_account_email(
                    conn, platform_per_day=settings.aw_platform_emails_account_per_day
                )
            except QuotaExceeded as exc:
                raise quota_problem(exc) from exc
    sender: EmailSender = request.app.state.email_sender
    await sender.send(message)


def _client_ip(request: Request) -> str:
    # Behind a proxy, uvicorn's --proxy-headers rewrites request.client to the forwarded address.
    return request.client.host if request.client is not None else "unknown"


# Counts this (IP, email)'s failed logins in the window, and seconds until the oldest one leaves.
_RECENT_FAILURES = text(
    "SELECT count(*) AS failures, "
    "greatest(1, ceil(extract(epoch FROM min(created_at) + interval '15 minutes' - app_now())))"
    "::int AS retry_after "
    "FROM login_attempts "
    "WHERE ip = :ip AND email = :email AND created_at > app_now() - interval '15 minutes'"
)


async def _check_login_throttle(engine: AsyncEngine, ip: str, email: str) -> None:
    """Refuse before the password is checked. Applies whether or not the email exists."""
    async with global_transaction(engine) as conn:
        row = (await conn.execute(_RECENT_FAILURES, {"ip": ip, "email": email})).one()
    if row.failures >= LOGIN_FAILURE_LIMIT:
        raise ProblemError(
            429,
            "too_many_attempts",
            "Too many login attempts. Try again later.",
            headers={"Retry-After": str(row.retry_after)},
        )


async def _record_failed_login(engine: AsyncEngine, ip: str, email: str) -> None:
    # Its own transaction: the caller is about to raise, which would roll back a shared one.
    async with global_transaction(engine) as conn:
        await conn.execute(login_attempts.insert().values(id=new_id(), ip=ip, email=email))


async def _guest_session_ids(
    engine: AsyncEngine, request: Request
) -> tuple[uuid.UUID, uuid.UUID] | None:
    """(user_id, workspace_id) if the request carries a live session of a guest user."""
    raw = request.cookies.get(SESSION_COOKIE)
    if not raw or request.headers.get("authorization") is not None:
        return None
    async with global_transaction(engine) as conn:
        row = (
            await conn.execute(
                select(sessions.c.user_id, sessions.c.workspace_id)
                .join(users, users.c.id == sessions.c.user_id)
                .where(
                    sessions.c.token_hash == hash_token(raw),
                    sessions.c.expires_at > func.app_now(),
                    users.c.is_guest.is_(True),
                )
            )
        ).first()
    return None if row is None else (row.user_id, row.workspace_id)


async def _claim_guest(
    request: Request, user_id: uuid.UUID, ws_id: uuid.UUID, body: SignupIn, password_hash: str
) -> AccountOut:
    """Turn a Guest Workspace into a normal one owned by the new account. Data is kept.

    The guest's session row stays, so the caller keeps the cookie it already has.
    """
    engine = request.app.state.engine
    verify_raw = new_raw_token()
    async with tenant_transaction(engine, ws_id) as conn:
        try:
            await conn.execute(
                update(users)
                .where(users.c.id == user_id, users.c.is_guest.is_(True))
                .values(email=body.email, password_hash=password_hash, is_guest=False)
            )
        except IntegrityError:
            # The transaction rolls back: the guest stays a guest.
            raise ProblemError(
                409, "email_taken", "An account with this email already exists"
            ) from None
        await conn.execute(update(workspaces).where(workspaces.c.id == ws_id).values(kind="normal"))
        await conn.execute(
            email_tokens.insert().values(
                id=new_id(),
                user_id=user_id,
                purpose="verify_email",
                token_hash=hash_token(verify_raw),
                expires_at=text(f"app_now() + interval '{VERIFY_TOKEN_LIFETIME_SQL}'"),
            )
        )
    settings = request.app.state.settings
    await _send(request, _verification_message(settings.public_base_url, body.email, verify_raw))
    return await _account(engine, user_id, ws_id)


@router.post("/guest", status_code=201, response_model=AccountOut)
async def create_guest(request: Request, response: Response) -> AccountOut:
    """Start a Guest Workspace: a passwordless user, a demo Workspace and a session."""
    engine = request.app.state.engine
    ws_id, user_id = new_id(), new_id()
    async with tenant_transaction(engine, ws_id) as conn:
        # No new Guest Workspace above 70 % of the storage budget (spec "Data limits and storage").
        if (await request.app.state.space.state(conn)).level != "ok":
            raise ProblemError(
                503,
                "storage_pressure",
                "Guest Workspaces are paused while storage is nearly full",
            )
        await conn.execute(
            users.insert().values(id=user_id, email=None, password_hash=None, is_guest=True)
        )
        await conn.execute(
            workspaces.insert().values(id=ws_id, name=GUEST_WORKSPACE_NAME, kind="guest")
        )
        await conn.execute(
            memberships.insert().values(
                id=new_id(), workspace_id=ws_id, user_id=user_id, role="owner"
            )
        )
        await seed_guest_workspace(
            conn,
            ws_id,
            user_id,
            registry=request.app.state.node_registry,
            expressions=request.app.state.expressions,
            quotas=request.app.state.settings.quotas(),
        )
        session_raw = await issue_session(conn, user_id, ws_id)
    set_session_cookie(response, session_raw)
    return await _account(engine, user_id, ws_id)


@router.post("/signup", status_code=201, response_model=AccountOut)
async def signup(body: SignupIn, request: Request, response: Response) -> AccountOut:
    engine = request.app.state.engine
    password_hash = await hash_password(body.password)
    guest = await _guest_session_ids(engine, request)
    if guest is not None:
        return await _claim_guest(request, guest[0], guest[1], body, password_hash)
    ws_id, user_id = new_id(), new_id()
    verify_raw = new_raw_token()

    async with tenant_transaction(engine, ws_id) as conn:
        try:
            await conn.execute(
                users.insert().values(id=user_id, email=body.email, password_hash=password_hash)
            )
        except IntegrityError:
            raise ProblemError(
                409, "email_taken", "An account with this email already exists"
            ) from None
        await conn.execute(
            workspaces.insert().values(id=ws_id, name=FIRST_WORKSPACE_NAME, kind="normal")
        )
        await conn.execute(
            memberships.insert().values(
                id=new_id(), workspace_id=ws_id, user_id=user_id, role="owner"
            )
        )
        await conn.execute(
            email_tokens.insert().values(
                id=new_id(),
                user_id=user_id,
                purpose="verify_email",
                token_hash=hash_token(verify_raw),
                expires_at=text(f"app_now() + interval '{VERIFY_TOKEN_LIFETIME_SQL}'"),
            )
        )
        session_raw = await issue_session(conn, user_id, ws_id)

    settings = request.app.state.settings
    await _send(request, _verification_message(settings.public_base_url, body.email, verify_raw))
    set_session_cookie(response, session_raw)
    return await _account(engine, user_id, ws_id)


@router.post("/verify-email", response_model=VerifiedOut)
async def verify_email(body: TokenIn, request: Request) -> VerifiedOut:
    engine = request.app.state.engine
    async with global_transaction(engine) as conn:
        # Single UPDATE: a token can be used once, even under concurrent requests.
        used = (
            await conn.execute(
                update(email_tokens)
                .where(
                    email_tokens.c.token_hash == hash_token(body.token),
                    email_tokens.c.purpose == "verify_email",
                    email_tokens.c.used_at.is_(None),
                    email_tokens.c.expires_at > func.app_now(),
                )
                .values(used_at=text("app_now()"))
                .returning(email_tokens.c.user_id)
            )
        ).first()
        if used is None:
            raise ProblemError(400, "token_invalid", "This link is invalid or has expired")
        await conn.execute(
            update(users)
            .where(users.c.id == used.user_id)
            .values(email_verified_at=func.coalesce(users.c.email_verified_at, text("app_now()")))
        )
    return VerifiedOut(email_verified=True)


@router.post("/resend-verification", status_code=202, response_model=ResendOut)
async def resend_verification(ctx: RequestContextDep, request: Request) -> ResendOut:
    if ctx.user_id is None:
        raise ProblemError(401, "unauthenticated", "Authentication required")
    engine = request.app.state.engine
    verify_raw = new_raw_token()
    async with global_transaction(engine) as conn:
        row = (
            await conn.execute(
                select(users.c.email, users.c.email_verified_at, users.c.is_guest).where(
                    users.c.id == ctx.user_id
                )
            )
        ).one()
        if row.is_guest:
            raise ProblemError(409, "guest_account", "A guest account has no email to verify")
        if row.email_verified_at is not None:
            return ResendOut(verification_sent=False)
        await conn.execute(
            email_tokens.insert().values(
                id=new_id(),
                user_id=ctx.user_id,
                purpose="verify_email",
                token_hash=hash_token(verify_raw),
                expires_at=text(f"app_now() + interval '{VERIFY_TOKEN_LIFETIME_SQL}'"),
            )
        )
    settings = request.app.state.settings
    await _send(request, _verification_message(settings.public_base_url, row.email, verify_raw))
    return ResendOut(verification_sent=True)


@router.post("/login", response_model=AccountOut)
async def login(body: LoginIn, request: Request, response: Response) -> AccountOut:
    engine = request.app.state.engine
    ip = _client_ip(request)
    await _check_login_throttle(engine, ip, body.email)
    async with global_transaction(engine) as conn:
        user = (
            await conn.execute(
                select(users.c.id, users.c.password_hash).where(users.c.email == body.email)
            )
        ).first()
    invalid = ProblemError(401, "invalid_credentials", "Email or password is incorrect")
    if user is None:
        # Spend the same hashing time as a real check, so timing does not reveal the email.
        await hash_password(body.password)
        await _record_failed_login(engine, ip, body.email)
        raise invalid
    if not await verify_password(user.password_hash, body.password):
        await _record_failed_login(engine, ip, body.email)
        raise invalid

    async with global_transaction(engine) as conn:
        # Login has no Workspace yet. Read the user's own memberships through the self-read policy.
        await conn.execute(
            text("SELECT set_config('app.user_id', :user_id, true)"),
            {"user_id": str(user.id)},
        )
        membership = (
            await conn.execute(
                select(memberships.c.workspace_id)
                .where(memberships.c.user_id == user.id)
                .order_by(memberships.c.created_at, memberships.c.id)
                .limit(1)
            )
        ).first()
        if membership is None:
            raise ProblemError(409, "no_workspace", "This account has no Workspace")
        session_raw = await issue_session(conn, user.id, membership.workspace_id)

    set_session_cookie(response, session_raw)
    return await _account(engine, user.id, membership.workspace_id)


@router.post("/logout", status_code=204)
async def logout(request: Request) -> Response:
    raw = request.cookies.get(SESSION_COOKIE)
    if raw:
        engine = request.app.state.engine
        async with global_transaction(engine) as conn:
            await conn.execute(sessions.delete().where(sessions.c.token_hash == hash_token(raw)))
    result = Response(status_code=204)
    clear_session_cookie(result)
    return result


@router.post("/password-reset/request", status_code=202, response_model=ResetRequestOut)
async def password_reset_request(body: ResetRequestIn, request: Request) -> ResetRequestOut:
    """Same answer whether or not the email has an account. Only the email differs."""
    engine = request.app.state.engine
    raw = new_raw_token()
    async with global_transaction(engine) as conn:
        user = (
            await conn.execute(select(users.c.id, users.c.email).where(users.c.email == body.email))
        ).first()
        if user is not None:
            await conn.execute(
                email_tokens.insert().values(
                    id=new_id(),
                    user_id=user.id,
                    purpose="password_reset",
                    token_hash=hash_token(raw),
                    expires_at=text(f"app_now() + interval '{RESET_TOKEN_LIFETIME_SQL}'"),
                )
            )
    if user is not None:
        # Sent only after the token's transaction has committed.
        settings = request.app.state.settings
        await _send(request, _reset_message(settings.public_base_url, user.email, raw))
    return ResetRequestOut(status=RESET_REQUEST_MESSAGE)


@router.post("/password-reset/confirm", response_model=PasswordResetOut)
async def password_reset_confirm(body: PasswordResetIn, request: Request) -> PasswordResetOut:
    engine = request.app.state.engine
    password_hash = await hash_password(body.new_password)
    async with global_transaction(engine) as conn:
        # Single UPDATE: a token can be used once, even under concurrent requests.
        used = (
            await conn.execute(
                update(email_tokens)
                .where(
                    email_tokens.c.token_hash == hash_token(body.token),
                    email_tokens.c.purpose == "password_reset",
                    email_tokens.c.used_at.is_(None),
                    email_tokens.c.expires_at > func.app_now(),
                )
                .values(used_at=text("app_now()"))
                .returning(email_tokens.c.user_id)
            )
        ).first()
        if used is None:
            raise ProblemError(400, "token_invalid", "This link is invalid or has expired")
        await conn.execute(
            update(users).where(users.c.id == used.user_id).values(password_hash=password_hash)
        )
        await conn.execute(sessions.delete().where(sessions.c.user_id == used.user_id))
    return PasswordResetOut(password_reset=True)


@router.post("/change-password", response_model=AccountOut)
async def change_password(
    body: ChangePasswordIn, ctx: RequestContextDep, request: Request, response: Response
) -> AccountOut:
    if ctx.user_id is None:
        raise ProblemError(401, "unauthenticated", "Authentication required")
    engine = request.app.state.engine
    async with global_transaction(engine) as conn:
        current = (
            await conn.execute(
                select(users.c.password_hash, users.c.is_guest).where(users.c.id == ctx.user_id)
            )
        ).one()
    if current.is_guest:
        raise ProblemError(409, "guest_account", "A guest account has no password to change")
    if not await verify_password(current.password_hash, body.current_password):
        raise ProblemError(400, "invalid_credentials", "Current password is incorrect")
    password_hash = await hash_password(body.new_password)
    async with global_transaction(engine) as conn:
        await conn.execute(
            update(users).where(users.c.id == ctx.user_id).values(password_hash=password_hash)
        )
        await conn.execute(sessions.delete().where(sessions.c.user_id == ctx.user_id))
        # The caller's own session was deleted too. Give the caller a fresh one.
        raw = await issue_session(conn, ctx.user_id, ctx.workspace_id)
    set_session_cookie(response, raw)
    return await _account(engine, ctx.user_id, ctx.workspace_id)


@router.post("/logout-all", status_code=204)
async def logout_all(ctx: RequestContextDep, request: Request) -> Response:
    if ctx.user_id is None:
        raise ProblemError(401, "unauthenticated", "Authentication required")
    async with global_transaction(request.app.state.engine) as conn:
        await conn.execute(sessions.delete().where(sessions.c.user_id == ctx.user_id))
    result = Response(status_code=204)
    clear_session_cookie(result)
    return result


@router.get("/me", response_model=AccountOut)
async def me(ctx: RequestContextDep, request: Request) -> AccountOut:
    if ctx.user_id is None:
        raise ProblemError(401, "unauthenticated", "Authentication required")
    return await _account(request.app.state.engine, ctx.user_id, ctx.workspace_id)
