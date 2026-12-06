"""Sign-up, email verification, login, sessions and CSRF, through the HTTP API only.

The only database read is the argon2id hash check, which the spec allows. Cookie flows use an
https:// client, because the session cookie is Secure.
"""

import re
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from autoworkflows.infra.schema import users
from tests.harness.database import TestDatabase
from tests.harness.email import RecordingEmailSender

PASSWORD = "correct-horse-battery"
EMAIL = "new.user@example.test"
SIGNUP = "/api/v1/auth/signup"
LOGIN = "/api/v1/auth/login"
ME = "/api/v1/auth/me"
LOGOUT = "/api/v1/auth/logout"
VERIFY = "/api/v1/auth/verify-email"
TWO_WEEKS_SECONDS = 1209600


@pytest_asyncio.fixture(loop_scope="function")
async def https_client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Cookie-carrying client on https://, so the Secure session cookie is kept and sent."""
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="https://test",
        headers={"X-Requested-With": "test"},
    ) as client:
        yield client


def _verification_token(outbox: RecordingEmailSender) -> str:
    match = re.search(r"token=([A-Za-z0-9_\-]+)", outbox.sent[-1].text)
    assert match is not None, "verification link with a token not found in the email"
    return match.group(1)


async def _signup(client: AsyncClient, email: str = EMAIL) -> None:
    response = await client.post(SIGNUP, json={"email": email, "password": PASSWORD})
    assert response.status_code == 201, response.text


async def test_signup_creates_user_with_own_workspace_and_owner_role(
    https_client: AsyncClient,
) -> None:
    response = await https_client.post(SIGNUP, json={"email": EMAIL, "password": PASSWORD})

    assert response.status_code == 201
    body = response.json()
    assert body["user"]["email"] == EMAIL
    assert body["user"]["email_verified"] is False
    assert body["workspace"]["name"] == "My Workspace"
    assert body["workspace"]["kind"] == "normal"
    assert body["role"] == "owner"

    me = await https_client.get(ME)
    assert me.status_code == 200
    assert me.json() == body


async def test_signup_sends_verification_email_with_link(
    https_client: AsyncClient, email_outbox: RecordingEmailSender
) -> None:
    await _signup(https_client)

    assert len(email_outbox.sent) == 1
    message = email_outbox.sent[0]
    assert message.to == EMAIL
    assert message.category == "account"
    assert "http://localhost:8000/verify-email?token=" in message.text


async def test_following_the_link_marks_the_email_verified(
    https_client: AsyncClient, email_outbox: RecordingEmailSender
) -> None:
    await _signup(https_client)
    token = _verification_token(email_outbox)

    response = await https_client.post(VERIFY, json={"token": token})

    assert response.status_code == 200
    me = await https_client.get(ME)
    assert me.json()["user"]["email_verified"] is True


async def test_reusing_a_verification_token_is_rejected(
    https_client: AsyncClient, email_outbox: RecordingEmailSender
) -> None:
    await _signup(https_client)
    token = _verification_token(email_outbox)
    assert (await https_client.post(VERIFY, json={"token": token})).status_code == 200

    response = await https_client.post(VERIFY, json={"token": token})

    assert response.status_code == 400
    assert response.json()["code"] == "token_invalid"


async def test_expired_verification_token_is_rejected(
    https_client: AsyncClient, email_outbox: RecordingEmailSender, db: TestDatabase
) -> None:
    await _signup(https_client)
    token = _verification_token(email_outbox)
    db.advance_time(timedelta(hours=49))

    response = await https_client.post(VERIFY, json={"token": token})

    assert response.status_code == 400
    assert response.json()["code"] == "token_invalid"


async def test_password_is_stored_as_argon2id_hash(
    https_client: AsyncClient, db: TestDatabase
) -> None:
    await _signup(https_client)

    async with db.owner_engine.connect() as conn:
        stored = (
            await conn.execute(select(users.c.password_hash).where(users.c.email == EMAIL))
        ).scalar_one()
    assert stored is not None
    assert stored.startswith("$argon2id$")
    assert PASSWORD not in stored


async def test_login_sets_hardened_session_cookie(https_client: AsyncClient) -> None:
    await _signup(https_client)
    await https_client.post(LOGOUT)

    response = await https_client.post(LOGIN, json={"email": EMAIL, "password": PASSWORD})

    assert response.status_code == 200
    set_cookie = response.headers["set-cookie"].lower()
    assert set_cookie.startswith("aw_session=")
    assert "httponly" in set_cookie
    assert "secure" in set_cookie
    assert "samesite=lax" in set_cookie
    assert f"max-age={TWO_WEEKS_SECONDS}" in set_cookie


async def test_wrong_password_and_unknown_email_are_indistinguishable(
    https_client: AsyncClient,
) -> None:
    await _signup(https_client)
    await https_client.post(LOGOUT)

    wrong_password = await https_client.post(
        LOGIN, json={"email": EMAIL, "password": "not-the-password-at-all"}
    )
    unknown_email = await https_client.post(
        LOGIN, json={"email": "nobody@example.test", "password": PASSWORD}
    )

    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json() == unknown_email.json()
    assert wrong_password.json()["code"] == "invalid_credentials"


async def test_session_renews_on_use(https_client: AsyncClient, db: TestDatabase) -> None:
    await _signup(https_client)

    db.advance_time(timedelta(days=13))
    assert (await https_client.get(ME)).status_code == 200
    db.advance_time(timedelta(days=13))
    assert (await https_client.get(ME)).status_code == 200


async def test_session_expires_after_fourteen_days_without_use(
    https_client: AsyncClient, db: TestDatabase
) -> None:
    await _signup(https_client)

    db.advance_time(timedelta(days=15))

    assert (await https_client.get(ME)).status_code == 401


async def test_logout_ends_the_session(https_client: AsyncClient) -> None:
    await _signup(https_client)
    assert (await https_client.get(ME)).status_code == 200

    response = await https_client.post(LOGOUT)

    assert response.status_code == 204
    assert (await https_client.get(ME)).status_code == 401


async def test_mutating_request_without_requested_with_header_is_rejected(
    app: FastAPI,
) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as bare:
        response = await bare.post(SIGNUP, json={"email": EMAIL, "password": PASSWORD})

        assert response.status_code == 403
        assert response.json()["code"] == "csrf_header_missing"


async def test_get_without_requested_with_header_is_not_csrf_rejected(app: FastAPI) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as bare:
        response = await bare.get(ME)

        assert response.status_code == 401
        assert response.json()["code"] == "unauthenticated"


async def test_duplicate_signup_is_a_conflict(https_client: AsyncClient) -> None:
    await _signup(https_client)

    response = await https_client.post(SIGNUP, json={"email": EMAIL, "password": PASSWORD})

    assert response.status_code == 409
    assert response.json()["code"] == "email_taken"
