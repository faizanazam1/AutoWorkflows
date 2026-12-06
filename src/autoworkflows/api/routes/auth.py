"""Sign-up, email verification, login, logout and the current account (spec "Auth" section).

Every route here either runs with no tenant (global tables) or sets its tenant explicitly.
Email is sent only after the transaction that creates its token has committed.
"""

import uuid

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
from autoworkflows.api.problems import ProblemError
from autoworkflows.infra.auth import hash_password, hash_token, new_raw_token, verify_password
from autoworkflows.infra.email import EmailMessage, EmailSender
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import email_tokens, memberships, sessions, users, workspaces
from autoworkflows.infra.tenancy import global_transaction, tenant_transaction

router = APIRouter(prefix="/auth", tags=["auth"])

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+$"
VERIFY_TOKEN_LIFETIME_SQL = "48 hours"
FIRST_WORKSPACE_NAME = "My Workspace"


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
    email: str
    email_verified: bool


class WorkspaceOut(BaseModel):
    id: uuid.UUID
    name: str
    kind: str


class AccountOut(BaseModel):
    user: UserOut
    workspace: WorkspaceOut
    role: Role


class VerifiedOut(BaseModel):
    email_verified: bool


class ResendOut(BaseModel):
    verification_sent: bool


async def _account(engine: AsyncEngine, user_id: uuid.UUID, workspace_id: uuid.UUID) -> AccountOut:
    """Load the user, the Workspace this session acts in, and the caller's role there."""
    async with global_transaction(engine) as conn:
        user = (
            await conn.execute(
                select(users.c.id, users.c.email, users.c.email_verified_at).where(
                    users.c.id == user_id
                )
            )
        ).one()
    async with tenant_transaction(engine, workspace_id) as conn:
        ws = (
            await conn.execute(
                select(workspaces.c.id, workspaces.c.name, workspaces.c.kind).where(
                    workspaces.c.id == workspace_id
                )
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
        ),
        workspace=WorkspaceOut(id=ws.id, name=ws.name, kind=ws.kind),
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


async def _send(request: Request, message: EmailMessage) -> None:
    sender: EmailSender = request.app.state.email_sender
    await sender.send(message)


@router.post("/signup", status_code=201, response_model=AccountOut)
async def signup(body: SignupIn, request: Request, response: Response) -> AccountOut:
    engine = request.app.state.engine
    password_hash = await hash_password(body.password)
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
                select(users.c.email, users.c.email_verified_at).where(users.c.id == ctx.user_id)
            )
        ).one()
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
        raise invalid
    if not await verify_password(user.password_hash, body.password):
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


@router.get("/me", response_model=AccountOut)
async def me(ctx: RequestContextDep, request: Request) -> AccountOut:
    if ctx.user_id is None:
        raise ProblemError(401, "unauthenticated", "Authentication required")
    return await _account(request.app.state.engine, ctx.user_id, ctx.workspace_id)
